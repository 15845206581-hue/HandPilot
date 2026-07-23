from __future__ import annotations

import unittest
from pathlib import Path

from mobi_pet import MobiSpriteLibrary, PetAnimationController, PetAnimationSpec


def fake_specs() -> dict[str, PetAnimationSpec]:
    return {
        state_id: PetAnimationSpec(
            state_id=state_id,
            atlas_row=row,
            frame_count=2,
            durations_ms=(100, 100),
            behavior="test",
        )
        for row, state_id in enumerate(PetAnimationController.PRIORITY)
    }


class MobiSpriteLibraryTests(unittest.TestCase):
    def test_integrated_assets_are_complete_and_transparent(self) -> None:
        assets = Path(__file__).resolve().parents[1] / "src" / "mobi_pet_assets"
        library = MobiSpriteLibrary(
            str(assets / "animation-manifest.json"),
            str(assets / "mobi-spritesheet.webp"),
        )

        self.assertEqual(set(library.specs), set(PetAnimationController.PRIORITY))
        for state_id, spec in library.specs.items():
            frames = library.frames_for(state_id)
            self.assertEqual(len(frames), spec.frame_count)
            self.assertEqual(frames[0].size, (192, 208))
            self.assertEqual(frames[0].mode, "RGBA")


class PetAnimationControllerTests(unittest.TestCase):
    def test_continuous_move_updates_coalesce_without_restarting(self) -> None:
        controller = PetAnimationController(fake_specs(), clock=lambda: 0.0)

        self.assertTrue(controller.notify("move", now=0.0))
        self.assertEqual(controller.snapshot(now=0.11)[:2], ("move", 1))
        self.assertFalse(controller.notify("move", now=0.12))
        self.assertEqual(controller.snapshot(now=0.12)[:2], ("move", 1))

    def test_click_interrupts_move_then_returns_to_recent_move(self) -> None:
        controller = PetAnimationController(fake_specs(), clock=lambda: 0.0)

        controller.notify("move", now=0.0)
        self.assertTrue(controller.notify("left", now=0.05))
        self.assertEqual(controller.snapshot(now=0.05)[:2], ("left_click", 0))
        self.assertEqual(controller.snapshot(now=0.26)[:2], ("move", 0))

    def test_repeated_status_does_not_retrigger_one_shot_animation(self) -> None:
        controller = PetAnimationController(fake_specs(), clock=lambda: 0.0)

        self.assertTrue(controller.notify("left", now=0.0))
        self.assertEqual(controller.snapshot(now=0.11)[:2], ("left_click", 1))
        self.assertFalse(controller.notify("left", now=0.12))
        self.assertEqual(controller.snapshot(now=0.12)[:2], ("left_click", 1))

    def test_double_click_upgrades_a_single_click_animation(self) -> None:
        controller = PetAnimationController(fake_specs(), clock=lambda: 0.0)

        controller.notify("left", now=0.0)
        self.assertTrue(controller.notify("double", now=0.06))
        self.assertEqual(controller.snapshot(now=0.06)[:2], ("double_click", 0))

    def test_return_to_windows_plays_desktop_animation_in_reverse(self) -> None:
        controller = PetAnimationController(fake_specs(), clock=lambda: 0.0)

        self.assertTrue(controller.notify("desktop_up", now=0.0))
        self.assertEqual(controller.snapshot(now=0.0)[:2], ("desktop_toggle", 1))

    def test_scroll_events_merge_and_expire_to_idle(self) -> None:
        controller = PetAnimationController(fake_specs(), clock=lambda: 0.0)

        self.assertTrue(controller.notify("scroll_down", now=0.0))
        self.assertFalse(controller.notify("scroll_down", now=0.20))
        self.assertEqual(controller.snapshot(now=0.42)[0], "scroll_down")
        self.assertEqual(controller.snapshot(now=0.61)[0], "idle")


if __name__ == "__main__":
    unittest.main()
