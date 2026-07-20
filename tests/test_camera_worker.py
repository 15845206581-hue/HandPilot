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


if __name__ == "__main__":
    unittest.main()
