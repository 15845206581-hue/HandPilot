from __future__ import annotations

import queue
import threading
import time
import traceback
from collections import deque
from pathlib import Path
from typing import Any

from handpilot_config import VERSION, local_data_dir, log_path, resource_path
from handpilot_diagnostics import AdaptiveCalibrationSession, LandmarkTraceBuffer
from handpilot_engine import (
    BaseOptions,
    DeskHandMouse,
    build_logger,
    cv2,
    draw_landmarks,
    mp,
    normalized_landmarks,
    vision,
)


STATUS_CN = {
    "show desk hand": "等待手掌进入画面",
    "palm move": "正在控制光标",
    "wrist rotate: cursor left": "手腕左转：光标向左",
    "wrist rotate: cursor right": "手腕右转：光标向右",
    "finger press: cursor locked": "手指操作准备：光标已冻结",
    "index: left click": "左键点击",
    "index: double click": "食指连按：双击",
    "index: double click disabled": "食指连按：双击已关闭",
    "two fingers: right click": "双指轻点：右键点击",
    "middle: no action": "中指单按：无动作",
    "two fingers: gesture cancelled": "双指手势已取消",
    "gesture cancelled: palm move": "已退出手势，恢复光标",
    "hand move: clicks suppressed": "整手移动：已暂停点击识别",
    "multi-finger motion: click suppressed": "多指共同移动：已取消点击",
    "fist: preparing scroll": "正在识别握拳",
    "fist: action ready": "握拳已启用：上下滚动 / 左右切换桌面",
    "fist: scroll ready": "握拳滚轮已启用",
    "fist: scroll up": "握拳向上：向上滚动",
    "fist: scroll down": "握拳向下：向下滚动",
    "fist: desktop ready": "握拳横移：桌面切换准备",
    "fist: show desktop": "握拳左滑：显示桌面",
    "fist: restore windows": "握拳右滑：返回窗口",
    "fist: desktop latched": "桌面操作已完成，张开手掌即可退出",
    "fist: action ended": "手掌张开：恢复光标",
    "desk calibrated": "桌面校准完成",
    "recalibrating desk": "正在重新校准",
    "lift candidate: cursor paused": "检测到抬手趋势：光标暂时冻结",
    "hand lifted: reposition": "手已抬起：可以重新放置",
    "hand placing: hold still": "正在落桌：请短暂保持稳定",
    "hand replaced: cursor reset": "重新放置完成：光标已无跳变接续",
}


def translate_status(status: str) -> str:
    if status in STATUS_CN:
        return STATUS_CN[status]
    if status.startswith("calibrating desk"):
        return "正在校准桌面 " + status.removeprefix("calibrating desk").strip()
    if status.startswith("hand lifted"):
        return "检测到抬手：已暂停"
    return status


class LatestFrameReader:
    """Continuously capture frames so inference never waits on the camera."""

    def __init__(self, cap) -> None:
        self.cap = cap
        self.frames: queue.Queue = queue.Queue(maxsize=1)
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._capture_loop,
            name="HandPilotCapture",
            daemon=True,
        )
        self._thread.start()

    def read(self, timeout: float = 0.35):
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return None

    def stop(self, timeout: float = 1.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout)

    def _capture_loop(self) -> None:
        while not self._stop_event.is_set():
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.01)
                continue
            try:
                self.frames.put_nowait(frame)
            except queue.Full:
                try:
                    self.frames.get_nowait()
                except queue.Empty:
                    pass
                try:
                    self.frames.put_nowait(frame)
                except queue.Full:
                    pass


