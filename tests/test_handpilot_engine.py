from __future__ import annotations

import logging
import math
import time
import unittest
from unittest.mock import Mock, patch

from handpilot_engine import DeskHandMouse


def hand_pose(*, fist: bool = False, dy: float = 0.0) -> list[tuple[float, float, float]]:
    hand = [(0.50, 0.55, 0.0) for _ in range(21)]
    hand[0] = (0.50, 0.78, 0.0)
    for mcp, pip, tip, x in (
        (5, 6, 8, 0.42),
        (9, 10, 12, 0.48),
        (13, 14, 16, 0.55),
        (17, 18, 20, 0.62),
    ):
        hand[mcp] = (x, 0.58, 0.0)
        hand[pip] = (x, 0.51 if fist else 0.44, -0.01)
        hand[tip] = (x + 0.01, 0.59 if fist else 0.27, -0.02)
    return [(x, y + dy, z) for x, y, z in hand]


def four_finger_swipe(dy: float) -> list[tuple[float, float, float]]:
    hand = hand_pose(fist=False)
    for tip in (8, 12, 16, 20):
        x, y, z = hand[tip]
        hand[tip] = (x, y + dy, z)
    return hand


class FakeMouse:
    def __init__(self) -> None:
        self.screen_w = 1920
        self.screen_h = 1080
        self.actions: list[tuple[str, str]] = []

    def position(self) -> tuple[int, int]:
        return 960, 540

    def move_to(self, _x: float, _y: float) -> None:
        self.actions.append(("move", "cursor"))

    def click(self, button: str) -> None:
        self.actions.append(("click", button))

    def double_click(self, button: str = "left") -> None:
        self.actions.append(("double", button))

    def scroll(self, steps: int) -> None:
        self.actions.append(("scroll", str(steps)))

    def show_desktop(self) -> None:
        self.actions.append(("show_desktop", "desktop"))

    def minimize_all(self) -> None:
        self.actions.append(("minimize_all", "desktop"))

    def restore_all(self) -> None:
        self.actions.append(("restore_all", "windows"))


def make_controller() -> tuple[DeskHandMouse, FakeMouse]:
    mouse = FakeMouse()
    logger = logging.getLogger("handpilot-tests")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    with patch("handpilot_engine.WinMouse", return_value=mouse):
        controller = DeskHandMouse(
            sensitivity=5.0,
            y_gain=1.0,
            perspective_strength=2.40,
            perspective_max_gain=3.00,
            smoothing=0.66,
            deadzone=2.0,
            max_step=145.0,
            accel_gain=0.85,
            accel_at=18.0,
            accel_max_multiplier=1.85,
            tap_delta=0.012,
            tap_motion_gate=5.5,
            tap_time=0.32,
            tap_cooldown=0.38,
            press_click_delta=0.018,
            press_release_delta=0.004,
            press_velocity_delta=0.008,
            press_click_cooldown=0.42,
            right_combo_window=0.12,
            index_retrigger_cooldown=0.16,
            index_double_click_window=0.46,
            scroll_steps=3,
            fist_scroll_sensitivity=5.0,
            desktop_swipe_distance_px=78.0,
            move_spread_open=0.72,
            move_spread_close=0.52,
            contact_gate=False,
            contact_calibration_frames=24,
            contact_threshold=0.032,
            contact_scale_threshold=0.16,
            contact_finger_threshold=0.055,
            contact_flat_z_threshold=0.28,
            invert_y=True,
            logger=logger,
        )
    return controller, mouse


