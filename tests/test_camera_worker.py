from __future__ import annotations

import queue
import unittest
from unittest.mock import Mock

from camera_worker import CameraWorker
from handpilot_config import DEFAULT_CONFIG


class CameraWorkerLiveSettingsTests(unittest.TestCase):
    def test_fist_scroll_sensitivity_updates_running_controller(self) -> None:
        worker = CameraWorker(DEFAULT_CONFIG, queue.Queue())
        controller = Mock()
        worker._controller = controller

        worker.set_fist_scroll_sensitivity(8.5)

        self.assertEqual(worker.config["fist_scroll_sensitivity"], 8.5)
        controller.set_fist_scroll_sensitivity.assert_called_once_with(8.5)

    def test_fist_scroll_sensitivity_is_clamped(self) -> None:
        worker = CameraWorker(DEFAULT_CONFIG, queue.Queue())
        controller = Mock()
        worker._controller = controller

        worker.set_fist_scroll_sensitivity(99.0)

        self.assertEqual(worker.config["fist_scroll_sensitivity"], 10.0)
        controller.set_fist_scroll_sensitivity.assert_called_once_with(10.0)

    def test_live_settings_are_forwarded_without_camera_restart(self) -> None:
        worker = CameraWorker(DEFAULT_CONFIG, queue.Queue())
        controller = Mock()
        worker._controller = controller

        worker.update_live_settings(
            {
                "sensitivity": 6.5,
                "y_gain": 2.4,
                "enable_double_click": False,
            }
        )

        self.assertEqual(worker.config["sensitivity"], 6.5)
        self.assertEqual(worker.config["y_gain"], 2.4)
        controller.update_runtime_settings.assert_called_once()

    def test_high_latency_downshifts_inference_width(self) -> None:
        config = DEFAULT_CONFIG.copy()
        config.update(
            {
                "adaptive_inference": True,
                "inference_width": 640,
                "inference_min_width": 480,
            }
        )
        events = queue.Queue()
        worker = CameraWorker(config, events)
        worker._latency_samples.extend([95.0] * 30)

        worker._adapt_inference_width(3.0)

        self.assertEqual(worker._current_inference_width, 560)
        self.assertEqual(events.get_nowait(), ("inference_width", 560))


if __name__ == "__main__":
    unittest.main()
