from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from handpilot_diagnostics import AdaptiveCalibrationSession, LandmarkTraceBuffer


def shifted_hand(dx: float = 0.0, dy: float = 0.0) -> list[tuple[float, float, float]]:
    hand = [(0.50, 0.55, 0.0) for _ in range(21)]
    hand[0] = (0.50, 0.76, 0.0)
    for index, x in ((5, 0.41), (9, 0.48), (13, 0.55), (17, 0.62)):
        hand[index] = (x, 0.58, 0.0)
    return [(x + dx, y + dy, z) for x, y, z in hand]


class AdaptiveCalibrationTests(unittest.TestCase):
    def test_three_stage_calibration_returns_bounded_personal_settings(self) -> None:
        session = AdaptiveCalibrationSession(frames_per_stage=20)
        result = None

        for frame in range(20):
            jitter = 0.00012 if frame % 2 else -0.00012
            _, result = session.add(shifted_hand(jitter, 0.0), 1920, 1080)
        for frame in range(20):
            dx = -0.10 + frame * (0.20 / 19)
            _, result = session.add(shifted_hand(dx, 0.0), 1920, 1080)
        for frame in range(20):
            dy = -0.10 + frame * (0.20 / 19)
            _, result = session.add(shifted_hand(0.0, dy), 1920, 1080)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(session.complete)
        self.assertGreaterEqual(result["deadzone"], 1.5)
        self.assertLessEqual(result["deadzone"], 8.0)
        self.assertGreaterEqual(result["smoothing"], 0.58)
        self.assertLessEqual(result["smoothing"], 0.86)
        self.assertGreater(result["y_gain"], 1.4)
        self.assertLess(result["y_gain"], 2.2)
        self.assertGreaterEqual(result["confidence"], 0.90)


class LandmarkTraceBufferTests(unittest.TestCase):
    def test_saved_trace_contains_landmarks_but_no_pixels(self) -> None:
        buffer = LandmarkTraceBuffer(seconds=2.0, assumed_fps=30)
        for frame in range(3):
            buffer.add(
                timestamp_ms=1000 + frame * 40,
                landmarks=shifted_hand(dx=frame * 0.01),
                status="palm move",
                latency_ms=17.5 + frame,
            )

        with tempfile.TemporaryDirectory() as temporary:
            path = buffer.save(
                Path(temporary),
                version="1.9.0",
                config={"camera": 1},
            )
            payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(payload["format"], "handpilot-landmark-trace-v1")
        self.assertEqual(payload["version"], "1.9.0")
        self.assertEqual(len(payload["frames"]), 3)
        self.assertEqual(len(payload["records"]), 3)
        self.assertIn("no camera pixels", payload["privacy"])
        self.assertNotIn("image", payload)


if __name__ == "__main__":
    unittest.main()
