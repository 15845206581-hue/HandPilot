#!/usr/bin/env python
"""
Desk-angle hand mouse.

Designed for a hand resting on a desk:
  - Palm movement controls the cursor relatively, like a touchpad.
  - Index finger press sends left click.
  - Index + middle finger tap sends right click.
  - Middle finger press sends double click.
  - A closed fist moving vertically scrolls.
  - Four-finger hold shows the Windows desktop.
  - Press r in the preview window to recalibrate the desk contact level.
  - Press q or Esc in the preview window to quit.
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import math
import os
import sys
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from typing import Deque, Optional, Tuple

os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOCAL_DEPS_DIR = os.path.join(BASE_DIR, "_deps")
LOCAL_MODEL_PATH = os.path.join(BASE_DIR, "hand_landmarker.task")
if os.path.isdir(LOCAL_DEPS_DIR) and LOCAL_DEPS_DIR not in sys.path:
    sys.path.insert(0, LOCAL_DEPS_DIR)

try:
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions
    from mediapipe.tasks.python import vision
except ImportError as exc:
    print(f"Missing dependency: {exc}", file=sys.stderr)
    raise SystemExit(1) from exc


Landmark = Tuple[float, float, float]
ContactMetrics = Tuple[float, float, float, float]
WINDOW_NAME = "Desk Hand Mouse - Q/Esc to quit"
HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class WinMouse:
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_WHEEL = 0x0800
    VK_LWIN = 0x5B
    VK_D = 0x44
    KEYEVENTF_KEYUP = 0x0002

    def __init__(self) -> None:
        self.user32 = ctypes.windll.user32
        self.screen_w = self.user32.GetSystemMetrics(0)
        self.screen_h = self.user32.GetSystemMetrics(1)

    def position(self) -> Tuple[int, int]:
        point = POINT()
        self.user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def move_to(self, x: float, y: float) -> None:
        self.user32.SetCursorPos(int(round(x)), int(round(y)))

    def click(self, button: str) -> None:
        if button == "left":
            down, up = self.MOUSEEVENTF_LEFTDOWN, self.MOUSEEVENTF_LEFTUP
        else:
            down, up = self.MOUSEEVENTF_RIGHTDOWN, self.MOUSEEVENTF_RIGHTUP
        self.user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.012)
        self.user32.mouse_event(up, 0, 0, 0, 0)

    def double_click(self, button: str = "left") -> None:
        self.click(button)
        time.sleep(0.075)
        self.click(button)

    def scroll(self, steps: int) -> None:
        self.user32.mouse_event(self.MOUSEEVENTF_WHEEL, 0, 0, int(steps) * 120, 0)

    def show_desktop(self) -> None:
        self.user32.keybd_event(self.VK_LWIN, 0, 0, 0)
        self.user32.keybd_event(self.VK_D, 0, 0, 0)
        self.user32.keybd_event(self.VK_D, 0, self.KEYEVENTF_KEYUP, 0)
        self.user32.keybd_event(self.VK_LWIN, 0, self.KEYEVENTF_KEYUP, 0)


class TapDetector:
    def __init__(self, delta: float, max_time: float, cooldown: float) -> None:
        self.delta = delta
        self.max_time = max_time
        self.cooldown = cooldown
        self.last_signal: Optional[float] = None
        self.direction = 0
        self.started_at = 0.0
        self.last_click_at = 0.0

    def update(self, signal: float, now: float) -> bool:
        if self.last_signal is None:
            self.last_signal = signal
            return False

        diff = signal - self.last_signal
        self.last_signal = signal

        if now - self.last_click_at < self.cooldown:
            return False

        if self.direction == 0:
            if abs(diff) >= self.delta:
                self.direction = 1 if diff > 0 else -1
                self.started_at = now
            return False

        if now - self.started_at > self.max_time:
            self.direction = 0
            return False

        if diff * self.direction <= -self.delta:
            self.direction = 0
            self.last_click_at = now
            return True

        return False

    def reset(self) -> None:
        self.last_signal = None
        self.direction = 0

    def suppress(self, now: float) -> None:
        self.direction = 0
        self.last_click_at = now


class PressPoseDetector:
    def __init__(self, press_delta: float, release_delta: float, velocity_delta: float, cooldown: float) -> None:
        self.press_delta = press_delta
        self.release_delta = release_delta
        self.velocity_delta = velocity_delta
        self.cooldown = cooldown
        self.baseline: Optional[float] = None
        self.last_signal: Optional[float] = None
        self.pressed = False
        self.intent_active = False
        self.last_click_at = 0.0
        self.last_velocity = 0.0
        self.current_diff = 0.0

    def update(self, signal: float, now: float) -> bool:
        if self.baseline is None:
            self.baseline = signal
            self.last_signal = signal
            self.intent_active = False
            return False

        if self.last_signal is None:
            self.last_signal = signal
            self.intent_active = False
            return False

        velocity = signal - self.last_signal
        self.last_signal = signal
        diff = signal - self.baseline
        self.last_velocity = velocity
        self.current_diff = diff
        self.intent_active = self.pressed or (
            velocity >= self.velocity_delta * 0.45
            and diff >= self.press_delta * 0.35
        )

        if self.pressed:
            if diff <= self.release_delta:
                self.pressed = False
                self.intent_active = False
                self.baseline = self.baseline * 0.75 + signal * 0.25
            return False

        if now - self.last_click_at < self.cooldown:
            self.intent_active = False
            self._follow_baseline(signal, velocity)
            return False

        if velocity >= self.velocity_delta and diff >= self.press_delta:
            self.pressed = True
            self.intent_active = True
            self.last_click_at = now
            return True

        self._follow_baseline(signal, velocity)
        return False

    def _follow_baseline(self, signal: float, velocity: float) -> None:
        if self.baseline is None:
            self.baseline = signal
            return
        if velocity >= self.velocity_delta:
            return
        diff = signal - self.baseline
        follow = 0.025 if diff > 0 else 0.14
        self.baseline = self.baseline * (1.0 - follow) + signal * follow

    def reset(self) -> None:
        self.baseline = None
        self.last_signal = None
        self.pressed = False
        self.intent_active = False
        self.last_velocity = 0.0
        self.current_diff = 0.0


class DeskHandMouse:
    DESKTOP_HOLD_TIME = 1.00
    FOUR_FINGER_COMBO_WINDOW = 0.18
    TWO_FINGER_TAP_MAX_TIME = 0.65
    TWO_FINGER_SLIDE_CANCEL_THRESHOLD = 0.014
    FIST_ENTER_SCORE = 0.78
    FIST_EXIT_SCORE = 0.86
    FIST_ENTER_FRAMES = 3
    FIST_EXIT_FRAMES = 2
    FIST_SCROLL_STEP_PX = 22.0
    GESTURE_CANCEL_PALM_PX = 70.0
    PALM_CORE_AGREEMENT_PX = 4.0
    CLICK_HAND_MOTION_FRAMES = 6
    SINGLE_FINGER_OTHER_RATIO = 0.58
    SINGLE_FINGER_OTHER_FLOOR = 0.60
    WRIST = 0
    INDEX_TIP = 8
    INDEX_PIP = 6
    INDEX_MCP = 5
    THUMB_TIP = 4
    MIDDLE_TIP = 12
    MIDDLE_PIP = 10
    MIDDLE_MCP = 9
    RING_TIP = 16
    RING_PIP = 14
    RING_MCP = 13
    PINKY_TIP = 20
    PINKY_PIP = 18
    PINKY_MCP = 17

    def __init__(
        self,
        sensitivity: float,
        y_gain: float,
        perspective_strength: float,
        perspective_max_gain: float,
        smoothing: float,
        deadzone: float,
        max_step: float,
        accel_gain: float,
        accel_at: float,
        accel_max_multiplier: float,
        tap_delta: float,
        tap_motion_gate: float,
        tap_time: float,
        tap_cooldown: float,
        press_click_delta: float,
        press_release_delta: float,
        press_velocity_delta: float,
        press_click_cooldown: float,
        right_combo_window: float,
        scroll_steps: int,
        fist_scroll_sensitivity: float,
        move_spread_open: float,
        move_spread_close: float,
        contact_gate: bool,
        contact_calibration_frames: int,
        contact_threshold: float,
        contact_scale_threshold: float,
        contact_finger_threshold: float,
        contact_flat_z_threshold: float,
        invert_y: bool,
        logger: logging.Logger,
    ) -> None:
        self.sensitivity = sensitivity
        self.y_gain = max(0.1, y_gain)
        self.perspective_strength = max(0.0, perspective_strength)
        self.perspective_max_gain = max(1.0, perspective_max_gain)
        self.smoothing = smoothing
        self.deadzone = deadzone
        self.max_step = max_step
        self.accel_gain = max(0.0, accel_gain)
        self.accel_at = max(0.1, accel_at)
        self.accel_max_multiplier = max(1.0, accel_max_multiplier)
        self.tap_motion_gate = tap_motion_gate
        self.press_click_cooldown = press_click_cooldown
        self.right_combo_window = right_combo_window
        self.scroll_steps = max(1, int(scroll_steps))
        self.fist_scroll_sensitivity = max(
            1.0,
            min(10.0, float(fist_scroll_sensitivity)),
        )
        self.move_spread_open = move_spread_open
        self.move_spread_close = move_spread_close
        self.contact_gate = contact_gate
        self.contact_calibration_frames = max(1, contact_calibration_frames)
        self.contact_threshold = contact_threshold
        self.contact_scale_threshold = contact_scale_threshold
        self.contact_finger_threshold = contact_finger_threshold
        self.contact_flat_z_threshold = contact_flat_z_threshold
        self.invert_y = invert_y
        self.logger = logger
        self.mouse = WinMouse()
        self.last_palm: Optional[Landmark] = None
        self.filtered_palm: Optional[Landmark] = None
        self.last_palm_speed = 0.0
        self.last_motion_direction: Optional[Tuple[float, float]] = None
        self.motion_direction_streak = 0
        self.last_palm_core_points: Optional[tuple[Landmark, ...]] = None
        self.cursor_palm_core: Optional[Landmark] = None
        self.contact_baseline: Optional[ContactMetrics] = None
        self.contact_samples: list[ContactMetrics] = []
        self.calibrating_contact = contact_gate
        self.last_contact_debug_at = 0.0
        self.index_tap = TapDetector(tap_delta, tap_time, tap_cooldown)
        self.middle_tap = TapDetector(tap_delta, tap_time, tap_cooldown)
        self.index_press = PressPoseDetector(
            press_click_delta,
            press_release_delta,
            press_velocity_delta,
            press_click_cooldown,
        )
        self.middle_press = PressPoseDetector(
            press_click_delta,
            press_release_delta,
            press_velocity_delta,
            press_click_cooldown,
        )
        self.ring_press = PressPoseDetector(
            press_click_delta,
            press_release_delta,
            press_velocity_delta,
            press_click_cooldown,
        )
        self.pinky_press = PressPoseDetector(
            press_click_delta,
            press_release_delta,
            press_velocity_delta,
            press_click_cooldown,
        )
        self.pending_index_at: Optional[float] = None
        self.pending_middle_at: Optional[float] = None
        self.pending_index_isolated = False
        self.pending_middle_isolated = False
        self.pending_index_strength = 0.0
        self.pending_middle_strength = 0.0
        self.two_finger_started_at: Optional[float] = None
        self.two_finger_last_y: Optional[float] = None
        self.four_finger_started_at: Optional[float] = None
        self.four_finger_event_at: list[Optional[float]] = [None, None, None, None]
        self.gesture_lock_palm: Optional[Landmark] = None
        self.fist_active = False
        self.fist_enter_streak = 0
        self.fist_exit_streak = 0
        self.fist_last_palm_y: Optional[float] = None
        self.fist_scroll_accum_px = 0.0
        self.perspective_reference_scale: Optional[float] = None
        self.perspective_filtered_scale: Optional[float] = None
        self.last_perspective_gain = 1.0
        self.last_button_click_at = 0.0
        self.click_palm_history: Deque[Landmark] = deque(
            maxlen=self.CLICK_HAND_MOTION_FRAMES
        )
        self.fps_samples: Deque[float] = deque(maxlen=30)

    def update(self, lm: list[Landmark]) -> str:
        now = time.monotonic()
        palm = self._palm_anchor(lm)
        cursor_palm = self._cursor_palm_anchor(lm)
        palm_scale = self._palm_scale(lm)
        perspective_gain = self._update_perspective_gain(palm_scale)

        contact_ok, contact_status = self._update_contact(lm, palm)
        if not contact_ok:
            self.reset_motion()
            return contact_status

        # Cursor locking used to clear the normal motion baseline every frame,
        # which made a stuck finger/scroll state impossible to escape by moving
        # the hand. Keep an independent lock anchor so a deliberate palm move
        # always acts as an emergency exit back to cursor control.
        if (
            self.gesture_lock_palm is not None
            and self._gesture_cancel_distance(cursor_palm)
            >= self.GESTURE_CANCEL_PALM_PX
        ):
            self.reset_click_tracking()
            self.last_button_click_at = 0.0
            self.reset_cursor_motion()
            self._move_from_palm(cursor_palm, perspective_gain)
            self.logger.debug("gesture cancelled by palm movement")
            return "gesture cancelled: palm move"

        fist_status = self._update_fist(lm, cursor_palm, perspective_gain)
        if fist_status is not None:
            self.reset_click_tracking()
            self.reset_cursor_motion()
            return fist_status

        # Estimate this frame's palm motion before changing the real cursor.
        # This lets a finger press freeze the cursor on the very frame where
        # the click is recognized, instead of one frame too late.
        palm_motion = self._preview_palm_motion(cursor_palm, perspective_gain)
        click_hand_motion = self._click_hand_motion(
            cursor_palm,
            perspective_gain,
        )
        if max(palm_motion, click_hand_motion) > self.tap_motion_gate:
            self.reset_click_tracking()
            self._move_from_palm(cursor_palm, perspective_gain)
            return "hand move: clicks suppressed"

        index_signal = self._finger_tap_signal(lm, self.INDEX_TIP, self.INDEX_PIP, self.INDEX_MCP)
        middle_signal = self._finger_tap_signal(lm, self.MIDDLE_TIP, self.MIDDLE_PIP, self.MIDDLE_MCP)
        ring_signal = self._finger_tap_signal(lm, self.RING_TIP, self.RING_PIP, self.RING_MCP)
        pinky_signal = self._finger_tap_signal(lm, self.PINKY_TIP, self.PINKY_PIP, self.PINKY_MCP)
        two_finger_y = (lm[self.INDEX_TIP][1] + lm[self.MIDDLE_TIP][1]) / 2.0

        click_status = self._update_clicks(
            index_signal,
            middle_signal,
            ring_signal,
            pinky_signal,
            now,
            two_finger_y=two_finger_y,
        )
        if click_status:
            if self.gesture_lock_palm is None:
                self.gesture_lock_palm = cursor_palm
            self.reset_cursor_motion()
            return click_status

        if self._click_in_progress():
            if self.gesture_lock_palm is None:
                self.gesture_lock_palm = cursor_palm
            self.reset_cursor_motion()
            return "finger press: cursor locked"

        self.gesture_lock_palm = None
        self._move_from_palm(cursor_palm, perspective_gain)

        return "palm move"

    def add_frame_time(self, seconds: float) -> None:
        if seconds > 0:
            self.fps_samples.append(1.0 / seconds)

    def fps_label(self) -> str:
        if len(self.fps_samples) < 2:
            return "FPS --"
        return f"FPS {sum(self.fps_samples) / len(self.fps_samples):4.1f}"

    def reset(self) -> None:
        self.reset_motion()

    def reset_motion(self) -> None:
        self.reset_cursor_motion()
        self.reset_click_tracking()
        self.reset_fist_tracking()
        self.reset_palm_core_tracking()
        self.click_palm_history.clear()

    def reset_cursor_motion(self) -> None:
        self.last_palm = None
        self.filtered_palm = None
        self.last_palm_speed = 0.0
        self.last_motion_direction = None
        self.motion_direction_streak = 0

    def reset_palm_core_tracking(self) -> None:
        self.last_palm_core_points = None
        self.cursor_palm_core = None

    def reset_click_tracking(self) -> None:
        self.index_tap.reset()
        self.middle_tap.reset()
        self.index_press.reset()
        self.middle_press.reset()
        self.ring_press.reset()
        self.pinky_press.reset()
        self.pending_index_at = None
        self.pending_middle_at = None
        self.pending_index_isolated = False
        self.pending_middle_isolated = False
        self.pending_index_strength = 0.0
        self.pending_middle_strength = 0.0
        self._reset_two_finger_gesture()
        self.four_finger_started_at = None
        self.four_finger_event_at = [None, None, None, None]
        self.gesture_lock_palm = None

    def _click_in_progress(self) -> bool:
        return (
            time.monotonic() - self.last_button_click_at < self.press_click_cooldown
            or self.pending_index_at is not None
            or self.pending_middle_at is not None
            or self.two_finger_started_at is not None
            or self.four_finger_started_at is not None
            or self.index_press.intent_active
            or self.middle_press.intent_active
            or self.ring_press.intent_active
            or self.pinky_press.intent_active
            or self.index_press.pressed
            or self.middle_press.pressed
            or self.ring_press.pressed
            or self.pinky_press.pressed
        )

    def start_contact_calibration(self) -> None:
        if not self.contact_gate:
            return
        self.contact_baseline = None
        self.contact_samples.clear()
        self.calibrating_contact = True
        self.perspective_reference_scale = None
        self.perspective_filtered_scale = None
        self.last_perspective_gain = 1.0
        self.reset_motion()
        self.logger.info("desk contact calibration started")

    def _update_contact(self, lm: list[Landmark], palm: Landmark) -> tuple[bool, str]:
        if not self.contact_gate:
            return True, "palm move"

        metrics = self._contact_metrics(lm, palm)
        if self.calibrating_contact or self.contact_baseline is None:
            self.contact_samples.append(metrics)
            sample_count = len(self.contact_samples)
            if sample_count >= self.contact_calibration_frames:
                self.contact_baseline = tuple(
                    sum(sample[i] for sample in self.contact_samples) / sample_count
                    for i in range(4)
                )
                self.contact_samples.clear()
                self.calibrating_contact = False
                self.logger.info(
                    "desk contact baseline z=%.5f scale=%.5f finger_y=%.5f flat_z=%.5f",
                    self.contact_baseline[0],
                    self.contact_baseline[1],
                    self.contact_baseline[2],
                    self.contact_baseline[3],
                )
                return False, "desk calibrated"
            return False, f"calibrating desk {sample_count}/{self.contact_calibration_frames}"

        base_z, base_scale, base_finger_y, base_flat_z = self.contact_baseline
        z_error = abs(metrics[0] - base_z)
        scale_error = abs(metrics[1] - base_scale) / max(base_scale, 0.001)
        finger_error = abs(metrics[2] - base_finger_y)
        flat_z_error = abs(metrics[3] - base_flat_z)

        reasons = []
        if z_error > self.contact_threshold:
            reasons.append("z")
        if scale_error > self.contact_scale_threshold:
            reasons.append("scale")
        if finger_error > self.contact_finger_threshold:
            reasons.append("finger")
        if flat_z_error > self.contact_flat_z_threshold:
            reasons.append("flat")

        if reasons:
            now = time.monotonic()
            if now - self.last_contact_debug_at >= 0.35:
                self.last_contact_debug_at = now
                self.logger.debug(
                    "contact paused by %s: z=%.4f scale=%.3f finger=%.4f flat=%.4f",
                    "+".join(reasons),
                    z_error,
                    scale_error,
                    finger_error,
                    flat_z_error,
                )
            return False, f"hand lifted: paused {reasons[0]}"
        return True, "desk contact"

    def _four_finger_spread(self, lm: list[Landmark]) -> float:
        palm_width = max(self._distance(lm[self.INDEX_MCP], lm[self.PINKY_MCP]), 0.001)
        gaps = (
            self._distance(lm[self.INDEX_TIP], lm[self.MIDDLE_TIP]),
            self._distance(lm[self.MIDDLE_TIP], lm[self.RING_TIP]),
            self._distance(lm[self.RING_TIP], lm[self.PINKY_TIP]),
        )
        return sum(gaps) / palm_width

    def _update_clicks(
        self,
        index_signal: float,
        middle_signal: float,
        ring_signal: float,
        pinky_signal: float,
        now: float,
        two_finger_y: Optional[float] = None,
    ) -> Optional[str]:
        index_event = self.index_press.update(index_signal, now)
        middle_event = self.middle_press.update(middle_signal, now)
        ring_event = self.ring_press.update(ring_signal, now)
        pinky_event = self.pinky_press.update(pinky_signal, now)
        for event_index, event in enumerate(
            (index_event, middle_event, ring_event, pinky_event)
        ):
            if event:
                self.four_finger_event_at[event_index] = now

        if now - self.last_button_click_at < self.press_click_cooldown:
            self.pending_index_at = None
            self.pending_middle_at = None
            self._reset_two_finger_gesture()
            self.four_finger_started_at = None
            self.four_finger_event_at = [None, None, None, None]
            return None

        all_four_pressed = (
            self.index_press.pressed
            and self.middle_press.pressed
            and self.ring_press.pressed
            and self.pinky_press.pressed
        )
        four_events_ready = all(
            event_at is not None for event_at in self.four_finger_event_at
        )
        simultaneous_four_press = (
            all_four_pressed
            and four_events_ready
            and max(self.four_finger_event_at) - min(self.four_finger_event_at)
            <= self.FOUR_FINGER_COMBO_WINDOW
        )
        if simultaneous_four_press or (
            self.four_finger_started_at is not None and all_four_pressed
        ):
            self.pending_index_at = None
            self.pending_middle_at = None
            self._reset_two_finger_gesture()
            if self.four_finger_started_at is None:
                self.four_finger_started_at = now
            elif now - self.four_finger_started_at >= self.DESKTOP_HOLD_TIME:
                self.mouse.show_desktop()
                self.last_button_click_at = now
                self._reset_press_detectors()
                self.logger.debug("four-finger hold show desktop")
                return "four fingers: show desktop"
            return None

        if self.four_finger_started_at is not None:
            # A partial four-finger press must not fall through into a click
            # when the user releases before the one-second desktop hold.
            self._reset_press_detectors()
            return None

        if index_event:
            self.pending_index_at = now
            self.pending_index_strength = self._press_motion_strength(
                self.index_press
            )
            self.pending_index_isolated = self._single_press_isolated(0)
        if middle_event:
            self.pending_middle_at = now
            self.pending_middle_strength = self._press_motion_strength(
                self.middle_press
            )
            self.pending_middle_isolated = self._single_press_isolated(1)

        if self.two_finger_started_at is not None:
            if self.index_press.pressed and self.middle_press.pressed:
                if self._paired_press_has_extra_finger_motion():
                    self._reset_primary_press_detectors()
                    self.logger.debug(
                        "two-finger gesture cancelled by extra finger motion"
                    )
                    return "multi-finger motion: click suppressed"
                if (
                    two_finger_y is not None
                    and self.two_finger_last_y is not None
                    and abs(two_finger_y - self.two_finger_last_y)
                    >= self.TWO_FINGER_SLIDE_CANCEL_THRESHOLD
                ):
                    self._reset_primary_press_detectors()
                    self.logger.debug("two-finger slide cancelled; fist owns scrolling")
                    return "two fingers: gesture cancelled"
                if now - self.two_finger_started_at > self.TWO_FINGER_TAP_MAX_TIME:
                    self._reset_primary_press_detectors()
                    self.logger.debug("two-finger hold cancelled")
                    return "two fingers: gesture cancelled"
                return None

            duration = now - self.two_finger_started_at
            self._reset_primary_press_detectors()
            if duration <= self.TWO_FINGER_TAP_MAX_TIME:
                self.mouse.click("right")
                self.last_button_click_at = now
                self.logger.debug("two-finger tap right click")
                return "two fingers: right click"
            return None

        if self.pending_index_at is not None and self.pending_middle_at is not None:
            if abs(self.pending_index_at - self.pending_middle_at) <= self.right_combo_window:
                if self._paired_press_has_extra_finger_motion():
                    self._reset_primary_press_detectors()
                    self.logger.debug(
                        "right click suppressed by extra finger motion"
                    )
                    return "multi-finger motion: click suppressed"
                self.pending_index_at = None
                self.pending_middle_at = None
                self.pending_index_isolated = False
                self.pending_middle_isolated = False
                self.pending_index_strength = 0.0
                self.pending_middle_strength = 0.0
                self.two_finger_started_at = now
                self.two_finger_last_y = two_finger_y
                return None
            if now - min(self.pending_index_at, self.pending_middle_at) > self.right_combo_window:
                if self.pending_index_at < self.pending_middle_at:
                    self.pending_index_at = None
                else:
                    self.pending_middle_at = None

        if self.pending_index_at is not None and now - self.pending_index_at > self.right_combo_window:
            if (
                not self.pending_index_isolated
                or self._single_press_has_competing_motion(
                    0,
                    self.pending_index_strength,
                )
            ):
                self._reset_primary_press_detectors()
                self.logger.debug(
                    "left click suppressed: index movement was not isolated"
                )
                return "multi-finger motion: click suppressed"
            self.mouse.click("left")
            self.last_button_click_at = now
            self.pending_index_at = None
            self.pending_middle_at = None
            self._reset_primary_press_detectors()
            self.logger.debug("strict index left click")
            return "index: left click"

        if self.pending_middle_at is not None and now - self.pending_middle_at > self.right_combo_window:
            if (
                not self.pending_middle_isolated
                or self._single_press_has_competing_motion(
                    1,
                    self.pending_middle_strength,
                )
            ):
                self._reset_primary_press_detectors()
                self.logger.debug(
                    "double click suppressed: middle movement was not isolated"
                )
                return "multi-finger motion: click suppressed"
            self.mouse.double_click("left")
            self.last_button_click_at = now
            self.pending_index_at = None
            self.pending_middle_at = None
            self._reset_primary_press_detectors()
            self.logger.debug("strict middle double click")
            return "middle: double click"

        return None

    def _press_detectors(self) -> tuple[PressPoseDetector, ...]:
        return (
            self.index_press,
            self.middle_press,
            self.ring_press,
            self.pinky_press,
        )

    def _press_motion_strength(self, detector: PressPoseDetector) -> float:
        return max(
            0.0,
            detector.current_diff,
            abs(detector.last_velocity),
        )

    def _other_finger_limit(self, target_strength: float) -> float:
        return max(
            self.index_press.press_delta * self.SINGLE_FINGER_OTHER_FLOOR,
            target_strength * self.SINGLE_FINGER_OTHER_RATIO,
        )

    def _single_press_isolated(self, target_index: int) -> bool:
        detectors = self._press_detectors()
        target_strength = self._press_motion_strength(detectors[target_index])
        if target_strength < detectors[target_index].press_delta:
            return False
        other_strength = max(
            self._press_motion_strength(detector)
            for index, detector in enumerate(detectors)
            if index != target_index
        )
        return other_strength <= self._other_finger_limit(target_strength)

    def _single_press_has_competing_motion(
        self,
        target_index: int,
        target_strength: float,
    ) -> bool:
        detectors = self._press_detectors()
        other_strength = max(
            self._press_motion_strength(detector)
            for index, detector in enumerate(detectors)
            if index != target_index
        )
        return other_strength > self._other_finger_limit(target_strength)

    def _paired_press_has_extra_finger_motion(self) -> bool:
        pair_strength = max(
            self._press_motion_strength(self.index_press),
            self._press_motion_strength(self.middle_press),
            self.index_press.press_delta,
        )
        extra_strength = max(
            self._press_motion_strength(self.ring_press),
            self._press_motion_strength(self.pinky_press),
        )
        return extra_strength > self._other_finger_limit(pair_strength)

    def _reset_two_finger_gesture(self) -> None:
        self.two_finger_started_at = None
        self.two_finger_last_y = None

    def _update_fist(
        self,
        lm: list[Landmark],
        palm: Landmark,
        perspective_gain: float,
    ) -> Optional[str]:
        fist_score, curled_fingers = self._fist_metrics(lm)
        fist_candidate = (
            curled_fingers >= 4 and fist_score <= self.FIST_ENTER_SCORE
        )

        if not self.fist_active:
            if not fist_candidate:
                self.fist_enter_streak = 0
                return None
            self.fist_enter_streak += 1
            if self.fist_enter_streak < self.FIST_ENTER_FRAMES:
                return "fist: preparing scroll"
            self.fist_active = True
            self.fist_exit_streak = 0
            self.fist_last_palm_y = palm[1]
            self.fist_scroll_accum_px = 0.0
            self.logger.debug(
                "fist scroll entered score=%.3f curled=%d",
                fist_score,
                curled_fingers,
            )
            return "fist: scroll ready"

        opening = (
            curled_fingers <= 1 or fist_score >= self.FIST_EXIT_SCORE
        )
        if opening:
            self.fist_exit_streak += 1
            self.fist_last_palm_y = palm[1]
            self.fist_scroll_accum_px = 0.0
            if self.fist_exit_streak >= self.FIST_EXIT_FRAMES:
                self.reset_fist_tracking()
                self.logger.debug("fist scroll ended by open hand")
                return "fist: scroll ended"
            return "fist: scroll ready"

        self.fist_exit_streak = 0
        return self._update_fist_scroll(palm, perspective_gain)

    def _update_fist_scroll(
        self,
        palm: Landmark,
        perspective_gain: float,
    ) -> str:
        if self.fist_last_palm_y is None:
            self.fist_last_palm_y = palm[1]
            return "fist: scroll ready"

        delta_px = (
            (palm[1] - self.fist_last_palm_y)
            * self.mouse.screen_h
            * self.y_gain
            * perspective_gain
        )
        self.fist_last_palm_y = palm[1]
        self.fist_scroll_accum_px += delta_px
        trigger_px = self._fist_scroll_trigger_px()
        if abs(self.fist_scroll_accum_px) < trigger_px:
            return "fist: scroll ready"

        scroll_units = min(
            3,
            int(abs(self.fist_scroll_accum_px) / trigger_px),
        )
        direction = 1 if self.fist_scroll_accum_px < 0 else -1
        consumed_delta = -direction * trigger_px * scroll_units
        self.fist_scroll_accum_px -= consumed_delta
        self.mouse.scroll(self.scroll_steps * direction * scroll_units)
        return "fist: scroll up" if direction > 0 else "fist: scroll down"

    def set_fist_scroll_sensitivity(self, value: float) -> None:
        self.fist_scroll_sensitivity = max(1.0, min(10.0, float(value)))

    def _fist_scroll_trigger_px(self) -> float:
        return max(
            8.0,
            min(
                60.0,
                self.FIST_SCROLL_STEP_PX
                * 5.0
                / self.fist_scroll_sensitivity,
            ),
        )

    def reset_fist_tracking(self) -> None:
        self.fist_active = False
        self.fist_enter_streak = 0
        self.fist_exit_streak = 0
        self.fist_last_palm_y = None
        self.fist_scroll_accum_px = 0.0

    def _fist_metrics(self, lm: list[Landmark]) -> tuple[float, int]:
        ratios = []
        for tip_id, pip_id, mcp_id in (
            (self.INDEX_TIP, self.INDEX_PIP, self.INDEX_MCP),
            (self.MIDDLE_TIP, self.MIDDLE_PIP, self.MIDDLE_MCP),
            (self.RING_TIP, self.RING_PIP, self.RING_MCP),
            (self.PINKY_TIP, self.PINKY_PIP, self.PINKY_MCP),
        ):
            direct = self._distance(lm[tip_id], lm[mcp_id])
            chain = (
                self._distance(lm[pip_id], lm[mcp_id])
                + self._distance(lm[tip_id], lm[pip_id])
            )
            ratios.append(direct / max(chain, 0.001))
        return sum(ratios) / len(ratios), sum(
            ratio <= 0.82 for ratio in ratios
        )

    def _palm_scale(self, lm: list[Landmark]) -> float:
        palm_width = self._distance(lm[self.INDEX_MCP], lm[self.PINKY_MCP])
        palm_length = self._distance(lm[self.WRIST], lm[self.MIDDLE_MCP])
        return (palm_width + palm_length) / 2.0

    def _update_perspective_gain(self, palm_scale: float) -> float:
        if palm_scale <= 0.001 or self.perspective_strength <= 0.0:
            self.last_perspective_gain = 1.0
            return 1.0
        if self.perspective_filtered_scale is None:
            self.perspective_filtered_scale = palm_scale
        else:
            # Finger articulation and single-frame landmark noise can change
            # the measured palm size. Only sustained scale change should alter
            # perspective gain.
            self.perspective_filtered_scale += (
                palm_scale - self.perspective_filtered_scale
            ) * 0.15
        filtered_scale = self.perspective_filtered_scale

        if self.perspective_reference_scale is None:
            self.perspective_reference_scale = filtered_scale
        elif filtered_scale >= self.perspective_reference_scale:
            self.perspective_reference_scale = filtered_scale
        else:
            # Keep the nearest/largest observed palm as the reference while
            # allowing extremely slow adaptation to a changed camera setup.
            self.perspective_reference_scale = max(
                filtered_scale,
                self.perspective_reference_scale * 0.9998,
            )
        scale_ratio = max(
            1.0,
            self.perspective_reference_scale / filtered_scale,
        )
        target_gain = min(
            self.perspective_max_gain,
            scale_ratio ** self.perspective_strength,
        )
        gain_alpha = 0.25 if target_gain > self.last_perspective_gain else 0.40
        self.last_perspective_gain += (
            target_gain - self.last_perspective_gain
        ) * gain_alpha
        return self.last_perspective_gain

    def _gesture_cancel_distance(self, palm: Landmark) -> float:
        if self.gesture_lock_palm is None:
            return 0.0
        dx = (palm[0] - self.gesture_lock_palm[0]) * self.mouse.screen_w
        dy = (
            (palm[1] - self.gesture_lock_palm[1])
            * self.mouse.screen_h
            * math.sqrt(self.y_gain)
        )
        return math.hypot(dx, dy)

    def _reset_press_detectors(self) -> None:
        self.index_press.reset()
        self.middle_press.reset()
        self.ring_press.reset()
        self.pinky_press.reset()
        self.pending_index_at = None
        self.pending_middle_at = None
        self.pending_index_isolated = False
        self.pending_middle_isolated = False
        self.pending_index_strength = 0.0
        self.pending_middle_strength = 0.0
        self._reset_two_finger_gesture()
        self.four_finger_started_at = None
        self.four_finger_event_at = [None, None, None, None]

    def _reset_primary_press_detectors(self) -> None:
        self.index_press.reset()
        self.middle_press.reset()
        self.pending_index_at = None
        self.pending_middle_at = None
        self.pending_index_isolated = False
        self.pending_middle_isolated = False
        self.pending_index_strength = 0.0
        self.pending_middle_strength = 0.0
        self._reset_two_finger_gesture()
        self.four_finger_event_at[0] = None
        self.four_finger_event_at[1] = None

    def _contact_metrics(self, lm: list[Landmark], palm: Landmark) -> ContactMetrics:
        palm_width = self._distance(lm[self.INDEX_MCP], lm[self.PINKY_MCP])
        palm_depth = self._distance(lm[self.WRIST], lm[self.MIDDLE_MCP])
        hand_span = self._distance(lm[self.WRIST], lm[self.MIDDLE_TIP])
        scale = (palm_width + palm_depth + hand_span) / 3.0

        finger_pairs = (
            (self.INDEX_TIP, self.INDEX_MCP),
            (self.MIDDLE_TIP, self.MIDDLE_MCP),
            (self.RING_TIP, self.RING_MCP),
            (self.PINKY_TIP, self.PINKY_MCP),
        )
        finger_y = sum(lm[tip][1] - lm[mcp][1] for tip, mcp in finger_pairs) / len(finger_pairs)
        flat_z = sum(abs(lm[tip][2] - lm[mcp][2]) for tip, mcp in finger_pairs) / max(scale, 0.001)
        return palm[2], scale, finger_y, flat_z

    def _distance(self, a: Landmark, b: Landmark) -> float:
        return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)

    def _distance2d(self, a: Landmark, b: Landmark) -> float:
        return math.hypot(a[0] - b[0], a[1] - b[1])

    def _point_line_distance2d(self, point: Landmark, a: Landmark, b: Landmark) -> float:
        vx = b[0] - a[0]
        vy = b[1] - a[1]
        length = math.hypot(vx, vy)
        if length < 0.001:
            return self._distance2d(point, a)
        return abs(vx * (a[1] - point[1]) - (a[0] - point[0]) * vy) / length

    def _move_from_palm(
        self,
        palm: Landmark,
        perspective_gain: float = 1.0,
    ) -> float:
        if self.last_palm is None:
            self.last_palm = palm
            self.filtered_palm = palm
            return 0.0

        if self.filtered_palm is None:
            self.filtered_palm = palm

        alpha = max(0.05, min(1.0, 1.0 - self.smoothing))
        filtered = (
            self.filtered_palm[0] + (palm[0] - self.filtered_palm[0]) * alpha,
            self.filtered_palm[1] + (palm[1] - self.filtered_palm[1]) * alpha,
            self.filtered_palm[2] + (palm[2] - self.filtered_palm[2]) * alpha,
        )

        raw_dx = (filtered[0] - self.last_palm[0]) * self.mouse.screen_w
        raw_dy = (filtered[1] - self.last_palm[1]) * self.mouse.screen_h
        self.filtered_palm = filtered
        self.last_palm = filtered

        # Use only part of the perspective compensation for intent/dead-zone
        # detection. The remainder is applied after motion is confirmed, so
        # oblique-camera depth motion is restored without amplifying every
        # small vertical landmark wobble.
        gate_y_gain = math.sqrt(self.y_gain)
        gate_perspective_gain = math.sqrt(max(1.0, perspective_gain))
        motion_dx = raw_dx * gate_perspective_gain
        motion_dy = raw_dy * gate_y_gain * gate_perspective_gain
        magnitude = math.hypot(motion_dx, motion_dy)
        acceleration = max(0.0, magnitude - self.last_palm_speed)
        self.last_palm_speed = magnitude
        if magnitude < self.deadzone:
            self.last_motion_direction = None
            self.motion_direction_streak = 0
            return magnitude

        direction = (motion_dx / magnitude, motion_dy / magnitude)
        if self.last_motion_direction is None:
            self.motion_direction_streak = 1
        else:
            agreement = (
                direction[0] * self.last_motion_direction[0]
                + direction[1] * self.last_motion_direction[1]
            )
            self.motion_direction_streak = (
                self.motion_direction_streak + 1 if agreement >= 0.60 else 1
            )
        self.last_motion_direction = direction

        # A single low-speed landmark spike should not move the cursor.
        # Intentional fast movement bypasses the extra confirmation frame.
        if magnitude < self.deadzone * 2.2 and self.motion_direction_streak < 2:
            return magnitude

        effective = magnitude - self.deadzone
        precision_span = max(8.0, self.deadzone * 2.5)
        precision_ratio = min(1.0, effective / precision_span)
        effective *= 0.45 + 0.55 * precision_ratio
        accel_ratio = min(1.0, acceleration / self.accel_at)
        accel_multiplier = min(
            self.accel_max_multiplier,
            1.0 + self.accel_gain * accel_ratio,
        )
        sensitivity = self.sensitivity * accel_multiplier
        output_perspective_gain = (
            max(1.0, perspective_gain) / gate_perspective_gain
        )
        dx = (
            motion_dx
            / magnitude
            * effective
            * sensitivity
            * output_perspective_gain
        )
        dy = (
            motion_dy
            / magnitude
            * effective
            * sensitivity
            * (self.y_gain / gate_y_gain)
            * output_perspective_gain
        )
        if self.invert_y:
            dy = -dy
        step = math.hypot(dx, dy)
        if step > self.max_step:
            scale = self.max_step / step
            dx *= scale
            dy *= scale

        cur_x, cur_y = self.mouse.position()
        self.mouse.move_to(
            max(0, min(self.mouse.screen_w - 1, cur_x + dx)),
            max(0, min(self.mouse.screen_h - 1, cur_y + dy)),
        )
        return magnitude

    def _preview_palm_motion(
        self,
        palm: Landmark,
        perspective_gain: float = 1.0,
    ) -> float:
        if self.last_palm is None:
            return 0.0

        filtered_palm = self.filtered_palm or palm
        alpha = max(0.05, min(1.0, 1.0 - self.smoothing))
        filtered = (
            filtered_palm[0] + (palm[0] - filtered_palm[0]) * alpha,
            filtered_palm[1] + (palm[1] - filtered_palm[1]) * alpha,
            filtered_palm[2] + (palm[2] - filtered_palm[2]) * alpha,
        )
        raw_dx = (filtered[0] - self.last_palm[0]) * self.mouse.screen_w
        raw_dy = (filtered[1] - self.last_palm[1]) * self.mouse.screen_h
        return (
            math.hypot(raw_dx, raw_dy)
            * math.sqrt(max(1.0, perspective_gain))
        )

    def _click_hand_motion(
        self,
        palm: Landmark,
        perspective_gain: float = 1.0,
    ) -> float:
        """Return deliberate recent whole-hand travel used to suppress clicks."""
        self.click_palm_history.append(palm)
        if len(self.click_palm_history) < 2:
            return 0.0

        perspective = math.sqrt(max(1.0, perspective_gain))
        points = [
            (
                point[0] * self.mouse.screen_w * perspective,
                point[1] * self.mouse.screen_h * perspective,
            )
            for point in self.click_palm_history
        ]
        net_motion = math.hypot(
            points[-1][0] - points[0][0],
            points[-1][1] - points[0][1],
        )
        path_motion = sum(
            math.hypot(current[0] - previous[0], current[1] - previous[1])
            for previous, current in zip(points, points[1:])
        )
        direction_consistency = net_motion / max(path_motion, 0.001)

        # Landmark jitter can produce a sizeable zig-zag path even while the
        # hand is stationary. Suppress clicks only when the recent motion has
        # a clear direction, which is characteristic of moving the whole hand.
        minimum_motion = max(7.0, self.tap_motion_gate * 1.35)
        if net_motion >= minimum_motion and direction_consistency >= 0.65:
            return net_motion
        return 0.0

    def _palm_anchor(self, lm: list[Landmark]) -> Landmark:
        ids = (self.WRIST, self.INDEX_MCP, self.MIDDLE_MCP, self.RING_MCP, self.PINKY_MCP)
        return (
            sum(lm[i][0] for i in ids) / len(ids),
            sum(lm[i][1] for i in ids) / len(ids),
            sum(lm[i][2] for i in ids) / len(ids),
        )

    def _cursor_palm_anchor(self, lm: list[Landmark]) -> Landmark:
        """Track palm translation while rejecting finger-driven MCP shifts."""
        ids = (
            self.WRIST,
            self.INDEX_MCP,
            self.MIDDLE_MCP,
            self.RING_MCP,
            self.PINKY_MCP,
        )
        points = tuple(lm[index] for index in ids)
        raw_anchor = self._palm_anchor(lm)
        if self.last_palm_core_points is None or self.cursor_palm_core is None:
            self.last_palm_core_points = points
            self.cursor_palm_core = raw_anchor
            return raw_anchor

        previous = self.last_palm_core_points
        wrist_delta = tuple(
            points[0][axis] - previous[0][axis]
            for axis in range(3)
        )
        mcp_deltas = [
            tuple(
                points[index][axis] - previous[index][axis]
                for axis in range(3)
            )
            for index in range(1, len(points))
        ]

        def median(values: list[float]) -> float:
            ordered = sorted(values)
            middle = len(ordered) // 2
            return (ordered[middle - 1] + ordered[middle]) / 2.0

        mcp_delta = tuple(
            median([delta[axis] for delta in mcp_deltas])
            for axis in range(3)
        )
        disagreement_px = math.hypot(
            (wrist_delta[0] - mcp_delta[0]) * self.mouse.screen_w,
            (wrist_delta[1] - mcp_delta[1]) * self.mouse.screen_h,
        )
        wrist_vector = (
            wrist_delta[0] * self.mouse.screen_w,
            wrist_delta[1] * self.mouse.screen_h,
        )
        mcp_vector = (
            mcp_delta[0] * self.mouse.screen_w,
            mcp_delta[1] * self.mouse.screen_h,
        )
        wrist_motion = math.hypot(*wrist_vector)
        mcp_motion = math.hypot(*mcp_vector)
        direction_agreement = (
            (
                wrist_vector[0] * mcp_vector[0]
                + wrist_vector[1] * mcp_vector[1]
            )
            / max(wrist_motion * mcp_motion, 0.001)
        )

        same_translation = (
            min(wrist_motion, mcp_motion) >= 2.0
            and direction_agreement >= 0.55
        )
        if (
            disagreement_px <= self.PALM_CORE_AGREEMENT_PX
            or same_translation
        ):
            consensus = tuple(
                wrist_delta[axis] * 0.40 + mcp_delta[axis] * 0.60
                for axis in range(3)
            )
        else:
            # Real palm translation moves the wrist and MCP row together.
            # When they disagree, use the quieter side: this rejects both an
            # MCP row pulled by finger articulation and an isolated wrist jump.
            consensus = wrist_delta if wrist_motion <= mcp_motion else mcp_delta

        self.last_palm_core_points = points
        self.cursor_palm_core = tuple(
            self.cursor_palm_core[axis] + consensus[axis]
            for axis in range(3)
        )
        return self.cursor_palm_core

    def _finger_tap_signal(self, lm: list[Landmark], tip_id: int, pip_id: int, mcp_id: int) -> float:
        tip = lm[tip_id]
        pip = lm[pip_id]
        mcp = lm[mcp_id]
        # Local finger motion only: compare fingertip to its own lower joints,
        # so whole-hand vertical motion is much less likely to become a click.
        local_y = tip[1] - (pip[1] * 0.55 + mcp[1] * 0.45)
        local_z = tip[2] - (pip[2] * 0.55 + mcp[2] * 0.45)
        return local_y + 0.65 * local_z


def build_logger(log_file: Optional[str], verbose: bool) -> logging.Logger:
    logger = logging.getLogger("desk_hand_mouse")
    logger.handlers.clear()
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    handler: logging.Handler
    if log_file:
        handler = RotatingFileHandler(log_file, maxBytes=128 * 1024, backupCount=1, encoding="utf-8")
    else:
        handler = logging.NullHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Desk-angle palm mouse with finger taps.")
    parser.add_argument("--camera", type=int, default=1)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--sensitivity", type=float, default=3.0)
    parser.add_argument("--y-gain", type=float, default=2.20)
    parser.add_argument("--perspective-strength", type=float, default=2.40)
    parser.add_argument("--perspective-max-gain", type=float, default=3.00)
    parser.add_argument("--smoothing", type=float, default=0.78)
    parser.add_argument("--deadzone", type=float, default=4.2)
    parser.add_argument("--max-step", type=float, default=145.0)
    parser.add_argument("--accel-gain", type=float, default=0.25)
    parser.add_argument("--accel-at", type=float, default=22.0)
    parser.add_argument("--accel-max-multiplier", type=float, default=1.30)
    parser.add_argument("--tap-delta", type=float, default=0.012)
    parser.add_argument("--tap-motion-gate", type=float, default=5.5)
    parser.add_argument("--tap-time", type=float, default=0.32)
    parser.add_argument("--tap-cooldown", type=float, default=0.38)
    parser.add_argument("--press-click-delta", type=float, default=0.018)
    parser.add_argument("--press-release-delta", type=float, default=0.004)
    parser.add_argument("--press-velocity-delta", type=float, default=0.008)
    parser.add_argument("--press-click-cooldown", type=float, default=0.42)
    parser.add_argument("--right-combo-window", type=float, default=0.12)
    parser.add_argument("--scroll-steps", type=int, default=3)
    parser.add_argument("--fist-scroll-sensitivity", type=float, default=5.0)
    parser.add_argument("--move-spread-open", type=float, default=0.72)
    parser.add_argument("--move-spread-close", type=float, default=0.52)
    parser.add_argument("--disable-contact-gate", action="store_true")
    parser.add_argument("--contact-calibration-frames", type=int, default=24)
    parser.add_argument("--contact-threshold", type=float, default=0.032)
    parser.add_argument("--contact-scale-threshold", type=float, default=0.16)
    parser.add_argument("--contact-finger-threshold", type=float, default=0.055)
    parser.add_argument("--contact-flat-z-threshold", type=float, default=0.28)
    parser.add_argument("--no-invert-y", action="store_true")
    parser.add_argument("--model", default=LOCAL_MODEL_PATH)
    parser.add_argument("--no-preview", action="store_true")
    parser.add_argument("--log-file", default=None)
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args()


def normalized_landmarks(hand_landmarks) -> list[Landmark]:
    return [(point.x, point.y, point.z) for point in hand_landmarks]


def draw_landmarks(frame, landmarks) -> None:
    height, width = frame.shape[:2]
    points = [(int(lm.x * width), int(lm.y * height)) for lm in landmarks]
    for a, b in HAND_CONNECTIONS:
        cv2.line(frame, points[a], points[b], (80, 210, 255), 2)
    for point in points:
        cv2.circle(frame, point, 4, (45, 126, 245), -1)


def draw_overlay(frame, landmarks, status: str, fps: str) -> None:
    draw_landmarks(frame, landmarks)
    cv2.rectangle(frame, (8, 8), (620, 124), (0, 0, 0), -1)
    cv2.putText(frame, status, (18, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 255, 180), 2)
    cv2.putText(frame, fps, (18, 64), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (230, 230, 230), 1)
    cv2.putText(frame, "palm move | index left | middle double | two-finger tap right", (18, 90), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 180), 2)
    cv2.putText(frame, "fist move up/down scroll | four-finger hold desktop", (18, 114), cv2.FONT_HERSHEY_SIMPLEX, 0.43, (0, 220, 255), 1)


def main() -> int:
    args = parse_args()
    if not os.path.exists(args.model):
        print(f"Model missing: {args.model}", file=sys.stderr)
        return 3

    logger = build_logger(args.log_file, args.verbose)
    controller = DeskHandMouse(
        sensitivity=args.sensitivity,
        y_gain=args.y_gain,
        perspective_strength=args.perspective_strength,
        perspective_max_gain=args.perspective_max_gain,
        smoothing=args.smoothing,
        deadzone=args.deadzone,
        max_step=args.max_step,
        accel_gain=args.accel_gain,
        accel_at=args.accel_at,
        accel_max_multiplier=args.accel_max_multiplier,
        tap_delta=args.tap_delta,
        tap_motion_gate=args.tap_motion_gate,
        tap_time=args.tap_time,
        tap_cooldown=args.tap_cooldown,
        press_click_delta=args.press_click_delta,
        press_release_delta=args.press_release_delta,
        press_velocity_delta=args.press_velocity_delta,
        press_click_cooldown=args.press_click_cooldown,
        right_combo_window=args.right_combo_window,
        scroll_steps=args.scroll_steps,
        fist_scroll_sensitivity=args.fist_scroll_sensitivity,
        move_spread_open=args.move_spread_open,
        move_spread_close=args.move_spread_close,
        contact_gate=not args.disable_contact_gate,
        contact_calibration_frames=args.contact_calibration_frames,
        contact_threshold=args.contact_threshold,
        contact_scale_threshold=args.contact_scale_threshold,
        contact_finger_threshold=args.contact_finger_threshold,
        contact_flat_z_threshold=args.contact_flat_z_threshold,
        invert_y=not args.no_invert_y,
        logger=logger,
    )

    cap = cv2.VideoCapture(args.camera, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap = cv2.VideoCapture(args.camera)
    if not cap.isOpened():
        print(f"Could not open camera index {args.camera}", file=sys.stderr)
        return 1

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    cap.set(cv2.CAP_PROP_FPS, 30)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    options = vision.HandLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=args.model),
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.68,
        min_hand_presence_confidence=0.68,
        min_tracking_confidence=0.68,
    )

    status = "show desk hand"
    frame_id = 0
    last_frame_at = time.monotonic()

    try:
        with vision.HandLandmarker.create_from_options(options) as landmarker:
            while True:
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.03)
                    continue

                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                frame_id += 1
                result = landmarker.detect_for_video(mp_image, frame_id * 33)

                now = time.monotonic()
                controller.add_frame_time(now - last_frame_at)
                last_frame_at = now

                if result.hand_landmarks:
                    hand = result.hand_landmarks[0]
                    status = controller.update(normalized_landmarks(hand))
                    if not args.no_preview:
                        draw_overlay(frame, hand, status, controller.fps_label())
                else:
                    controller.reset()
                    status = "show desk hand"
                    if not args.no_preview:
                        cv2.rectangle(frame, (8, 8), (320, 48), (0, 0, 0), -1)
                        cv2.putText(frame, status, (18, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 255, 180), 2)

                if not args.no_preview:
                    cv2.imshow(WINDOW_NAME, frame)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (ord("q"), 27):
                        break
                    if key == ord("r"):
                        controller.start_contact_calibration()
                        status = "recalibrating desk"
                    if cv2.getWindowProperty(WINDOW_NAME, cv2.WND_PROP_VISIBLE) < 1:
                        break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        if not args.no_preview:
            cv2.destroyAllWindows()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