class ClickGestureTests(unittest.TestCase):
    def test_runtime_settings_are_clamped_and_gestures_can_be_disabled(self) -> None:
        controller, _mouse = make_controller()

        controller.update_runtime_settings(
            {
                "sensitivity": 99.0,
                "y_gain": 0.0,
                "scroll_steps": 99,
                "fist_scroll_sensitivity": -1.0,
                "desktop_swipe_distance_px": 999.0,
                "enable_left_click": False,
                "enable_double_click": False,
                "enable_right_click": False,
                "enable_fist_scroll": False,
                "enable_show_desktop": False,
            }
        )

        self.assertEqual(controller.sensitivity, 20.0)
        self.assertEqual(controller.y_gain, 0.1)
        self.assertEqual(controller.scroll_steps, 20)
        self.assertEqual(controller.fist_scroll_sensitivity, 1.0)
        self.assertEqual(controller.desktop_swipe_distance_px, 160.0)
        self.assertFalse(controller.enable_left_click)
        self.assertFalse(controller.enable_double_click)
        self.assertFalse(controller.enable_right_click)
        self.assertFalse(controller.enable_fist_scroll)
        self.assertFalse(controller.enable_show_desktop)

    def test_index_press_sends_single_left_click(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        self.assertIsNone(controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.10))
        status = controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.23)
        self.assertEqual(status, "index: left click")
        self.assertEqual(mouse.actions, [("click", "left")])

    def test_middle_press_alone_is_ignored(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        self.assertIsNone(controller._update_clicks(0.0, 0.03, 0.0, 0.0, start + 0.10))
        status = controller._update_clicks(0.0, 0.03, 0.0, 0.0, start + 0.23)
        self.assertEqual(status, "middle: no action")
        self.assertEqual(mouse.actions, [])

    def test_two_quick_index_presses_form_double_click(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        self.assertIsNone(controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.10))
        self.assertEqual(
            controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.23),
            "index: left click",
        )
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start + 0.30))
        self.assertIsNone(controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.50))
        status = controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.63)
        self.assertEqual(status, "index: double click")
        self.assertEqual(mouse.actions, [("click", "left"), ("click", "left")])

    def test_slow_index_presses_remain_two_single_clicks(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        controller._update_clicks(0.0, 0.0, 0.0, 0.0, start)
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.10)
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.23)
        controller._update_clicks(0.0, 0.0, 0.0, 0.0, start + 0.50)
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.80)
        status = controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.93)
        self.assertEqual(status, "index: left click")
        self.assertEqual(mouse.actions, [("click", "left"), ("click", "left")])

    def test_disabled_double_click_suppresses_second_rapid_index_press(self) -> None:
        controller, mouse = make_controller()
        controller.enable_double_click = False
        start = 100.0
        controller._update_clicks(0.0, 0.0, 0.0, 0.0, start)
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.10)
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.23)
        controller._update_clicks(0.0, 0.0, 0.0, 0.0, start + 0.30)
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.50)
        status = controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.63)
        self.assertEqual(status, "index: double click disabled")
        self.assertEqual(mouse.actions, [("click", "left")])

    def test_index_press_allows_small_natural_middle_finger_coupling(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        self.assertIsNone(
            controller._update_clicks(
                0.03,
                0.009,
                0.0,
                0.0,
                start + 0.10,
            )
        )
        status = controller._update_clicks(
            0.03,
            0.009,
            0.0,
            0.0,
            start + 0.23,
        )
        self.assertEqual(status, "index: left click")
        self.assertEqual(mouse.actions, [("click", "left")])

    def test_three_finger_common_motion_suppresses_clicks(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        status = controller._update_clicks(
            0.03,
            0.03,
            0.03,
            0.0,
            start + 0.10,
        )
        self.assertEqual(status, "multi-finger motion: click suppressed")
        self.assertEqual(mouse.actions, [])

    def test_two_finger_quick_tap_sends_right_click_on_release(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        self.assertIsNone(
            controller._update_clicks(
                0.03, 0.03, 0.0, 0.0, start + 0.10, two_finger_y=0.50
            )
        )
        self.assertEqual(mouse.actions, [])
        status = controller._update_clicks(
            0.0, 0.0, 0.0, 0.0, start + 0.22, two_finger_y=0.50
        )
        self.assertEqual(status, "two fingers: right click")
        self.assertEqual(mouse.actions, [("click", "right")])

    def test_two_finger_slide_cancels_without_scrolling(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(
            controller._update_clicks(
                0.0, 0.0, 0.0, 0.0, start, two_finger_y=0.50
            )
        )
        self.assertIsNone(
            controller._update_clicks(
                0.03, 0.03, 0.0, 0.0, start + 0.10, two_finger_y=0.50
            )
        )
        self.assertIsNone(
            controller._update_clicks(
                0.03, 0.03, 0.0, 0.0, start + 0.18, two_finger_y=0.493
            )
        )
        status = controller._update_clicks(
            0.03, 0.03, 0.0, 0.0, start + 0.26, two_finger_y=0.478
        )
        self.assertEqual(status, "two fingers: gesture cancelled")
        self.assertEqual(mouse.actions, [])

    def test_fist_moves_up_and_down_to_scroll_then_open_hand_exits(self) -> None:
        controller, mouse = make_controller()
        closed = hand_pose(fist=True)
        palm = controller._palm_anchor(closed)
        self.assertEqual(controller._update_fist(closed, palm, 1.0, now=1.00), "fist: preparing scroll")
        self.assertEqual(controller._update_fist(closed, palm, 1.0, now=1.03), "fist: preparing scroll")
        self.assertEqual(controller._update_fist(closed, palm, 1.0, now=1.06), "fist: action ready")

        raised = hand_pose(fist=True, dy=-0.03)
        status = controller._update_fist(
            raised,
            controller._palm_anchor(raised),
            1.0,
            now=1.10,
        )
        self.assertEqual(status, "fist: scroll up")

        lowered = hand_pose(fist=True, dy=0.03)
        status = controller._update_fist(
            lowered,
            controller._palm_anchor(lowered),
            1.0,
            now=1.14,
        )
        self.assertEqual(status, "fist: scroll down")

        opened = hand_pose(fist=False, dy=0.03)
        self.assertEqual(
            controller._update_fist(opened, controller._palm_anchor(opened), 1.0),
            "fist: action ready",
        )
        self.assertEqual(
            controller._update_fist(opened, controller._palm_anchor(opened), 1.0),
            "fist: action ended",
        )
        self.assertFalse(controller.fist_active)
        self.assertEqual(
            mouse.actions,
            [("scroll", "3"), ("scroll", "-6")],
        )

    def test_stationary_fist_only_scrolls_and_never_toggles_desktop(self) -> None:
        controller, mouse = make_controller()
        closed = hand_pose(fist=True)
        palm = controller._palm_anchor(closed)

        statuses = [
            controller._update_fist(closed, palm, 1.0, now=now)
            for now in (10.00, 10.03, 10.06, 11.10)
        ]
        self.assertEqual(statuses[-1], "fist: action ready")
        self.assertFalse(any(action[0] in {"minimize_all", "restore_all"} for action in mouse.actions))

    def test_fist_horizontal_left_shows_desktop_and_right_restores(self) -> None:
        controller, mouse = make_controller()
        closed = hand_pose(fist=True)
        palm = controller._palm_anchor(closed)
        for now in (1.00, 1.03, 1.06):
            controller._update_fist(closed, palm, 1.0, now=now)
        left = [(x - 0.05, y, z) for x, y, z in closed]
        self.assertEqual(
            controller._update_fist(left, controller._palm_anchor(left), 1.0),
            "fist: show desktop",
        )
        self.assertEqual(
            controller._update_fist(left, controller._palm_anchor(left), 1.0),
            "fist: desktop latched",
        )

        controller.reset_fist_tracking()
        for now in (2.00, 2.03, 2.06):
            controller._update_fist(closed, palm, 1.0, now=now)
        right = [(x + 0.05, y, z) for x, y, z in closed]
        self.assertEqual(
            controller._update_fist(right, controller._palm_anchor(right), 1.0),
            "fist: restore windows",
        )
        self.assertEqual(
            mouse.actions,
            [("minimize_all", "desktop"), ("restore_all", "windows")],
        )

    def test_vertical_fist_axis_lock_never_switches_to_desktop(self) -> None:
        controller, mouse = make_controller()
        closed = hand_pose(fist=True)
        palm = controller._palm_anchor(closed)
        for now in (1.00, 1.03, 1.06):
            controller._update_fist(closed, palm, 1.0, now=now)
        raised = [(x, y - 0.03, z) for x, y, z in closed]
        controller._update_fist(raised, controller._palm_anchor(raised), 1.0)
        diagonal = [(x - 0.10, y - 0.03, z) for x, y, z in closed]
        controller._update_fist(diagonal, controller._palm_anchor(diagonal), 1.0)
        self.assertEqual(controller.fist_axis_mode, "vertical")
        self.assertFalse(any(action[0] in {"minimize_all", "restore_all"} for action in mouse.actions))

    def test_horizontal_fist_axis_lock_never_switches_to_scroll(self) -> None:
        controller, mouse = make_controller()
        closed = hand_pose(fist=True)
        palm = controller._palm_anchor(closed)
        for now in (1.00, 1.03, 1.06):
            controller._update_fist(closed, palm, 1.0, now=now)
        left = [(x - 0.02, y, z) for x, y, z in closed]
        controller._update_fist(left, controller._palm_anchor(left), 1.0)
        diagonal = [(x - 0.02, y - 0.10, z) for x, y, z in closed]
        controller._update_fist(diagonal, controller._palm_anchor(diagonal), 1.0)
        self.assertEqual(controller.fist_axis_mode, "horizontal")
        self.assertFalse(any(action[0] == "scroll" for action in mouse.actions))

    def test_full_update_no_longer_routes_four_finger_swipe_to_desktop(self) -> None:
        controller, mouse = make_controller()
        open_hand = hand_pose(fist=False)
        controller.update(open_hand)
        controller.update(four_finger_swipe(0.025))
        controller.update(four_finger_swipe(0.050))
        controller.update(four_finger_swipe(0.075))
        self.assertFalse(any(action[0] in {"minimize_all", "restore_all"} for action in mouse.actions))

    def test_farther_smaller_palm_receives_perspective_gain(self) -> None:
        controller, _mouse = make_controller()
        self.assertEqual(controller._update_perspective_gain(0.20), 1.0)
        far_gain = 1.0
        for _ in range(60):
            far_gain = controller._update_perspective_gain(0.10)
        self.assertGreater(far_gain, 1.8)
        self.assertLessEqual(far_gain, controller.perspective_max_gain)

    def test_fist_scroll_sensitivity_changes_trigger_distance(self) -> None:
        low, low_mouse = make_controller()
        low.set_fist_scroll_sensitivity(2.0)
        high, high_mouse = make_controller()
        high.set_fist_scroll_sensitivity(10.0)
        self.assertGreater(
            low._fist_scroll_trigger_px(),
            high._fist_scroll_trigger_px(),
        )

        start_palm = (0.5, 0.5, 0.0)
        moved_palm = (0.5, 0.5 - 20.0 / low.mouse.screen_h, 0.0)
        low._update_fist_scroll(start_palm, 1.0)
        high._update_fist_scroll(start_palm, 1.0)
        self.assertEqual(
            low._update_fist_scroll(moved_palm, 1.0),
            "fist: scroll ready",
        )
        self.assertEqual(
            high._update_fist_scroll(moved_palm, 1.0),
            "fist: scroll up",
        )
        self.assertEqual(low_mouse.actions, [])
        self.assertEqual(high_mouse.actions, [("scroll", "3")])

    def test_finger_driven_mcp_shift_does_not_move_cursor_palm_core(self) -> None:
        controller, _mouse = make_controller()
        base = hand_pose()
        initial = controller._cursor_palm_anchor(base)
        articulated = list(base)
        for point_id in (
            controller.INDEX_MCP,
            controller.MIDDLE_MCP,
            controller.RING_MCP,
            controller.PINKY_MCP,
        ):
            x, y, z = articulated[point_id]
            articulated[point_id] = (x, y + 0.015, z - 0.004)
        stabilized = controller._cursor_palm_anchor(articulated)
        self.assertLess(
            abs(stabilized[0] - initial[0]) * controller.mouse.screen_w,
            0.1,
        )
        self.assertLess(
            abs(stabilized[1] - initial[1]) * controller.mouse.screen_h,
            0.1,
        )

    def test_true_whole_hand_translation_moves_cursor_palm_core(self) -> None:
        controller, _mouse = make_controller()
        base = hand_pose()
        initial = controller._cursor_palm_anchor(base)
        shifted = [(x + 0.02, y - 0.01, z) for x, y, z in base]
        translated = controller._cursor_palm_anchor(shifted)
        self.assertAlmostEqual(translated[0] - initial[0], 0.02, places=6)
        self.assertAlmostEqual(translated[1] - initial[1], -0.01, places=6)

    def test_in_place_wrist_rotation_keeps_cursor_palm_core_fixed(self) -> None:
        controller, _mouse = make_controller()
        base = hand_pose()
        initial = controller._cursor_palm_anchor(base)
        center_x, center_y, _center_z = controller._palm_anchor(base)
        angle = math.radians(8.0)
        cosine = math.cos(angle)
        sine = math.sin(angle)
        aspect = controller.WRIST_ROTATION_ASPECT
        rotated = []
        for x, y, z in base:
            local_x = (x - center_x) * aspect
            local_y = y - center_y
            rotated.append(
                (
                    center_x + (local_x * cosine - local_y * sine) / aspect,
                    center_y + local_x * sine + local_y * cosine,
                    z,
                )
            )
        stabilized = controller._cursor_palm_anchor(rotated)
        self.assertLess(
            abs(stabilized[0] - initial[0]) * controller.mouse.screen_w,
            0.1,
        )
        self.assertLess(
            abs(stabilized[1] - initial[1]) * controller.mouse.screen_h,
            0.1,
        )

    def test_two_finger_hold_without_tap_or_slide_cancels(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        controller._update_clicks(
            0.0, 0.0, 0.0, 0.0, start, two_finger_y=0.50
        )
        controller._update_clicks(
            0.03, 0.03, 0.0, 0.0, start + 0.10, two_finger_y=0.50
        )
        status = controller._update_clicks(
            0.03, 0.03, 0.0, 0.0, start + 0.76, two_finger_y=0.50
        )
        self.assertEqual(status, "two fingers: gesture cancelled")
        self.assertFalse(controller._click_in_progress())
        self.assertEqual(mouse.actions, [])

    def test_ring_and_pinky_individual_press_are_ignored(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.03, 0.0, start + 0.10))
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.03, 0.0, start + 0.30))
        controller.reset_click_tracking()
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start + 1.00))
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.03, start + 1.10))
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.03, start + 1.30))
        self.assertEqual(mouse.actions, [])

    def test_four_finger_click_path_no_longer_owns_desktop(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        controller._update_clicks(0.0, 0.0, 0.0, 0.0, start)
        controller._update_clicks(0.03, 0.03, 0.03, 0.03, start + 0.10)
        controller._update_clicks(0.03, 0.03, 0.03, 0.03, start + 1.15)
        self.assertFalse(any(action[0] == "show_desktop" for action in mouse.actions))

    def test_brief_four_finger_press_does_not_show_desktop_or_click(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        controller._update_clicks(0.03, 0.03, 0.03, 0.03, start + 0.10)
        self.assertIsNone(
            controller._update_clicks(0.0, 0.0, 0.0, 0.0, start + 0.20)
        )
        self.assertEqual(mouse.actions, [])

    def test_sequential_four_finger_drumming_does_not_show_desktop(self) -> None:
        controller, mouse = make_controller()
        start = 100.0
        self.assertIsNone(controller._update_clicks(0.0, 0.0, 0.0, 0.0, start))
        controller._update_clicks(0.03, 0.0, 0.0, 0.0, start + 0.10)
        controller._update_clicks(0.03, 0.03, 0.0, 0.0, start + 0.32)
        controller._update_clicks(0.03, 0.03, 0.03, 0.0, start + 0.54)
        controller._update_clicks(0.03, 0.03, 0.03, 0.03, start + 0.76)
        controller._update_clicks(0.03, 0.03, 0.03, 0.03, start + 1.90)
        self.assertFalse(any(action[0] == "show_desktop" for action in mouse.actions))


class CursorFreezeTests(unittest.TestCase):
    def _prepare_update_harness(self, controller: DeskHandMouse) -> Mock:
        controller._palm_anchor = Mock(return_value=(0.5, 0.5, 0.0))
        controller._cursor_palm_anchor = Mock(return_value=(0.5, 0.5, 0.0))
        controller._update_contact = Mock(return_value=(True, "desk contact"))
        controller._preview_palm_motion = Mock(return_value=1.0)
        controller._update_fist = Mock(return_value=None)
        controller._finger_tap_signal = Mock(return_value=0.0)
        controller._update_clicks = Mock(return_value=None)
        controller._move_from_palm = Mock(return_value=1.0)
        return controller._move_from_palm

    def test_pending_click_prevents_cursor_movement(self) -> None:
        controller, _mouse = make_controller()
        move = self._prepare_update_harness(controller)
        controller.pending_index_at = time.monotonic()
        status = controller.update([(0.0, 0.0, 0.0)] * 21)
        self.assertEqual(status, "finger press: cursor locked")
        move.assert_not_called()

    def test_click_frame_prevents_cursor_movement(self) -> None:
        controller, _mouse = make_controller()
        move = self._prepare_update_harness(controller)
        controller._update_clicks.return_value = "index: left click"
        controller.last_palm = (0.4, 0.4, 0.0)
        controller.filtered_palm = (0.4, 0.4, 0.0)
        status = controller.update([(0.0, 0.0, 0.0)] * 21)
        self.assertEqual(status, "index: left click")
        self.assertIsNone(controller.last_palm)
        move.assert_not_called()

    def test_normal_frame_still_moves_cursor(self) -> None:
        controller, _mouse = make_controller()
        move = self._prepare_update_harness(controller)
        status = controller.update([(0.0, 0.0, 0.0)] * 21)
        self.assertEqual(status, "palm move")
        move.assert_called_once()

    def test_deliberate_palm_move_cancels_stuck_scroll_lock(self) -> None:
        controller, _mouse = make_controller()
        move = self._prepare_update_harness(controller)
        controller._cursor_palm_anchor.side_effect = [
            (0.50, 0.50, 0.0),
            (0.54, 0.50, 0.0),
        ]
        controller.two_finger_started_at = time.monotonic()
        first_status = controller.update([(0.0, 0.0, 0.0)] * 21)
        self.assertEqual(first_status, "finger press: cursor locked")
        second_status = controller.update([(0.0, 0.0, 0.0)] * 21)
        self.assertEqual(second_status, "gesture cancelled: palm move")
        self.assertIsNone(controller.two_finger_started_at)
        move.assert_called_once()

    def test_whole_hand_vertical_motion_suppresses_false_index_press(self) -> None:
        controller, mouse = make_controller()
        base = hand_pose()

        with patch("handpilot_engine.time.monotonic") as clock:
            clock.return_value = 100.0
            controller.update(base)

            statuses = []
            moving = base
            for frame_index in range(1, 11):
                clock.return_value = 100.0 + frame_index / 30.0
                dy = frame_index * 0.002
                false_press = min(0.03, frame_index * 0.009)
                moving = [(x, y + dy, z) for x, y, z in base]
                tip_x, tip_y, tip_z = moving[controller.INDEX_TIP]
                moving[controller.INDEX_TIP] = (
                    tip_x,
                    tip_y + false_press,
                    tip_z,
                )
                statuses.append(controller.update(moving))

            for frame_index in range(11, 18):
                clock.return_value = 100.0 + frame_index / 30.0
                statuses.append(controller.update(moving))

        self.assertIn("hand move: clicks suppressed", statuses)
        self.assertFalse(
            any(
                action[0] in {"click", "double", "show_desktop", "scroll"}
                for action in mouse.actions
            )
        )

    def test_lift_and_replace_resets_cursor_baseline_without_jump(self) -> None:
        controller, mouse = make_controller()
        controller.lift_gate.update = Mock(
            side_effect=(
                (False, "hand lifted: reposition", 6.0),
                (False, "hand replaced: cursor reset", 0.4),
                (True, "desk contact", 0.2),
                (True, "desk contact", 0.2),
            )
        )

        self.assertEqual(controller.update(hand_pose()), "hand lifted: reposition")
        self.assertEqual(controller.update(hand_pose(dy=0.08)), "hand replaced: cursor reset")
        self.assertEqual(controller.update(hand_pose(dy=0.08)), "palm move")
        self.assertEqual(mouse.actions, [])

        controller.update(hand_pose(dy=0.10))
        self.assertEqual(mouse.actions, [("move", "cursor")])


if __name__ == "__main__":
    unittest.main()
