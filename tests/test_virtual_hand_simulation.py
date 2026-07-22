from __future__ import annotations

import unittest

from simulate_virtual_hand import (
    click_scenario,
    ergonomic_gesture_scenario,
    far_stationary_scenario,
    move_scenario,
    oblique_axis_scenario,
    perspective_depth_scenario,
    stationary_scenario,
    whole_hand_click_suppression_scenario,
    wrist_rotation_scenario,
)


STABLE_PROFILE = {
    "sensitivity": 3.0,
    "y_gain": 2.20,
    "perspective_strength": 2.40,
    "perspective_max_gain": 3.00,
    "smoothing": 0.78,
    "deadzone": 4.2,
    "accel_gain": 0.25,
    "accel_at": 22.0,
    "accel_max_multiplier": 1.30,
}


class VirtualHandRegressionTests(unittest.TestCase):
    def test_stationary_hand_does_not_drift(self) -> None:
        typical = [
            stationary_scenario(0.0025, seed, 300, **STABLE_PROFILE)
            for seed in range(8)
        ]
        noisy = [
            stationary_scenario(0.0040, seed, 300, **STABLE_PROFILE)
            for seed in range(8)
        ]
        self.assertLess(sum(run["path_px"] for run in typical), 0.1)
        self.assertLess(sum(run["path_px"] for run in noisy) / len(noisy), 1.0)
        self.assertLess(max(run["max_radius_px"] for run in noisy), 4.0)
        self.assertEqual(sum(run["false_actions"] for run in typical + noisy), 0)

    def test_intentional_motion_remains_usable(self) -> None:
        result = move_scenario(0.0025, 100, **STABLE_PROFILE)
        self.assertGreater(result["cursor_dx_px"], 120.0)
        self.assertLess(result["cursor_dx_px"], 170.0)

    def test_clicks_hold_position_and_keep_distinct_actions(self) -> None:
        expected = {
            "left": [("click", "left")],
            "double": [("click", "left"), ("click", "left")],
            "right": [("click", "right")],
        }
        for index, kind in enumerate(expected):
            with self.subTest(kind=kind):
                result = click_scenario(
                    kind,
                    0.0025,
                    200 + index,
                    **STABLE_PROFILE,
                )
                self.assertEqual(result["actions"], expected[kind])
                self.assertLessEqual(result["cursor_shift_before_action_px"], 1.0)

    def test_oblique_camera_vertical_motion_is_compensated(self) -> None:
        horizontal = oblique_axis_scenario("x", 0.0025, 410, **STABLE_PROFILE)
        vertical = oblique_axis_scenario("y", 0.0025, 411, **STABLE_PROFILE)
        ratio = vertical["cursor_delta_px"] / horizontal["cursor_delta_px"]
        self.assertGreater(ratio, 0.85)
        self.assertLess(ratio, 1.15)

    def test_fist_scroll_exit_and_followup_gestures_remain_available(self) -> None:
        result = ergonomic_gesture_scenario(**STABLE_PROFILE)
        self.assertEqual(
            result["statuses"],
            [
                "fist: scroll up",
                "fist: action ended",
                "two fingers: right click",
                "fist: show desktop",
            ],
        )
        self.assertEqual(
            result["actions"],
            [
                ("scroll", 3),
                ("click", "right"),
                ("minimize_all", "desktop"),
            ],
        )

    def test_far_hand_motion_is_restored_by_perspective_compensation(self) -> None:
        result = perspective_depth_scenario(**STABLE_PROFILE)
        self.assertGreater(result["compensation_ratio"], 1.35)
        self.assertGreater(
            result["compensated_cursor_dx_px"],
            result["uncompensated_cursor_dx_px"] + 20.0,
        )

    def test_far_stationary_hand_does_not_gain_drift(self) -> None:
        runs = [
            far_stationary_scenario(0.0025, seed, 240, **STABLE_PROFILE)
            for seed in range(6)
        ]
        self.assertLess(
            sum(run["path_px"] for run in runs) / len(runs),
            3.0,
        )
        self.assertLess(max(run["max_radius_px"] for run in runs), 5.0)
        self.assertEqual(sum(run["false_actions"] for run in runs), 0)

    def test_whole_hand_motion_does_not_become_a_false_click(self) -> None:
        result = whole_hand_click_suppression_scenario(**STABLE_PROFILE)
        self.assertEqual(result["false_actions"], 0)
        self.assertGreater(result["suppressed_frames"], 0)
        self.assertGreater(result["cursor_delta_px"], 5.0)

    def test_quiet_palm_wrist_rotation_moves_cursor_horizontally(self) -> None:
        clockwise = wrist_rotation_scenario(12.0, **STABLE_PROFILE)
        counterclockwise = wrist_rotation_scenario(-12.0, **STABLE_PROFILE)
        self.assertGreater(clockwise["cursor_dx_px"], 35.0)
        self.assertLess(counterclockwise["cursor_dx_px"], -35.0)
        self.assertGreater(clockwise["rotation_frames"], 5)
        self.assertGreater(counterclockwise["rotation_frames"], 5)
        self.assertEqual(clockwise["false_actions"], 0)
        self.assertEqual(counterclockwise["false_actions"], 0)


if __name__ == "__main__":
    unittest.main()
