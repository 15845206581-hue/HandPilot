from __future__ import annotations

import math
import unittest

from handpilot_contact import (
    LiftRepositionGate,
    fit_lift_profile,
    lift_score,
    palm_contact_feature,
    valid_lift_profile,
)


def base_hand() -> list[tuple[float, float, float]]:
    hand = [(0.50, 0.55, 0.0) for _ in range(21)]
    hand[0] = (0.50, 0.76, 0.0)
    for mcp, pip, tip, x in (
        (5, 6, 8, 0.41),
        (9, 10, 12, 0.48),
        (13, 14, 16, 0.55),
        (17, 18, 20, 0.62),
    ):
        hand[mcp] = (x, 0.58, 0.0)
        hand[pip] = (x, 0.44, -0.01)
        hand[tip] = (x + 0.01, 0.27, -0.02)
    return hand


def pose(
    *,
    dx: float = 0.0,
    dy: float = 0.0,
    lift: float = 0.0,
) -> list[tuple[float, float, float]]:
    center_x, center_y = 0.512, 0.624
    desk_scale = 1.0 + dy * 0.65
    scale = desk_scale * (1.0 + lift * 0.26)
    return [
        (
            center_x + (x - center_x) * scale + dx,
            center_y + (y - center_y) * scale + dy,
            z - lift * 0.035,
        )
        for x, y, z in base_hand()
    ]


