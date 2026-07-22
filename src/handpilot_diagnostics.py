from __future__ import annotations

import json
import math
import statistics
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

from handpilot_contact import (
    desk_residual_distance,
    fit_desk_reference,
    fit_lift_profile,
)


Landmark = tuple[float, float, float]
VERTICAL_COMFORT_BOOST = 1.16


def _palm_anchor(landmarks: list[Landmark]) -> Landmark:
    ids = (0, 5, 9, 13, 17)
    return tuple(
        sum(landmarks[index][axis] for index in ids) / len(ids)
        for axis in range(3)
    )


def _palm_scale(landmarks: list[Landmark]) -> float:
    def distance(a: Landmark, b: Landmark) -> float:
        return math.sqrt(sum((a[index] - b[index]) ** 2 for index in range(3)))

    return (
        distance(landmarks[5], landmarks[17])
        + distance(landmarks[0], landmarks[9])
    ) / 2.0


def _percentile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = min(len(ordered) - 1, max(0, round((len(ordered) - 1) * fraction)))
    return ordered[position]


class AdaptiveCalibrationSession:
    """User-paced personal calibration driven by measured motion quality."""

    STAGE_NAMES = (
        "1/4：保持手掌静止",
        "2/4：贴桌左右往返两轮",
        "3/4：贴桌上下往返两轮",
        "4/4：抬起并重新放下三次",
    )
    STAGE_INSTRUCTIONS = (
        "把手掌自然放在桌面上，稳定保持约 3 秒",
        "手掌不要离桌，用较大幅度完成两轮左右往返",
        "手掌不要离桌，用较大幅度完成两轮前后往返",
        "完整做三次：抬手、挪动、平稳放回桌面",
    )

    def __init__(self, frames_per_stage: int = 75) -> None:
        self.frames_per_stage = max(20, int(frames_per_stage))
        # Kept as public minimum-sample hints for diagnostics and tests.  These
        # are no longer timers and never advance a stage by themselves.
        self.stage_lengths = (
            self.frames_per_stage,
            self.frames_per_stage,
            self.frames_per_stage,
            self.frames_per_stage,
        )
        self.anchors: list[list[Landmark]] = [[], [], [], []]
        self.scales: list[list[float]] = [[], [], [], []]
        self.landmarks: list[list[list[Landmark]]] = [[], [], [], []]
        self.frame_count = 0
        self.current_stage = 0
        self._stage_ready = False
        self._stage_progress = 0
        self._feedback = self.STAGE_INSTRUCTIONS[0]
        self._metrics: dict[str, Any] = {}
        self._complete = False
        self._result_cache: dict[str, Any] | None = None
        self._desk_reference: dict[str, Any] = {}
        self._lift_profile: dict[str, Any] = {}
        self._lift_state = "grounded"
        self._lift_high_frames = 0
        self._lift_low_frames = 0
        self._lift_cycles = 0
        self._lock = threading.RLock()

    @property
    def complete(self) -> bool:
        return self._complete

    @property
    def stage_ready(self) -> bool:
        return self._stage_ready

    def _stage_index(self) -> int:
        return self.current_stage

    @staticmethod
    def _axis_motion(
        anchors: list[Landmark],
        *,
        axis: int,
        screen_width: int,
        screen_height: int,
    ) -> tuple[float, float, float, float, float]:
        dimensions = (screen_width, screen_height)
        main_values = [point[axis] * dimensions[axis] for point in anchors]
        cross_axis = 1 - axis
        cross_values = [
            point[cross_axis] * dimensions[cross_axis]
            for point in anchors
        ]
        span = _percentile(main_values, 0.95) - _percentile(main_values, 0.05)
        cross_span = _percentile(cross_values, 0.95) - _percentile(
            cross_values,
            0.05,
        )
        travel = sum(
            abs(current - previous)
            for previous, current in zip(main_values, main_values[1:])
            if abs(current - previous) >= 1.5
        )
        return_ratio = travel / max(1.0, span)
        directionality = span / max(1.0, span + cross_span)
        return span, cross_span, travel, return_ratio, directionality

    def _trim_unready_stage(self, stage: int) -> None:
        limits = (
            self.frames_per_stage * 3,
            self.frames_per_stage * 10,
            self.frames_per_stage * 10,
            self.frames_per_stage * 24,
        )
        while len(self.anchors[stage]) > limits[stage]:
            self.anchors[stage].pop(0)
            self.scales[stage].pop(0)
            self.landmarks[stage].pop(0)

    def _assess_stationary(self, screen_width: int, screen_height: int) -> None:
        anchors = self.anchors[0]
        jitter_steps = [
            math.hypot(
                (current[0] - previous[0]) * screen_width,
                (current[1] - previous[1]) * screen_height,
            )
            for previous, current in zip(anchors, anchors[1:])
        ]
        jitter_p95 = _percentile(jitter_steps, 0.95)
        threshold = max(8.0, min(screen_width, screen_height) * 0.009)
        sample_ratio = min(1.0, len(anchors) / self.frames_per_stage)
        stability_ratio = min(1.0, threshold / max(0.1, jitter_p95))
        ready = len(anchors) >= self.frames_per_stage and jitter_p95 <= threshold
        progress = min(sample_ratio, stability_ratio)
        self._stage_ready = ready
        self._stage_progress = 100 if ready else min(99, round(progress * 100))
        self._metrics = {
            "samples": len(anchors),
            "jitter_px": round(jitter_p95, 1),
            "jitter_target_px": round(threshold, 1),
        }
        if ready:
            self._feedback = "静止状态已稳定，点击“进入下一步”"
        elif len(anchors) < self.frames_per_stage:
            self._feedback = (
                f"保持不动，正在采集稳定样本 "
                f"{len(anchors)}/{self.frames_per_stage}"
            )
        else:
            self._feedback = (
                f"检测到抖动 {jitter_p95:.1f}px；请把手放松并保持不动"
            )

    def _assess_axis_motion(
        self,
        stage: int,
        *,
        axis: int,
        screen_width: int,
        screen_height: int,
    ) -> None:
        anchors = self.anchors[stage]
        span, cross_span, travel, return_ratio, directionality = self._axis_motion(
            anchors,
            axis=axis,
            screen_width=screen_width,
            screen_height=screen_height,
        )
        dimension = screen_width if axis == 0 else screen_height
        target_span = (
            max(120.0, min(220.0, dimension * 0.085))
            if axis == 0
            else max(85.0, min(170.0, dimension * 0.090))
        )
        direction_target = 0.55 if axis == 0 else 0.50
        return_target = 3.20
        travel_target = target_span * 3.40
        sample_ratio = min(1.0, len(anchors) / self.frames_per_stage)
        progress = min(
            sample_ratio,
            min(1.0, span / target_span),
            min(1.0, travel / travel_target),
            min(1.0, return_ratio / return_target),
            min(1.0, directionality / direction_target),
        )
        ready = bool(
            len(anchors) >= self.frames_per_stage
            and span >= target_span
            and travel >= travel_target
            and return_ratio >= return_target
            and directionality >= direction_target
        )
        self._stage_ready = ready
        self._stage_progress = 100 if ready else min(99, round(progress * 100))
        axis_name = "横向" if axis == 0 else "纵向"
        self._metrics = {
            "samples": len(anchors),
            "span_px": round(span, 1),
            "target_span_px": round(target_span, 1),
            "cross_span_px": round(cross_span, 1),
            "travel_px": round(travel, 1),
            "target_travel_px": round(travel_target, 1),
            "return_ratio": round(return_ratio, 2),
        }
        if ready:
            self._feedback = f"{axis_name}两轮往返已达标，点击“进入下一步”"
        elif len(anchors) < self.frames_per_stage:
            self._feedback = f"继续移动，正在观察完整轨迹 {len(anchors)}/{self.frames_per_stage}"
        elif span < target_span:
            self._feedback = f"{axis_name}幅度 {span:.0f}/{target_span:.0f}px，请再移动远一些"
        elif travel < travel_target or return_ratio < return_target:
            completed = min(1.9, max(0.0, return_ratio / 2.0))
            self._feedback = f"范围已经足够，请继续往返（约 {completed:.1f}/2 轮）"
        elif directionality < direction_target:
            self._feedback = f"请尽量保持{axis_name}移动，减少斜向偏移"
        else:
            self._feedback = "继续完成一次清晰的往返动作"

    def _assess_lift(self) -> None:
        ground = self.landmarks[0] + self.landmarks[1] + self.landmarks[2]
        if not self._desk_reference:
            self._desk_reference = fit_desk_reference(ground)
        if not bool(self._desk_reference.get("valid", False)):
            self._stage_ready = False
            self._stage_progress = 0
            self._feedback = "桌面模型不足，请取消后重新完成前面三步"
            return

        current = self.landmarks[3][-1]
        distance = desk_residual_distance(current, self._desk_reference)
        enter_distance = float(self._desk_reference["enter_distance"])
        exit_distance = float(self._desk_reference["exit_distance"])
        if self._lift_state == "grounded":
            self._lift_low_frames = 0
            if distance >= enter_distance:
                self._lift_high_frames += 1
                if self._lift_high_frames >= 3:
                    self._lift_state = "airborne"
                    self._lift_high_frames = 0
            else:
                self._lift_high_frames = 0
        else:
            self._lift_high_frames = 0
            if distance <= exit_distance:
                self._lift_low_frames += 1
                if self._lift_low_frames >= 3:
                    self._lift_state = "grounded"
                    self._lift_low_frames = 0
                    self._lift_cycles += 1
            else:
                self._lift_low_frames = 0

        if len(self.landmarks[3]) >= 16:
            self._lift_profile = fit_lift_profile(ground, self.landmarks[3])
        profile_ready = bool(self._lift_profile.get("valid", False))
        ready = self._lift_cycles >= 3 and profile_ready
        cycle_progress = min(1.0, self._lift_cycles / 3.0)
        if self._lift_state == "airborne" and self._lift_cycles < 3:
            cycle_progress = min(0.99, cycle_progress + 0.15)
        self._stage_ready = ready
        if ready:
            self._stage_progress = 100
        elif self._lift_cycles >= 3:
            self._stage_progress = 96
        else:
            self._stage_progress = min(99, round(cycle_progress * 100))
        self._metrics = {
            "lift_cycles": self._lift_cycles,
            "lift_state": self._lift_state,
            "desk_distance": round(distance, 2),
            "lift_profile_valid": profile_ready,
        }
        if ready:
            self._feedback = "三次抬手均已识别，点击“完成并保存”"
        elif self._lift_cycles >= 3:
            self._feedback = "已识别三次，但离桌特征不够清晰；请抬得更明显再做一次"
        elif self._lift_state == "airborne":
            self._feedback = f"已检测到抬手，请平稳放回桌面（{self._lift_cycles}/3）"
        elif self._lift_high_frames:
            self._feedback = "检测到离桌趋势，请继续抬起"
        else:
            self._feedback = f"已完成 {self._lift_cycles}/3 次，现在请抬起手掌"

    def _assess(self, screen_width: int, screen_height: int) -> None:
        if self.current_stage == 0:
            self._assess_stationary(screen_width, screen_height)
        elif self.current_stage == 1:
            self._assess_axis_motion(
                1,
                axis=0,
                screen_width=screen_width,
                screen_height=screen_height,
            )
        elif self.current_stage == 2:
            self._assess_axis_motion(
                2,
                axis=1,
                screen_width=screen_width,
                screen_height=screen_height,
            )
        else:
            self._assess_lift()

    def _status_text(self) -> str:
        return (
            f"个性化校准 {self.STAGE_NAMES[self.current_stage]} "
            f"{self._stage_progress}% · {self._feedback}"
        )

    def add(
        self,
        landmarks: list[Landmark],
        screen_width: int,
        screen_height: int,
    ) -> tuple[str, dict[str, Any] | None]:
        with self._lock:
            if self.complete:
                return "个性化校准完成", self._result_cache
            if self._stage_ready:
                return self._status_text(), None

            stage = self._stage_index()
            self.anchors[stage].append(_palm_anchor(landmarks))
            self.scales[stage].append(_palm_scale(landmarks))
            self.landmarks[stage].append(list(landmarks))
            self.frame_count += 1
            self._trim_unready_stage(stage)
            self._assess(screen_width, screen_height)
            return self._status_text(), None

    def progress(self) -> dict[str, Any]:
        with self._lock:
            return {
                "stage": self.current_stage,
                "stage_count": len(self.STAGE_NAMES),
                "title": self.STAGE_NAMES[self.current_stage],
                "instruction": self.STAGE_INSTRUCTIONS[self.current_stage],
                "progress": self._stage_progress,
                "ready": self._stage_ready,
                "feedback": self._feedback,
                "metrics": self._metrics.copy(),
                "action_label": (
                    "完成并保存" if self.current_stage == 3 else "进入下一步"
                ),
            }

    def advance_stage(
        self,
        screen_width: int,
        screen_height: int,
    ) -> tuple[bool, dict[str, Any] | None]:
        """Advance only after the measured action is ready and user confirms."""
        with self._lock:
            if self.complete or not self._stage_ready:
                return False, None
            if self.current_stage == len(self.STAGE_NAMES) - 1:
                self._result_cache = self.result(screen_width, screen_height)
                self._complete = True
                return True, self._result_cache

            self.current_stage += 1
            self._stage_ready = False
            self._stage_progress = 0
            self._feedback = self.STAGE_INSTRUCTIONS[self.current_stage]
            self._metrics = {}
            if self.current_stage == 3:
                ground = self.landmarks[0] + self.landmarks[1] + self.landmarks[2]
                self._desk_reference = fit_desk_reference(ground)
            return True, None

    def result(self, screen_width: int, screen_height: int) -> dict[str, Any]:
        stationary = self.anchors[0]
        jitter_steps = [
            math.hypot(
                (current[0] - previous[0]) * screen_width,
                (current[1] - previous[1]) * screen_height,
            )
            for previous, current in zip(stationary, stationary[1:])
        ]
        jitter_p95 = _percentile(jitter_steps, 0.95)
        deadzone = max(1.5, min(8.0, jitter_p95 * 1.8 + 0.6))
        smoothing = max(0.58, min(0.86, 0.58 + jitter_p95 * 0.055))

        horizontal = self.anchors[1]
        vertical = self.anchors[2]
        horizontal_span = (
            (_percentile([point[0] for point in horizontal], 0.95)
             - _percentile([point[0] for point in horizontal], 0.05))
            * screen_width
        )
        vertical_span = (
            (_percentile([point[1] for point in vertical], 0.95)
             - _percentile([point[1] for point in vertical], 0.05))
            * screen_height
        )
        if horizontal_span >= 18.0 and vertical_span >= 12.0:
            y_gain = max(
                0.90,
                min(
                    4.00,
                    horizontal_span / vertical_span * VERTICAL_COMFORT_BOOST,
                ),
            )
            motion_confidence = min(1.0, min(horizontal_span, vertical_span) / 90.0)
        else:
            y_gain = 2.55
            motion_confidence = 0.0

        scale_values = self.scales[2]
        scale_spread = 0.0
        if scale_values:
            median_scale = max(0.001, statistics.median(scale_values))
            scale_spread = (
                _percentile(scale_values, 0.95)
                - _percentile(scale_values, 0.05)
            ) / median_scale

        ground_landmarks = self.landmarks[0] + self.landmarks[1] + self.landmarks[2]
        lift_profile = self._lift_profile or fit_lift_profile(
            ground_landmarks,
            self.landmarks[3],
        )
        lift_confidence = float(lift_profile.get("confidence", 0.0))
        overall_confidence = min(
            1.0,
            0.45 + motion_confidence * 0.25 + lift_confidence * 0.30,
        )
        if not bool(lift_profile.get("valid", False)):
            overall_confidence = min(overall_confidence, 0.69)

        return {
            "deadzone": round(deadzone, 2),
            "smoothing": round(smoothing, 3),
            "y_gain": round(y_gain, 2),
            "stationary_jitter_p95": round(jitter_p95, 2),
            "horizontal_span_px": round(horizontal_span, 1),
            "vertical_span_px": round(vertical_span, 1),
            "scale_spread": round(scale_spread, 3),
            "confidence": round(overall_confidence, 2),
            "lift_ready": bool(lift_profile.get("valid", False)),
            "lift_confidence": round(lift_confidence, 2),
            "lift_profile": lift_profile,
        }


