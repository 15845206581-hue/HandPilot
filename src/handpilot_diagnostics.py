from __future__ import annotations

import json
import math
import statistics
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any


Landmark = tuple[float, float, float]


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
    """Three-stage calibration using only local hand landmarks."""

    STAGE_NAMES = (
        "1/3：保持手掌静止",
        "2/3：让手掌左右往返",
        "3/3：让手掌上下往返",
    )

    def __init__(self, frames_per_stage: int = 45) -> None:
        self.frames_per_stage = max(20, int(frames_per_stage))
        self.anchors: list[list[Landmark]] = [[], [], []]
        self.scales: list[list[float]] = [[], [], []]
        self.frame_count = 0

    @property
    def complete(self) -> bool:
        return self.frame_count >= self.frames_per_stage * 3

    def add(
        self,
        landmarks: list[Landmark],
        screen_width: int,
        screen_height: int,
    ) -> tuple[str, dict[str, float] | None]:
        if self.complete:
            return "智能校准完成", self.result(screen_width, screen_height)

        stage = min(2, self.frame_count // self.frames_per_stage)
        self.anchors[stage].append(_palm_anchor(landmarks))
        self.scales[stage].append(_palm_scale(landmarks))
        self.frame_count += 1
        stage_progress = len(self.anchors[stage]) / self.frames_per_stage
        status = f"智能校准 {self.STAGE_NAMES[stage]} {stage_progress:.0%}"
        if self.complete:
            return "智能校准完成", self.result(screen_width, screen_height)
        return status, None

    def result(self, screen_width: int, screen_height: int) -> dict[str, float]:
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
            y_gain = max(0.80, min(3.50, horizontal_span / vertical_span))
            motion_confidence = min(1.0, min(horizontal_span, vertical_span) / 90.0)
        else:
            y_gain = 2.20
            motion_confidence = 0.0

        scale_values = self.scales[2]
        scale_spread = 0.0
        if scale_values:
            median_scale = max(0.001, statistics.median(scale_values))
            scale_spread = (
                _percentile(scale_values, 0.95)
                - _percentile(scale_values, 0.05)
            ) / median_scale

        return {
            "deadzone": round(deadzone, 2),
            "smoothing": round(smoothing, 3),
            "y_gain": round(y_gain, 2),
            "stationary_jitter_p95": round(jitter_p95, 2),
            "horizontal_span_px": round(horizontal_span, 1),
            "vertical_span_px": round(vertical_span, 1),
            "scale_spread": round(scale_spread, 3),
            "confidence": round((0.45 + motion_confidence * 0.55), 2),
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
