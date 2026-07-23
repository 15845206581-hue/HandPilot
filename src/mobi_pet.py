from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Callable

from PIL import Image


@dataclass(frozen=True)
class PetAnimationSpec:
    state_id: str
    atlas_row: int
    frame_count: int
    durations_ms: tuple[int, ...]
    behavior: str


class MobiSpriteLibrary:
    """Loads the compact Mobi atlas and exposes transparent PIL frames."""

    def __init__(self, manifest_path: str, spritesheet_path: str) -> None:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        cell = manifest["cell"]
        self.cell_width = int(cell["width"])
        self.cell_height = int(cell["height"])
        self.specs: dict[str, PetAnimationSpec] = {}
        for item in manifest["states"]:
            durations = tuple(int(value) for value in item["suggestedDurationsMs"])
            frame_count = int(item["frames"])
            if len(durations) != frame_count:
                raise ValueError(
                    f"{item['id']} has {frame_count} frames but "
                    f"{len(durations)} durations"
                )
            self.specs[str(item["id"])] = PetAnimationSpec(
                state_id=str(item["id"]),
                atlas_row=int(item["atlasRow"]),
                frame_count=frame_count,
                durations_ms=durations,
                behavior=str(item.get("behavior", "")),
            )

        with Image.open(spritesheet_path) as source:
            atlas = source.convert("RGBA")
        required_width = self.cell_width * 8
        required_height = self.cell_height * (
            1 + max(spec.atlas_row for spec in self.specs.values())
        )
        if atlas.width < required_width or atlas.height < required_height:
            raise ValueError(
                f"Mobi atlas is {atlas.width}x{atlas.height}; "
                f"expected at least {required_width}x{required_height}"
            )
        self._frames: dict[str, tuple[Image.Image, ...]] = {}
        for state_id, spec in self.specs.items():
            row_top = spec.atlas_row * self.cell_height
            frames = []
            for column in range(spec.frame_count):
                left = column * self.cell_width
                frames.append(
                    atlas.crop(
                        (
                            left,
                            row_top,
                            left + self.cell_width,
                            row_top + self.cell_height,
                        )
                    )
                )
            self._frames[state_id] = tuple(frames)

    def frames_for(self, state_id: str) -> tuple[Image.Image, ...]:
        return self._frames[state_id]


