from __future__ import annotations

import json
import math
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


def desk_hand(
    *,
    dx: float = 0.0,
    dy: float = 0.0,
    lift: float = 0.0,
) -> list[tuple[float, float, float]]:
    hand = shifted_hand()
    center_x, center_y = 0.512, 0.624
    desk_scale = 1.0 + dy * 0.65
    scale = desk_scale * (1.0 + lift * 0.26)
    return [
        (
            center_x + (x - center_x) * scale + dx,
            center_y + (y - center_y) * scale + dy,
            z - lift * 0.035,
        )
        for x, y, z in hand
    ]


class AdaptiveCalibrationTests(unittest.TestCase):
    @staticmethod
    def _feed_stationary(session: AdaptiveCalibrationSession) -> None:
        for frame in range(session.frames_per_stage + 8):
            jitter = 0.00012 if frame % 2 else -0.00012
            session.add(desk_hand(dx=jitter), 1920, 1080)

    @staticmethod
    def _feed_round_trip(
        session: AdaptiveCalibrationSession,
        *,
        axis: str,
    ) -> None:
        cycle = [
            -0.08 + frame * (0.16 / 29)
            for frame in range(30)
        ] + [
            0.08 - frame * (0.16 / 29)
            for frame in range(30)
        ]
        values = cycle + cycle
        for value in values:
            kwargs = {"dx": value} if axis == "x" else {"dy": value}
            session.add(desk_hand(**kwargs), 1920, 1080)

    def _reach_lift_stage(self, session: AdaptiveCalibrationSession) -> None:
        self._feed_stationary(session)
        self.assertTrue(session.stage_ready)
        self.assertEqual(session.advance_stage(1920, 1080), (True, None))
        self._feed_round_trip(session, axis="x")
        self.assertTrue(session.stage_ready)
        self.assertEqual(session.advance_stage(1920, 1080), (True, None))
        self._feed_round_trip(session, axis="y")
        self.assertTrue(session.stage_ready)
        self.assertEqual(session.advance_stage(1920, 1080), (True, None))

    def test_four_stage_calibration_returns_personal_lift_profile(self) -> None:
        session = AdaptiveCalibrationSession(frames_per_stage=20)
        self._reach_lift_stage(session)
        for cycle in range(3):
            for frame in range(10):
                session.add(desk_hand(lift=frame / 9), 1920, 1080)
            for frame in range(10):
                session.add(desk_hand(lift=1.0 - frame / 9), 1920, 1080)
            for _ in range(4):
                session.add(desk_hand(dx=(cycle - 1) * 0.02), 1920, 1080)

        self.assertTrue(session.stage_ready)
        advanced, result = session.advance_stage(1920, 1080)
        self.assertTrue(advanced)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertTrue(session.complete)
        self.assertGreaterEqual(result["deadzone"], 1.5)
        self.assertLessEqual(result["deadzone"], 8.0)
        self.assertGreaterEqual(result["smoothing"], 0.58)
        self.assertLessEqual(result["smoothing"], 0.86)
        self.assertGreater(result["y_gain"], 1.9)
        self.assertLess(result["y_gain"], 2.3)
        self.assertTrue(result["lift_ready"])
        self.assertTrue(result["lift_profile"]["valid"])
        self.assertGreaterEqual(result["confidence"], 0.75)

    def test_unclear_lift_stage_keeps_reposition_disabled(self) -> None:
        session = AdaptiveCalibrationSession(frames_per_stage=20)
        self._reach_lift_stage(session)
        for frame in range(120):
            session.add(desk_hand(dx=(frame % 5) * 0.001), 1920, 1080)

        self.assertFalse(session.stage_ready)
        self.assertFalse(session.complete)
        self.assertEqual(session.progress()["metrics"]["lift_cycles"], 0)
        self.assertEqual(session.advance_stage(1920, 1080), (False, None))

    def test_ready_stage_waits_for_explicit_user_confirmation(self) -> None:
        session = AdaptiveCalibrationSession(frames_per_stage=20)
        self._feed_stationary(session)
        self.assertTrue(session.stage_ready)
        self.assertEqual(session.progress()["stage"], 0)

        for _ in range(100):
            status, result = session.add(desk_hand(), 1920, 1080)
        self.assertIn("1/4", status)
        self.assertIsNone(result)
        self.assertEqual(session.progress()["stage"], 0)
        self.assertFalse(session.complete)

        self.assertEqual(session.advance_stage(1920, 1080), (True, None))
        self.assertEqual(session.progress()["stage"], 1)

    def test_default_stationary_stage_collects_a_longer_stable_sample(self) -> None:
        session = AdaptiveCalibrationSession()
        for frame in range(55):
            jitter = 0.0001 if frame % 2 else -0.0001
            session.add(desk_hand(dx=jitter), 1920, 1080)
        self.assertFalse(session.stage_ready)
        self.assertLess(session.progress()["progress"], 100)

        for frame in range(25):
            jitter = 0.0001 if frame % 2 else -0.0001
            session.add(desk_hand(dx=jitter), 1920, 1080)
        self.assertTrue(session.stage_ready)
        self.assertEqual(session.progress()["metrics"]["samples"], 75)

    def test_motion_stage_requires_a_return_trip(self) -> None:
        session = AdaptiveCalibrationSession(frames_per_stage=20)
        self._feed_stationary(session)
        session.advance_stage(1920, 1080)
        for frame in range(45):
            dx = -0.10 + frame * (0.20 / 44)
            session.add(desk_hand(dx=dx), 1920, 1080)

        progress = session.progress()
        self.assertFalse(progress["ready"])
        self.assertIn("继续往返", progress["feedback"])
        self.assertEqual(session.advance_stage(1920, 1080), (False, None))

    def test_horizontal_stage_rejects_repeated_but_too_small_motion(self) -> None:
        session = AdaptiveCalibrationSession(frames_per_stage=20)
        self._feed_stationary(session)
        session.advance_stage(1920, 1080)
        cycle = [
            -0.025 + frame * (0.05 / 19)
            for frame in range(20)
        ] + [
            0.025 - frame * (0.05 / 19)
            for frame in range(20)
        ]
        for dx in cycle * 3:
            session.add(desk_hand(dx=dx), 1920, 1080)

        progress = session.progress()
        self.assertFalse(progress["ready"])
        self.assertIn("幅度", progress["feedback"])
        self.assertLess(
            progress["metrics"]["span_px"],
            progress["metrics"]["target_span_px"],
        )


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
