from __future__ import annotations

import queue
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from handpilot_config import log_path, resource_path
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
    "finger press: cursor locked": "手指操作准备：光标已冻结",
    "index: left click": "左键点击",
    "two fingers: right click": "双指轻点：右键点击",
    "middle: double click": "双击",
    "two fingers: gesture cancelled": "双指手势已取消",
    "gesture cancelled: palm move": "已退出手势，恢复光标",
    "hand move: clicks suppressed": "整手移动：已暂停点击识别",
    "multi-finger motion: click suppressed": "多指共同移动：已取消点击",
    "fist: preparing scroll": "正在识别握拳",
    "fist: scroll ready": "握拳滚轮已启用",
    "fist: scroll up": "握拳向上：向上滚动",
    "fist: scroll down": "握拳向下：向下滚动",
    "fist: scroll ended": "手掌张开：恢复光标",
    "four fingers: show desktop": "四指长按：已显示桌面",
    "desk calibrated": "桌面校准完成",
    "recalibrating desk": "正在重新校准",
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
            scroll_steps=int(c["scroll_steps"]),
            fist_scroll_sensitivity=float(c["fist_scroll_sensitivity"]),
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
            options = vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=model),
                running_mode=vision.RunningMode.VIDEO,
                num_hands=1,
                min_hand_detection_confidence=0.68,
                min_hand_presence_confidence=0.68,
                min_tracking_confidence=0.68,
            )

            self._emit("started", camera_index)
            last_frame_at = time.monotonic()
            last_timestamp_ms = 0
            status = "show desk hand"

            with vision.HandLandmarker.create_from_options(options) as landmarker:
                while not self._stop_event.is_set():
                    frame = frame_reader.read()
                    if frame is None:
                        continue

                    frame = cv2.flip(frame, 1)
                    inference_frame = self._resize_for_inference(frame)
                    rgb = cv2.cvtColor(inference_frame, cv2.COLOR_BGR2RGB)
                    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                    timestamp_ms = max(last_timestamp_ms + 1, time.monotonic_ns() // 1_000_000)
                    last_timestamp_ms = timestamp_ms
                    result = landmarker.detect_for_video(mp_image, timestamp_ms)

                    now = time.monotonic()
                    self._controller.add_frame_time(now - last_frame_at)
                    last_frame_at = now

                    if self._reset_event.is_set():
                        self._reset_event.clear()
                        self._controller.reset()
                        self._controller.start_contact_calibration()
                        status = "recalibrating desk"

                    if result.hand_landmarks:
                        hand = result.hand_landmarks[0]
                        status = self._controller.update(normalized_landmarks(hand))
                        if bool(self.config["show_landmarks"]):
                            draw_landmarks(frame, hand)
                    else:
                        self._controller.reset()
                        status = "show desk hand"

                    self._draw_status(frame, status, self._controller.fps_label())
                    self._emit(
                        "frame",
                        frame,
                        translate_status(status),
                        self._controller.fps_label(),
                    )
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
        target_width = max(0, int(self.config.get("inference_width", 640)))
        if target_width <= 0 or frame.shape[1] <= target_width:
            return frame
        scale = target_width / frame.shape[1]
        target_height = max(1, round(frame.shape[0] * scale))
        return cv2.resize(
            frame,
            (target_width, target_height),
            interpolation=cv2.INTER_AREA,
        )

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
            f"{fps}   index: left   middle: double   2-finger tap: right",
            (24, 68),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.39,
            (225, 230, 240),
            1,
        )
        cv2.putText(
            frame,
            "fist up/down: scroll   4-finger simultaneous hold: desktop",
            (24, 92),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (225, 230, 240),
            1,
        )
