from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from handpilot_config import DEFAULT_CONFIG, load_config


class ConfigMigrationTests(unittest.TestCase):
    def test_v1_1_defaults_migrate_to_real_video_profile(self) -> None:
        old = {
            "camera": 1,
            "inference_width": 480,
            "sensitivity": 5.0,
            "smoothing": 0.66,
            "deadzone": 2.0,
            "accel_gain": 0.85,
            "accel_max_multiplier": 1.85,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        for key in (
            "inference_width",
            "sensitivity",
            "smoothing",
            "deadzone",
            "accel_gain",
            "accel_max_multiplier",
        ):
            self.assertEqual(config[key], DEFAULT_CONFIG[key])
            self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["y_gain"], DEFAULT_CONFIG["y_gain"])
        self.assertEqual(config["scroll_steps"], DEFAULT_CONFIG["scroll_steps"])

    def test_v1_2_defaults_migrate_to_real_video_profile(self) -> None:
        old = {
            "tuning_profile": 2,
            "inference_width": 640,
            "sensitivity": 4.4,
            "smoothing": 0.72,
            "deadzone": 3.0,
            "accel_gain": 0.45,
            "accel_at": 18.0,
            "accel_max_multiplier": 1.45,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        for key in (
            "inference_width",
            "sensitivity",
            "smoothing",
            "deadzone",
            "accel_gain",
            "accel_at",
            "accel_max_multiplier",
        ):
            self.assertEqual(config[key], DEFAULT_CONFIG[key])
            self.assertEqual(config["tuning_profile"], 15)

    def test_v1_3_profile_gains_oblique_compensation_and_scroll_defaults(self) -> None:
        old = {
            "tuning_profile": 3,
            "sensitivity": 3.0,
            "smoothing": 0.78,
            "deadzone": 4.2,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
            self.assertEqual(config["tuning_profile"], 15)
            self.assertEqual(config["y_gain"], DEFAULT_CONFIG["y_gain"])
        self.assertEqual(config["scroll_steps"], 3)

    def test_v1_4_custom_movement_settings_are_preserved(self) -> None:
        old = {
            "tuning_profile": 4,
            "sensitivity": 3.7,
            "y_gain": 2.45,
            "smoothing": 0.81,
            "scroll_steps": 5,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
            self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["sensitivity"], 3.7)
        self.assertEqual(config["y_gain"], 2.45)
        self.assertEqual(config["smoothing"], 0.81)
        self.assertEqual(config["scroll_steps"], 5)

    def test_v1_5_profile_gains_perspective_defaults(self) -> None:
        old = {
            "tuning_profile": 5,
            "sensitivity": 3.6,
            "y_gain": 2.35,
            "scroll_steps": 4,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
            self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["sensitivity"], 3.6)
        self.assertEqual(config["y_gain"], 2.35)
        self.assertEqual(config["scroll_steps"], 4)
        self.assertEqual(
            config["perspective_strength"],
            DEFAULT_CONFIG["perspective_strength"],
        )
        self.assertEqual(
            config["perspective_max_gain"],
            DEFAULT_CONFIG["perspective_max_gain"],
        )

    def test_v1_6_custom_settings_are_preserved(self) -> None:
        old = {
            "tuning_profile": 6,
            "sensitivity": 3.8,
            "y_gain": 2.55,
            "perspective_strength": 2.1,
            "perspective_max_gain": 2.6,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
            self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["sensitivity"], 3.8)
        self.assertEqual(config["y_gain"], 2.55)
        self.assertEqual(config["perspective_strength"], 2.1)
        self.assertEqual(config["perspective_max_gain"], 2.6)

    def test_v1_7_profile_gains_fist_scroll_sensitivity(self) -> None:
        old = {
            "tuning_profile": 7,
            "sensitivity": 3.4,
            "scroll_steps": 4,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
            self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["sensitivity"], 3.4)
        self.assertEqual(config["scroll_steps"], 4)
        self.assertEqual(
            config["fist_scroll_sensitivity"],
            DEFAULT_CONFIG["fist_scroll_sensitivity"],
        )

    def test_v1_9_profile_gains_index_double_click_timing(self) -> None:
        old = {
            "tuning_profile": 9,
            "sensitivity": 3.6,
            "enable_double_click": False,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["sensitivity"], 3.6)
        self.assertFalse(config["enable_double_click"])
        self.assertEqual(
            config["index_retrigger_cooldown"],
            DEFAULT_CONFIG["index_retrigger_cooldown"],
        )
        self.assertEqual(
            config["index_double_click_window"],
            DEFAULT_CONFIG["index_double_click_window"],
        )

    def test_v1_10_profile_gains_four_finger_swipe_and_hud_defaults(self) -> None:
        old = {
            "tuning_profile": 10,
            "fist_scroll_sensitivity": 7.5,
            "enable_show_desktop": False,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["fist_scroll_sensitivity"], 7.5)
        self.assertFalse(config["enable_show_desktop"])
        self.assertEqual(
            config["desktop_swipe_distance_px"],
            DEFAULT_CONFIG["desktop_swipe_distance_px"],
        )
        self.assertTrue(config["command_hud_enabled"])
        self.assertFalse(config["command_hud_always"])
        self.assertTrue(config["pet_click_through"])

    def test_v1_11_profile_replaces_fist_desktop_with_swipe_and_hud(self) -> None:
        old = {
            "tuning_profile": 11,
            "fist_desktop_hold_time": 1.20,
            "fist_desktop_move_tolerance_px": 18.0,
            "enable_show_desktop": True,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(
            config["desktop_swipe_distance_px"],
            DEFAULT_CONFIG["desktop_swipe_distance_px"],
        )
        self.assertTrue(config["command_hud_enabled"])
        self.assertFalse(config["command_hud_always"])
        self.assertTrue(config["pet_click_through"])

    def test_v1_12_profile_gains_wrist_rotation_sensitivity(self) -> None:
        old = {
            "tuning_profile": 12,
            "sensitivity": 3.7,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["sensitivity"], 3.7)
        self.assertEqual(
            config["rotation_sensitivity"],
            DEFAULT_CONFIG["rotation_sensitivity"],
        )

    def test_v2_0_contact_gate_requires_fresh_position_aware_calibration(self) -> None:
        old = {
            "tuning_profile": 13,
            "contact_gate": True,
            "sensitivity": 3.7,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["tuning_profile"], 15)
        self.assertFalse(config["contact_gate"])
        self.assertEqual(config["lift_profile"], {})
        self.assertEqual(config["sensitivity"], 3.7)

    def test_v2_1_valid_personal_lift_profile_is_preserved(self) -> None:
        profile = {
            "version": 2,
            "valid": True,
            "z_plane": [0.0, 0.0, 0.0],
            "scale_plane": [0.0, 0.0, -2.0],
            "z_sigma": 0.003,
            "scale_sigma": 0.012,
            "lift_vector": [-0.4, 0.9],
            "enter_score": 4.0,
            "exit_score": 1.8,
        }
        saved = {
            "tuning_profile": 14,
            "contact_gate": True,
            "lift_profile": profile,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(saved), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertTrue(config["contact_gate"])
        self.assertEqual(config["lift_profile"], profile)
        self.assertEqual(config["tuning_profile"], 15)
        self.assertEqual(config["y_gain"], DEFAULT_CONFIG["y_gain"])

    def test_v2_1_vertical_gain_receives_comfort_boost_once(self) -> None:
        saved = {
            "tuning_profile": 14,
            "y_gain": 2.0,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(saved), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["tuning_profile"], 15)
        self.assertAlmostEqual(config["y_gain"], 2.32)

    def test_custom_sensitivity_is_preserved_during_migration(self) -> None:
        old = {
            "sensitivity": 3.9,
            "smoothing": 0.66,
            "deadzone": 2.0,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(old), encoding="utf-8")
            with patch("handpilot_config.config_path", return_value=path):
                config = load_config()
        self.assertEqual(config["sensitivity"], 3.9)
        self.assertEqual(config["smoothing"], DEFAULT_CONFIG["smoothing"])
        self.assertEqual(config["deadzone"], DEFAULT_CONFIG["deadzone"])


if __name__ == "__main__":
    unittest.main()