class PetAnimationController:
    """Priority, coalescing and playback timing for the Mobi pet."""

    COMMAND_TO_STATE = {
        "move": "move",
        "left": "left_click",
        "double": "double_click",
        "right": "right_click",
        "scroll_up": "scroll_up",
        "scroll_down": "scroll_down",
        "desktop_down": "desktop_toggle",
        "desktop_up": "desktop_toggle",
        "desktop_toggle": "desktop_toggle",
        "reposition": "tracking_lost",
        "tracking_lost": "tracking_lost",
        "ready": "idle",
        "stopped": "idle",
        "idle": "idle",
    }
    ONE_SHOT_STATES = {
        "left_click",
        "double_click",
        "right_click",
        "desktop_toggle",
    }
    CONTINUOUS_HOLD_SECONDS = {
        "move": 0.28,
        "scroll_up": 0.36,
        "scroll_down": 0.36,
        "tracking_lost": 0.58,
    }
    PRIORITY = {
        "idle": 0,
        "move": 1,
        "scroll_up": 2,
        "scroll_down": 2,
        "left_click": 3,
        "double_click": 3,
        "right_click": 3,
        "desktop_toggle": 4,
        "tracking_lost": 5,
    }
    RETRIGGER_GUARD_SECONDS = 0.24

    def __init__(
        self,
        specs: dict[str, PetAnimationSpec],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        missing = set(self.PRIORITY) - set(specs)
        if missing:
            raise ValueError(f"Mobi manifest is missing states: {sorted(missing)}")
        self.specs = specs
        self.clock = clock
        now = self.clock()
        self._state = "idle"
        self._frame_position = 0
        self._reverse = False
        self._frame_deadline = now + self._duration_seconds("idle", 0)
        self._continuous_until = float("inf")
        self._fallback_state: str | None = None
        self._fallback_until = 0.0
        self._last_command_key: str | None = None
        self._last_trigger_at: dict[str, float] = {}

    @property
    def state(self) -> str:
        return self._state

    def notify(self, command_key: str, *, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        target = self.COMMAND_TO_STATE.get(command_key)
        if target is None:
            return False

        repeated_command = command_key == self._last_command_key
        self._last_command_key = command_key

        if target == "idle":
            self._fallback_state = None
            self._fallback_until = 0.0
            if self._state not in self.ONE_SHOT_STATES:
                return self._set_state("idle", now=now)
            return False

        if target in self.CONTINUOUS_HOLD_SECONDS:
            hold_until = now + self.CONTINUOUS_HOLD_SECONDS[target]
            self._fallback_state = target
            self._fallback_until = hold_until
            if self._state in self.ONE_SHOT_STATES:
                return False
            if self._state == target:
                self._continuous_until = hold_until
                return False
            if (
                self._state in self.CONTINUOUS_HOLD_SECONDS
                and now <= self._continuous_until
                and self.PRIORITY[self._state] > self.PRIORITY[target]
            ):
                return False
            return self._set_state(
                target,
                now=now,
                continuous_until=hold_until,
            )

        last_trigger = self._last_trigger_at.get(target, float("-inf"))
        if repeated_command or now - last_trigger < self.RETRIGGER_GUARD_SECONDS:
            return False
        self._last_trigger_at[target] = now

        if self._state in self.ONE_SHOT_STATES:
            if target == "double_click" and self._state == "left_click":
                return self._set_state(target, now=now)
            if self.PRIORITY[target] <= self.PRIORITY[self._state]:
                return False

        reverse = command_key == "desktop_up"
        return self._set_state(target, now=now, reverse=reverse)

    def snapshot(
        self,
        *,
        now: float | None = None,
    ) -> tuple[str, int, bool]:
        now = self.clock() if now is None else now
        changed = False
        safety = 0
        while now >= self._frame_deadline and safety < 32:
            changed = True
            safety += 1
            spec = self.specs[self._state]
            next_position = self._frame_position + 1
            if next_position < spec.frame_count:
                self._frame_position = next_position
                self._frame_deadline += self._duration_seconds(
                    self._state,
                    self._frame_position,
                )
                continue

            if self._state in self.ONE_SHOT_STATES:
                self._select_fallback(now)
                continue
            if (
                self._state in self.CONTINUOUS_HOLD_SECONDS
                and now > self._continuous_until
            ):
                self._select_fallback(now, excluding=self._state)
                continue
            self._frame_position = 0
            self._frame_deadline += self._duration_seconds(self._state, 0)

        spec = self.specs[self._state]
        frame_index = (
            spec.frame_count - 1 - self._frame_position
            if self._reverse
            else self._frame_position
        )
        return self._state, frame_index, changed

    def _select_fallback(
        self,
        now: float,
        *,
        excluding: str | None = None,
    ) -> None:
        fallback = self._fallback_state
        if (
            fallback is not None
            and fallback != excluding
            and now <= self._fallback_until
        ):
            self._set_state(
                fallback,
                now=now,
                continuous_until=self._fallback_until,
            )
        else:
            self._fallback_state = None
            self._fallback_until = 0.0
            self._set_state("idle", now=now)

    def _set_state(
        self,
        state_id: str,
        *,
        now: float,
        reverse: bool = False,
        continuous_until: float | None = None,
    ) -> bool:
        was_same = self._state == state_id and self._reverse == reverse
        self._state = state_id
        self._frame_position = 0
        self._reverse = reverse
        self._frame_deadline = now + self._duration_seconds(state_id, 0)
        if continuous_until is not None:
            self._continuous_until = continuous_until
        elif state_id == "idle":
            self._continuous_until = float("inf")
        return not was_same

    def _duration_seconds(self, state_id: str, frame_position: int) -> float:
        duration_ms = self.specs[state_id].durations_ms[frame_position]
        return max(0.016, duration_ms / 1000.0)
