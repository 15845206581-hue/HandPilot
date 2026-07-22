from __future__ import annotations

import json
import unittest
from pathlib import Path

from analyze_real_videos import replay


REAL_VIDEO_PROFILE = {
    "sensitivity": 3.0,
    "y_gain": 2.20,
    "smoothing": 0.78,
    "deadzone": 4.2,
    "accel_gain": 0.25,
    "accel_at": 22.0,
    "accel_max_multiplier": 1.30,
}

TRACE_DIR = Path(__file__).resolve().parents[1] / "real_video_eval" / "results_30fps"


def replay_trace(filename: str) -> dict:
    path = TRACE_DIR / filename
    if not path.exists():
        raise unittest.SkipTest(f"real video trace is missing: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return replay(data["frames"], float(data["fps"]), REAL_VIDEO_PROFILE)


class RealVideoReplayTests(unittest.TestCase):
    def test_common_hand_motion_suppresses_false_clicks(self) -> None:
        table = replay_trace("table_finger_tapping_landmarks.json")
        tablecloth = replay_trace("touching_tablecloth_landmarks.json")
        # Four-finger movement is no longer a modal desktop gesture. A small
        # real palm adjustment may therefore reach normal cursor control, but
        # it must remain conservative and must never become a desktop action.
        self.assertLessEqual(table["cursor_path_px"], 20.0)
        self.assertLessEqual(tablecloth["cursor_path_px"], 45.0)
        self.assertLessEqual(tablecloth["cursor_net_px"], 35.0)
        # Common multi-finger or whole-hand motion must no longer be promoted
        # into a series of button actions. Isolated presses have their own
        # synthetic regression tests where the intended action is unambiguous.
        self.assertLessEqual(len(table["action_events"]), 2)
        self.assertLessEqual(len(tablecloth["action_events"]), 1)
        self.assertFalse(
            any(
                action in {"minimize_all", "restore_all"}
                for action, _value in table["actions"] + tablecloth["actions"]
            )
        )

    def test_small_desk_hand_adjustments_stay_conservative(self) -> None:
        desk = replay_trace("desk_finger_tapping_landmarks.json")
        self.assertLessEqual(desk["cursor_path_px"], 90.0)
        self.assertLessEqual(desk["cursor_net_px"], 60.0)
        self.assertLessEqual(len(desk["action_events"]), 2)


if __name__ == "__main__":
    unittest.main()