class CameraWorker:
    def __init__(self, config: dict[str, Any], events: queue.Queue) -> None:
        self.config = config.copy()
        self.events = events
        self._stop_event = threading.Event()
        self._reset_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._controller: DeskHandMouse | None = None
        self._running = False
        self._calibration: AdaptiveCalibrationSession | None = None
        self._calibration_lock = threading.RLock()
        self._last_calibration_emit = 0.0
        self._last_calibration_signature: tuple[Any, ...] | None = None
        self._trace_buffer = LandmarkTraceBuffer(
            seconds=float(self.config.get("diagnostic_buffer_seconds", 8.0))
        )
        self._latency_samples: deque[float] = deque(maxlen=45)
        self._current_inference_width = int(self.config.get("inference_width", 640))
        self._last_width_adjusted_at = 0.0

    @property
    def running(self) -> bool:
        return self._running and self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="HandPilotCamera", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout)

    def reset_tracking(self) -> None:
        self._reset_event.set()

    def set_fist_scroll_sensitivity(self, value: float) -> None:
        sensitivity = max(1.0, min(10.0, float(value)))
        self.config["fist_scroll_sensitivity"] = sensitivity
        controller = self._controller
        if controller is not None:
            controller.set_fist_scroll_sensitivity(sensitivity)

    def update_live_settings(self, values: dict[str, Any]) -> None:
        self.config.update(values)
        controller = self._controller
        if controller is not None:
            controller.update_runtime_settings(values)

    def start_adaptive_calibration(self) -> None:
        with self._calibration_lock:
            self._calibration = AdaptiveCalibrationSession()
            self._last_calibration_emit = 0.0
            self._last_calibration_signature = None
            progress = self._calibration.progress()
        controller = self._controller
        if controller is not None:
            controller.reset()
        self._emit("calibration_progress", progress)

    def advance_adaptive_calibration(self) -> None:
        result = None
        with self._calibration_lock:
            calibration = self._calibration
            if calibration is None:
                return
            controller = self._controller
            screen_width = controller.mouse.screen_w if controller else 1920
            screen_height = controller.mouse.screen_h if controller else 1080
            advanced, result = calibration.advance_stage(
                screen_width,
                screen_height,
            )
            progress = calibration.progress()
            if result is not None:
                self._calibration = None
            self._last_calibration_signature = None
        if result is not None:
            self._apply_calibration_result(result)
        else:
            self._emit("calibration_progress", progress)
            if not advanced:
                self._emit("calibration_waiting", progress["feedback"])

    def cancel_adaptive_calibration(self) -> None:
        with self._calibration_lock:
            cancelled = self._calibration is not None
            self._calibration = None
            self._last_calibration_signature = None
        controller = self._controller
        if controller is not None:
            controller.reset()
        if cancelled:
            self._emit("calibration_cancelled")

    def _apply_calibration_result(self, calibration_result: dict[str, Any]) -> None:
        tuned = {
            key: calibration_result[key]
            for key in ("deadzone", "smoothing", "y_gain")
        }
        tuned["lift_profile"] = calibration_result["lift_profile"]
        tuned["contact_gate"] = bool(calibration_result["lift_ready"])
        self.config.update(tuned)
        controller = self._controller
        if controller is not None:
            controller.update_runtime_settings(tuned)
        self._emit("calibration_complete", calibration_result)

    def _maybe_emit_calibration_progress(
        self,
        progress: dict[str, Any],
        now: float,
    ) -> None:
        signature = (
            progress["stage"],
            progress["progress"],
            progress["ready"],
            progress["feedback"],
        )
        if (
            signature != self._last_calibration_signature
            or now - self._last_calibration_emit >= 0.18
        ):
            self._last_calibration_signature = signature
            self._last_calibration_emit = now
            self._emit("calibration_progress", progress)

    def save_diagnostic_trace(self) -> None:
        try:
            path = self._trace_buffer.save(
                local_data_dir() / "diagnostics",
                version=VERSION,
                config=self.config.copy(),
            )
            self._emit("trace_saved", str(path))
        except Exception as exc:
            self._emit("trace_error", str(exc))

    def _emit(self, kind: str, *payload: Any) -> None:
        item = (kind, *payload)
        try:
            self.events.put_nowait(item)
        except queue.Full:
            if kind != "frame":
                try:
                    self.events.get_nowait()
                    self.events.put_nowait(item)
                except queue.Empty:
                    pass

    def _build_controller(self, logger) -> DeskHandMouse:
        c = self.config
        return DeskHandMouse(
            sensitivity=float(c["sensitivity"]),
            y_gain=float(c["y_gain"]),
            perspective_strength=float(c["perspective_strength"]),
            perspective_max_gain=float(c["perspective_max_gain"]),
            smoothing=float(c["smoothing"]),
            deadzone=float(c["deadzone"]),
            max_step=float(c["max_step"]),
            accel_gain=float(c["accel_gain"]),
            accel_at=float(c["accel_at"]),
            accel_max_multiplier=float(c["accel_max_multiplier"]),
            tap_delta=float(c["tap_delta"]),
            tap_motion_gate=float(c["tap_motion_gate"]),
            tap_time=float(c["tap_time"]),
            tap_cooldown=float(c["tap_cooldown"]),
            press_click_delta=float(c["press_click_delta"]),
            press_release_delta=float(c["press_release_delta"]),
            press_velocity_delta=float(c["press_velocity_delta"]),
            press_click_cooldown=float(c["press_click_cooldown"]),
            right_combo_window=float(c["right_combo_window"]),
            index_retrigger_cooldown=float(c["index_retrigger_cooldown"]),
            index_double_click_window=float(c["index_double_click_window"]),
            scroll_steps=int(c["scroll_steps"]),
            fist_scroll_sensitivity=float(c["fist_scroll_sensitivity"]),
            desktop_swipe_distance_px=float(c["desktop_swipe_distance_px"]),
            rotation_sensitivity=float(c["rotation_sensitivity"]),
            move_spread_open=float(c["move_spread_open"]),
            move_spread_close=float(c["move_spread_close"]),
            contact_gate=bool(c["contact_gate"]),
            contact_calibration_frames=int(c["contact_calibration_frames"]),
            contact_threshold=float(c["contact_threshold"]),
            contact_scale_threshold=float(c["contact_scale_threshold"]),
            contact_finger_threshold=float(c["contact_finger_threshold"]),
            contact_flat_z_threshold=float(c["contact_flat_z_threshold"]),
            invert_y=bool(c["invert_y"]),
            logger=logger,
            enable_left_click=bool(c["enable_left_click"]),
            enable_double_click=bool(c["enable_double_click"]),
            enable_right_click=bool(c["enable_right_click"]),
            enable_fist_scroll=bool(c["enable_fist_scroll"]),
            enable_show_desktop=bool(c["enable_show_desktop"]),
            lift_profile=c.get("lift_profile", {}),
        )

    def _open_camera(self):
        requested_index = int(self.config["camera"])
        candidates = [requested_index]
        candidates.extend(index for index in range(4) if index != requested_index)

        for index in candidates:
            cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
            if not cap.isOpened():
                cap.release()
                cap = cv2.VideoCapture(index)
            if not cap.isOpened():
                cap.release()
                continue

            cap.set(cv2.CAP_PROP_FRAME_WIDTH, int(self.config["width"]))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(self.config["height"]))
            cap.set(cv2.CAP_PROP_FPS, 30)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            return cap, index

        return None, None

    def _run(self) -> None:
        self._running = True
        logger = build_logger(str(log_path()), True)
        cap = None
        frame_reader = None
        result_queue: queue.Queue = queue.Queue(maxsize=1)
        try:
            model = resource_path("hand_landmarker.task")
            if not Path(model).exists():
                raise FileNotFoundError(f"手部模型缺失：{model}")

            cap, camera_index = self._open_camera()
            if cap is None:
                raise RuntimeError(
                    f"无法打开摄像头 {self.config['camera']}。"
                    "请检查摄像头编号、隐私权限，或关闭正在占用摄像头的程序。"
                )

            self._controller = self._build_controller(logger)
            frame_reader = LatestFrameReader(cap)
            frame_reader.start()

            def on_result(result, output_image, timestamp_ms: int) -> None:
                try:
                    rgb = output_image.numpy_view()
                    preview_frame = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                    landmarks = None
                    if result.hand_landmarks:
                        hand = result.hand_landmarks[0]
                        landmarks = normalized_landmarks(hand)
                        if bool(self.config.get("show_landmarks", True)):
                            draw_landmarks(preview_frame, hand)
                    item = (int(timestamp_ms), preview_frame, landmarks)
                    try:
                        result_queue.put_nowait(item)
                    except queue.Full:
                        try:
                            result_queue.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            result_queue.put_nowait(item)
                        except queue.Full:
                            pass
                except Exception as exc:
                    logger.exception("live stream callback failed")
                    self._emit("error", str(exc), traceback.format_exc())
                    self._stop_event.set()

            options = vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=model),
                running_mode=vision.RunningMode.LIVE_STREAM,
                num_hands=1,
                min_hand_detection_confidence=0.68,
                min_hand_presence_confidence=0.68,
                min_tracking_confidence=0.68,
                result_callback=on_result,
            )

            self._emit("started", camera_index)
            last_frame_at = time.monotonic()
            last_preview_at = 0.0
            last_timestamp_ms = 0
            status = "show desk hand"

            with vision.HandLandmarker.create_from_options(options) as landmarker:
                while not self._stop_event.is_set():
                    frame = frame_reader.read(timeout=0.02)
                    if frame is not None:
                        frame = cv2.flip(frame, 1)
                        inference_frame = self._resize_for_inference(frame)
                        rgb = cv2.cvtColor(inference_frame, cv2.COLOR_BGR2RGB)
                        mp_image = mp.Image(
                            image_format=mp.ImageFormat.SRGB,
                            data=rgb,
                        )
                        timestamp_ms = max(
                            last_timestamp_ms + 1,
                            time.monotonic_ns() // 1_000_000,
                        )
                        last_timestamp_ms = timestamp_ms
                        landmarker.detect_async(mp_image, timestamp_ms)

                    latest_result = None
                    try:
                        while True:
                            latest_result = result_queue.get_nowait()
                    except queue.Empty:
                        pass
                    if latest_result is None:
                        continue

                    result_timestamp_ms, preview_frame, landmarks = latest_result
                    now = time.monotonic()
                    latency_ms = max(
                        0.0,
                        now * 1000.0 - result_timestamp_ms,
                    )
                    self._latency_samples.append(latency_ms)
                    self._controller.add_frame_time(now - last_frame_at)
                    last_frame_at = now
                    self._adapt_inference_width(now)

                    if self._reset_event.is_set():
                        self._reset_event.clear()
                        self._controller.reset()
                        self._controller.start_contact_calibration()
                        status = "recalibrating desk"

                    with self._calibration_lock:
                        calibration = self._calibration
                        if calibration is not None:
                            self._controller.reset()
                            if landmarks is None:
                                status = "个性化校准：请把手掌放入画面"
                                progress = calibration.progress()
                                progress["feedback"] = "请把手掌完整放入摄像头画面"
                            else:
                                status, _ = calibration.add(
                                    landmarks,
                                    self._controller.mouse.screen_w,
                                    self._controller.mouse.screen_h,
                                )
                                progress = calibration.progress()
                        else:
                            progress = None
                    if calibration is not None:
                        assert progress is not None
                        self._maybe_emit_calibration_progress(progress, now)
                    elif landmarks is not None:
                        status = self._controller.update(landmarks)
                    else:
                        self._controller.reset()
                        status = "show desk hand"

                    self._trace_buffer.add(
                        timestamp_ms=result_timestamp_ms,
                        landmarks=landmarks,
                        status=status,
                        latency_ms=latency_ms,
                    )
                    performance = self._performance_label()
                    preview_interval = 1.0 / max(
                        5,
                        int(self.config.get("preview_fps", 15)),
                    )
                    if now - last_preview_at >= preview_interval:
                        overlay_status = status if status.isascii() else "adaptive calibration"
                        self._draw_status(
                            preview_frame,
                            overlay_status,
                            performance,
                        )
                        self._emit(
                            "frame",
                            preview_frame,
                            translate_status(status),
                            performance,
                        )
                        last_preview_at = now
        except Exception as exc:
            logger.exception("camera worker failed")
            self._emit("error", str(exc), traceback.format_exc())
        finally:
            if frame_reader is not None:
                frame_reader.stop()
            if cap is not None:
                cap.release()
            self._controller = None
            self._running = False
            self._emit("stopped")

    def _resize_for_inference(self, frame):
        target_width = max(0, int(self._current_inference_width))
        if target_width <= 0 or frame.shape[1] <= target_width:
            return frame
        scale = target_width / frame.shape[1]
        target_height = max(1, round(frame.shape[0] * scale))
        return cv2.resize(
            frame,
            (target_width, target_height),
            interpolation=cv2.INTER_AREA,
        )

    def _performance_label(self) -> str:
        fps = self._controller.fps_label() if self._controller else "FPS --"
        if not self._latency_samples:
            return fps
        latency = sum(self._latency_samples) / len(self._latency_samples)
        return f"{fps} · {latency:.0f} ms · {self._current_inference_width}px"

    def _adapt_inference_width(self, now: float) -> None:
        if not bool(self.config.get("adaptive_inference", True)):
            return
        if len(self._latency_samples) < 30 or now - self._last_width_adjusted_at < 2.5:
            return
        maximum = max(320, int(self.config.get("inference_width", 640)))
        minimum = max(320, min(maximum, int(self.config.get("inference_min_width", 480))))
        p95 = sorted(self._latency_samples)[
            round((len(self._latency_samples) - 1) * 0.95)
        ]
        new_width = self._current_inference_width
        if p95 > 78.0 and new_width > minimum:
            new_width = max(minimum, new_width - 80)
        elif p95 < 38.0 and new_width < maximum:
            new_width = min(maximum, new_width + 80)
        if new_width != self._current_inference_width:
            self._current_inference_width = new_width
            self._latency_samples.clear()
            self._emit("inference_width", new_width)
        self._last_width_adjusted_at = now

    @staticmethod
    def _draw_status(frame, status: str, fps: str) -> None:
        cv2.rectangle(frame, (12, 12), (620, 106), (10, 18, 31), -1)
        color = (80, 225, 170) if status != "show desk hand" else (80, 180, 255)
        cv2.putText(
            frame,
            f"HandPilot  |  {status}",
            (24, 43),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.66,
            color,
            2,
        )
        cv2.putText(
            frame,
            f"{fps}   index: left / rapid double   2-finger tap: right",
            (24, 68),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.39,
            (225, 230, 240),
            1,
        )
        cv2.putText(
            frame,
            "fist up/down: scroll   fist left/right: desktop/windows",
            (24, 92),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (225, 230, 240),
            1,
        )