class LandmarkTraceBuffer:
    """Thread-safe rolling trace that stores landmarks, never camera pixels."""

    def __init__(self, seconds: float = 8.0, assumed_fps: int = 30) -> None:
        capacity = max(60, round(float(seconds) * int(assumed_fps)))
        self._records: deque[dict[str, Any]] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def add(
        self,
        *,
        timestamp_ms: int,
        landmarks: list[Landmark] | None,
        status: str,
        latency_ms: float,
    ) -> None:
        record = {
            "timestamp_ms": int(timestamp_ms),
            "landmarks": landmarks,
            "status": status,
            "latency_ms": round(max(0.0, float(latency_ms)), 2),
        }
        with self._lock:
            self._records.append(record)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._records)

    def save(self, directory: Path, *, version: str, config: dict[str, Any]) -> Path:
        records = self.snapshot()
        if not records:
            raise RuntimeError("还没有可保存的追踪数据。")
        directory.mkdir(parents=True, exist_ok=True)
        timestamps = [record["timestamp_ms"] for record in records]
        elapsed_ms = max(1, timestamps[-1] - timestamps[0])
        fps = (len(records) - 1) * 1000.0 / elapsed_ms if len(records) > 1 else 0.0
        payload = {
            "format": "handpilot-landmark-trace-v1",
            "version": version,
            "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "privacy": "Contains hand landmarks and states only; no camera pixels.",
            "fps": round(fps, 2),
            "frames": [record["landmarks"] for record in records],
            "records": records,
            "config": config,
        }
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = directory / f"handpilot-trace-{stamp}.json"
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return path