def profile() -> dict:
    ground = []
    for index in range(35):
        ground.append(pose(dx=-0.11 + index * 0.22 / 34.0))
        ground.append(pose(dy=-0.10 + index * 0.20 / 34.0))
    lifted = []
    for index in range(75):
        phase = (index % 25) / 24.0
        lifted.append(
            pose(
                dx=((index // 25) - 1) * 0.04,
                lift=math.sin(math.pi * phase),
            )
        )
    return fit_lift_profile(ground, lifted)


def observed_user_profile() -> dict:
    calibrated = profile()
    calibrated.update(
        enter_score=2.8,
        exit_score=1.346,
        ground_score_p95=0.696,
        lift_score_median=5.833,
    )
    return calibrated


class LiftProfileTests(unittest.TestCase):
    def test_position_aware_plane_does_not_treat_oblique_desk_motion_as_lift(self) -> None:
        calibrated = profile()
        self.assertTrue(valid_lift_profile(calibrated))
        self.assertGreater(calibrated["ground_step_p95"], 0.0)
        threshold = float(calibrated["enter_score"])
        for dy in (-0.10, -0.05, 0.0, 0.05, 0.10):
            score, _feature = lift_score(pose(dy=dy), calibrated)
            self.assertLess(score, threshold)

    def test_fingertip_motion_does_not_change_contact_feature(self) -> None:
        normal = pose()
        tapping = list(normal)
        for index in (8, 12, 16, 20):
            x, y, z = tapping[index]
            tapping[index] = (x + 0.08, y + 0.18, z - 0.20)
        self.assertEqual(palm_contact_feature(normal), palm_contact_feature(tapping))

    def test_lift_state_freezes_then_reanchors_after_stable_landing(self) -> None:
        calibrated = profile()
        gate = LiftRepositionGate(
            enabled=True,
            profile=calibrated,
            screen_width=1920,
            screen_height=1080,
        )
        now = 10.0
        for _ in range(4):
            allowed, status, _score = gate.update(pose(), now=now)
            now += 0.04
            self.assertTrue(allowed)
            self.assertEqual(status, "desk contact")

        saw_candidate = False
        for _ in range(7):
            allowed, status, _score = gate.update(pose(lift=1.0), now=now)
            now += 0.04
            saw_candidate = saw_candidate or status.startswith("lift candidate")
        self.assertTrue(saw_candidate)
        self.assertFalse(allowed)
        self.assertEqual(gate.state, "airborne")
        self.assertEqual(status, "hand lifted: reposition")

        for _ in range(3):
            allowed, status, _score = gate.update(
                pose(dx=0.06, lift=1.0),
                now=now,
            )
            now += 0.04
            self.assertFalse(allowed)
            self.assertEqual(status, "hand lifted: reposition")

        landed_statuses = []
        for _ in range(9):
            allowed, status, _score = gate.update(pose(dx=0.06), now=now)
            now += 0.04
            landed_statuses.append(status)
            self.assertFalse(allowed)
            if status == "hand replaced: cursor reset":
                break
        self.assertIn("hand replaced: cursor reset", landed_statuses)
        self.assertEqual(gate.state, "grounded")

        allowed, status, _score = gate.update(pose(dx=0.06), now=now)
        self.assertTrue(allowed)
        self.assertEqual(status, "desk contact")

    def test_rising_lift_prefreezes_before_full_airborne_confirmation(self) -> None:
        calibrated = profile()
        gate = LiftRepositionGate(
            enabled=True,
            profile=calibrated,
            screen_width=1920,
            screen_height=1080,
        )
        gate.update(pose(), now=20.00)
        gate.update(pose(), now=20.04)

        allowed, status, score = gate.update(pose(lift=0.05), now=20.08)
        self.assertLess(score, float(calibrated["enter_score"]))
        self.assertFalse(allowed)
        self.assertEqual(status, "lift candidate: cursor paused")
        self.assertEqual(gate.state, "grounded")

        # A false early candidate recovers immediately and never latches the
        # hand into airborne mode.
        allowed, status, _score = gate.update(pose(), now=20.12)
        self.assertTrue(allowed)
        self.assertEqual(status, "desk contact")
        self.assertEqual(gate.state, "grounded")

    def test_fast_desk_sweep_vetoes_user_observed_score_spike(self) -> None:
        calibrated = observed_user_profile()
        gate = LiftRepositionGate(
            enabled=True,
            profile=calibrated,
            screen_width=1920,
            screen_height=1080,
        )
        gate.update(pose(), now=30.00)
        gate.update(pose(), now=30.04)

        allowed, status, score = gate.update(
            pose(dx=0.08, lift=0.12),
            now=30.08,
        )
        self.assertGreater(score, float(calibrated["enter_score"]))
        self.assertLess(score, float(calibrated["lift_score_median"]) * 0.68)
        self.assertTrue(gate.last_fast_planar)
        self.assertTrue(allowed)
        self.assertEqual(status, "desk contact: fast move")
        self.assertEqual(gate.state, "grounded")

        # MediaPipe depth/scale can lag behind XY motion for a few frames.
        # Preserve the desk-motion veto briefly after the large sweep stops.
        allowed, status, _score = gate.update(
            pose(dx=0.08, lift=0.12),
            now=30.12,
        )
        self.assertTrue(gate.last_fast_planar)
        self.assertTrue(allowed)
        self.assertEqual(status, "desk contact: fast move")
        self.assertEqual(gate.state, "grounded")

    def test_single_formal_score_spike_cannot_latch_airborne(self) -> None:
        calibrated = observed_user_profile()
        gate = LiftRepositionGate(
            enabled=True,
            profile=calibrated,
            screen_width=1920,
            screen_height=1080,
        )
        gate.update(pose(), now=40.00)
        gate.update(pose(), now=40.04)
        allowed, status, _score = gate.update(pose(lift=0.11), now=40.08)
        self.assertFalse(allowed)
        self.assertEqual(status, "lift candidate: cursor paused")

        # The next frames remain mildly suspicious but no longer exceed the
        # formal threshold.  Confirmation must restart instead of latching.
        for now in (40.12, 40.24):
            allowed, status, _score = gate.update(pose(lift=0.06), now=now)
            self.assertFalse(allowed)
            self.assertEqual(status, "lift candidate: cursor paused")
            self.assertEqual(gate.state, "grounded")
        allowed, status, _score = gate.update(pose(lift=0.06), now=40.32)
        self.assertTrue(allowed)
        self.assertEqual(status, "desk contact")
        self.assertEqual(gate.state, "grounded")

    def test_disabled_or_uncalibrated_gate_never_blocks_existing_control(self) -> None:
        gate = LiftRepositionGate(
            enabled=True,
            profile={},
            screen_width=1920,
            screen_height=1080,
        )
        allowed, status, score = gate.update(pose(), now=1.0)
        self.assertTrue(allowed)
        self.assertEqual(status, "desk contact disabled")
        self.assertEqual(score, 0.0)


if __name__ == "__main__":
    unittest.main()
