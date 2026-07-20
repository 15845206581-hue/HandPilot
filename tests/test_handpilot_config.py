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
        self.assertEqual(config["tuning_profile"], 8)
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
        self.assertEqual(config["tuning_profile"], 8)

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
        self.assertEqual(config["tuning_profile"], 8)
        self.assertEqual(config["y_gain"], 2.20)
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
        self.assertEqual(config["tuning_profile"], 8)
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
        self.assertEqual(config["tuning_profile"], 8)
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
        self.assertEqual(config["tuning_profile"], 8)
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
        self.assertEqual(config["tuning_profile"], 8)
        self.assertEqual(config["sensitivity"], 3.4)
        self.assertEqual(config["scroll_steps"], 4)
        self.assertEqual(
            config["fist_scroll_sensitivity"],
            DEFAULT_CONFIG["fist_scroll_sensitivity"],
        )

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
