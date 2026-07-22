from __future__ import annotations

import argparse
import json
import logging
import math
import random
from pathlib import Path
from unittest.mock import patch

from handpilot_engine import DeskHandMouse


Landmark = tuple[float, float, float]


BASE_HAND: list[Landmark] = [
    (0.500, 0.760, 0.020),  # wrist
    (0.450, 0.690, 0.005),
    (0.400, 0.640, -0.005),
    (0.355, 0.610, -0.010),
    (0.300, 0.585, -0.015),  # thumb tip: deliberately open
    (0.425, 0.585, 0.000),  # index MCP
    (0.410, 0.485, -0.010),
    (0.405, 0.405, -0.018),
    (0.400, 0.335, -0.022),  # index tip
    (0.485, 0.565, 0.000),  # middle MCP
    (0.485, 0.455, -0.012),
    (0.485, 0.365, -0.020),
    (0.485, 0.295, -0.025),  # middle tip
    (0.545, 0.580, 0.002),  # ring MCP
    (0.555, 0.480, -0.008),
    (0.565, 0.400, -0.015),
    (0.570, 0.335, -0.018),  # ring tip
    (0.600, 0.610, 0.005),  # pinky MCP
    (0.620, 0.530, 0.000),
    (0.635, 0.465, -0.008),
    (0.645, 0.410, -0.010),  # pinky tip
]


class SimulationClock:
    def __init__(self, fps: float = 30.0) -> None:
        self.now = 100.0
        self.step = 1.0 / fps

    def monotonic(self) -> float:
        return self.now

    def tick(self) -> None:
        self.now += self.step


class SimulatedMouse:
    screen_w = 1920
    screen_h = 1080

    def __init__(self) -> None:
        self.x = 960.0
        self.y = 540.0
        self.positions = [(self.x, self.y)]
        self.actions: list[tuple[str, object, float, float]] = []

    def position(self) -> tuple[int, int]:
        return round(self.x), round(self.y)

    def move_to(self, x: float, y: float) -> None:
        self.x = float(x)
        self.y = float(y)
        self.positions.append((self.x, self.y))

    def click(self, button: str) -> None:
        self.actions.append(("click", button, self.x, self.y))

    def double_click(self, button: str = "left") -> None:
        self.actions.append(("double", button, self.x, self.y))

    def scroll(self, steps: int) -> None:
        self.actions.append(("scroll", steps, self.x, self.y))

    def show_desktop(self) -> None:
        self.actions.append(("show_desktop", "desktop", self.x, self.y))

    def minimize_all(self) -> None:
        self.actions.append(("minimize_all", "desktop", self.x, self.y))

    def restore_all(self) -> None:
        self.actions.append(("restore_all", "windows", self.x, self.y))


class HandNoise:
    def __init__(self, sigma: float, seed: int) -> None:
        self.sigma = sigma
        self.random = random.Random(seed)
        self.global_x = 0.0
        self.global_y = 0.0
        self.global_z = 0.0

    def apply(self, hand: list[Landmark]) -> list[Landmark]:
        innovation = self.sigma * 0.39
        self.global_x = self.global_x * 0.92 + self.random.gauss(0.0, innovation)
        self.global_y = self.global_y * 0.92 + self.random.gauss(0.0, innovation)
        self.global_z = self.global_z * 0.92 + self.random.gauss(0.0, innovation * 0.7)
        local = self.sigma * 0.45
        return [
            (
                x + self.global_x + self.random.gauss(0.0, local),
                y + self.global_y + self.random.gauss(0.0, local),
                z + self.global_z + self.random.gauss(0.0, local * 0.7),
            )
            for x, y, z in hand
        ]


def shifted_hand(dx: float = 0.0, dy: float = 0.0) -> list[Landmark]:
    return [(x + dx, y + dy, z) for x, y, z in BASE_HAND]


def rotated_hand(degrees: float) -> list[Landmark]:
    ids = (0, 5, 9, 13, 17)
    center_x = sum(BASE_HAND[index][0] for index in ids) / len(ids)
    center_y = sum(BASE_HAND[index][1] for index in ids) / len(ids)
    angle = math.radians(degrees)
    cosine = math.cos(angle)
    sine = math.sin(angle)
    aspect = DeskHandMouse.WRIST_ROTATION_ASPECT
    hand = []
    for x, y, z in BASE_HAND:
        local_x = (x - center_x) * aspect
        local_y = y - center_y
        hand.append(
            (
                center_x + (local_x * cosine - local_y * sine) / aspect,
                center_y + local_x * sine + local_y * cosine,
                z,
            )
        )
    return hand


def pressed_hand(*fingers: str, amount: float) -> list[Landmark]:
    hand = list(BASE_HAND)
    tips = {"index": 8, "middle": 12, "ring": 16, "pinky": 20}
    for finger in fingers:
        tip = tips[finger]
        x, y, z = hand[tip]
        hand[tip] = (x, y + amount, z + amount * 0.45)
    return hand


def fist_hand(dy: float = 0.0) -> list[Landmark]:
    hand = list(BASE_HAND)
    for mcp, pip, tip in ((5, 6, 8), (9, 10, 12), (13, 14, 16), (17, 18, 20)):
        mcp_x, mcp_y, mcp_z = hand[mcp]
        hand[pip] = (mcp_x, mcp_y - 0.055, mcp_z - 0.012)
        hand[tip] = (mcp_x + 0.010, mcp_y + 0.010, mcp_z - 0.020)
    return [(x, y + dy, z) for x, y, z in hand]


def four_finger_swipe_hand(dy: float) -> list[Landmark]:
    hand = list(BASE_HAND)
    for tip in (8, 12, 16, 20):
        x, y, z = hand[tip]
        hand[tip] = (x, y + dy, z)
    return hand


def scaled_hand(scale: float, dx: float = 0.0, dy: float = 0.0) -> list[Landmark]:
    ids = (0, 5, 9, 13, 17)
    origin = (
        sum(BASE_HAND[index][0] for index in ids) / len(ids),
        sum(BASE_HAND[index][1] for index in ids) / len(ids),
        sum(BASE_HAND[index][2] for index in ids) / len(ids),
    )
    return [
        (
            origin[0] + (x - origin[0]) * scale + dx,
            origin[1] + (y - origin[1]) * scale + dy,
            origin[2] + (z - origin[2]) * scale,
        )
        for x, y, z in BASE_HAND
    ]


def make_controller(mouse: SimulatedMouse, **overrides) -> DeskHandMouse:
    values = {
        "sensitivity": 5.0,
        "y_gain": 1.0,
        "perspective_strength": 2.40,
        "perspective_max_gain": 3.00,
        "smoothing": 0.66,
        "deadzone": 2.0,
        "max_step": 145.0,
        "accel_gain": 0.85,
        "accel_at": 18.0,
        "accel_max_multiplier": 1.85,
        "tap_delta": 0.012,
        "tap_motion_gate": 5.5,
        "tap_time": 0.32,
        "tap_cooldown": 0.38,
        "press_click_delta": 0.018,
        "press_release_delta": 0.004,
        "press_velocity_delta": 0.008,
        "press_click_cooldown": 0.42,
        "right_combo_window": 0.12,
        "index_retrigger_cooldown": 0.16,
        "index_double_click_window": 0.46,
        "scroll_steps": 3,
        "fist_scroll_sensitivity": 5.0,
        "desktop_swipe_distance_px": 78.0,
        "move_spread_open": 0.72,
        "move_spread_close": 0.52,
        "contact_gate": False,
        "contact_calibration_frames": 24,
        "contact_threshold": 0.032,
        "contact_scale_threshold": 0.16,
        "contact_finger_threshold": 0.055,
        "contact_flat_z_threshold": 0.28,
        "invert_y": True,
        "logger": logging.getLogger("handpilot-simulation"),
    }
    values.update(overrides)
    with patch("handpilot_engine.WinMouse", return_value=mouse):
        return DeskHandMouse(**values)


def path_length(positions: list[tuple[float, float]]) -> float:
    return sum(
        math.hypot(bx - ax, by - ay)
        for (ax, ay), (bx, by) in zip(positions, positions[1:])
    )


def max_radius(positions: list[tuple[float, float]]) -> float:
    start_x, start_y = positions[0]
    return max(math.hypot(x - start_x, y - start_y) for x, y in positions)


def feed(
    controller: DeskHandMouse,
    clock: SimulationClock,
    noise: HandNoise,
    hand: list[Landmark],
) -> str:
    status = controller.update(noise.apply(hand))
    clock.tick()
    return status


def stationary_scenario(sigma: float, seed: int, frames: int, **settings) -> dict:
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    noise = HandNoise(sigma, seed)
    statuses = {}
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(frames):
            status = feed(controller, clock, noise, BASE_HAND)
            statuses[status] = statuses.get(status, 0) + 1
    return {
        "path_px": round(path_length(mouse.positions), 2),
        "max_radius_px": round(max_radius(mouse.positions), 2),
        "net_drift_px": round(math.hypot(mouse.x - 960.0, mouse.y - 540.0), 2),
        "moves": len(mouse.positions) - 1,
        "false_actions": len(mouse.actions),
        "statuses": statuses,
    }


def move_scenario(sigma: float, seed: int, **settings) -> dict:
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    noise = HandNoise(sigma, seed)
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(30):
            feed(controller, clock, noise, BASE_HAND)
        start_x = mouse.x
        for frame in range(1, 31):
            feed(controller, clock, noise, shifted_hand(dx=0.12 * frame / 30.0))
        for _ in range(15):
            feed(controller, clock, noise, shifted_hand(dx=0.12))
    return {
        "cursor_dx_px": round(mouse.x - start_x, 2),
        "path_px": round(path_length(mouse.positions), 2),
        "move_events": len(mouse.positions) - 1,
    }


def oblique_axis_scenario(
    axis: str,
    sigma: float,
    seed: int,
    camera_vertical_scale: float = 0.58,
    **settings,
) -> dict:
    """Project equal physical X/Y desk motion through an oblique camera."""
    if axis not in {"x", "y"}:
        raise ValueError("axis must be x or y")
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    noise = HandNoise(sigma, seed)
    # Equal camera-plane travel would need a taller normalized Y distance
    # because a 16:9 frame is normalized independently on each axis. An
    # oblique camera then compresses that depth-axis motion.
    x_distance = 0.12
    y_distance = x_distance * mouse.screen_w / mouse.screen_h * camera_vertical_scale
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(30):
            feed(controller, clock, noise, BASE_HAND)
        start_x, start_y = mouse.x, mouse.y
        for frame in range(1, 31):
            ratio = frame / 30.0
            hand = shifted_hand(
                dx=x_distance * ratio if axis == "x" else 0.0,
                dy=y_distance * ratio if axis == "y" else 0.0,
            )
            feed(controller, clock, noise, hand)
        for _ in range(15):
            feed(
                controller,
                clock,
                noise,
                shifted_hand(
                    dx=x_distance if axis == "x" else 0.0,
                    dy=y_distance if axis == "y" else 0.0,
                ),
            )
    delta = mouse.x - start_x if axis == "x" else mouse.y - start_y
    return {
        "axis": axis,
        "cursor_delta_px": round(abs(delta), 2),
        "path_px": round(path_length(mouse.positions), 2),
        "move_events": len(mouse.positions) - 1,
    }


def click_scenario(kind: str, sigma: float, seed: int, **settings) -> dict:
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    noise = HandNoise(sigma, seed)
    status_counts = {}
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(45):
            feed(controller, clock, noise, BASE_HAND)
        before = (mouse.x, mouse.y)
        fingers = {
            "left": ("index",),
            "double": ("index",),
            "right": ("index", "middle"),
        }[kind]
        press_count = 2 if kind == "double" else 1
        hold_frames = 2 if kind == "double" else 6
        for _press_index in range(press_count):
            for amount in (0.006, 0.013, 0.023, 0.032):
                status = feed(controller, clock, noise, pressed_hand(*fingers, amount=amount))
                status_counts[status] = status_counts.get(status, 0) + 1
            for _ in range(hold_frames):
                status = feed(controller, clock, noise, pressed_hand(*fingers, amount=0.032))
                status_counts[status] = status_counts.get(status, 0) + 1
            for amount in (0.020, 0.008, 0.0):
                status = feed(controller, clock, noise, pressed_hand(*fingers, amount=amount))
                status_counts[status] = status_counts.get(status, 0) + 1
        for _ in range(5):
            status = feed(controller, clock, noise, BASE_HAND)
            status_counts[status] = status_counts.get(status, 0) + 1
    click_position = mouse.actions[0][2:] if mouse.actions else (mouse.x, mouse.y)
    return {
        "actions": [(action, button) for action, button, _x, _y in mouse.actions],
        "cursor_shift_before_action_px": round(
            math.hypot(click_position[0] - before[0], click_position[1] - before[1]),
            2,
        ),
        "status_counts": status_counts,
    }


def ergonomic_gesture_scenario(**settings) -> dict:
    """Exercise axis-locked fist actions, open-hand exit, and right click."""
    mouse = SimulatedMouse()
    controller = make_controller(mouse, **settings)

    closed = fist_hand()
    closed_palm = controller._palm_anchor(closed)
    controller._update_fist(closed, closed_palm, 1.0)
    controller._update_fist(closed, closed_palm, 1.0)
    controller._update_fist(closed, closed_palm, 1.0)
    fist_dy = -(
        controller.FIST_SCROLL_STEP_PX * 1.10
    ) / (mouse.screen_h * controller.y_gain)
    raised = fist_hand(dy=fist_dy)
    scroll_status = controller._update_fist(
        raised,
        controller._palm_anchor(raised),
        1.0,
    )
    opened = shifted_hand(dy=fist_dy)
    controller._update_fist(opened, controller._palm_anchor(opened), 1.0)
    scroll_end_status = controller._update_fist(
        opened,
        controller._palm_anchor(opened),
        1.0,
    )

    controller._update_clicks(0.0, 0.0, 0.0, 0.0, 101.00, two_finger_y=0.50)
    controller._update_clicks(0.03, 0.03, 0.0, 0.0, 101.10, two_finger_y=0.50)
    right_status = controller._update_clicks(
        0.0, 0.0, 0.0, 0.0, 101.22, two_finger_y=0.50
    )

    desktop_fist = fist_hand(dy=fist_dy)
    desktop_palm = controller._palm_anchor(desktop_fist)
    controller._update_fist(desktop_fist, desktop_palm, 1.0)
    controller._update_fist(desktop_fist, desktop_palm, 1.0)
    controller._update_fist(desktop_fist, desktop_palm, 1.0)
    desktop_dx = -(
        controller.desktop_swipe_distance_px * 1.10
    ) / mouse.screen_w
    desktop_left = [
        (x + desktop_dx, y, z)
        for x, y, z in desktop_fist
    ]
    desktop_status = controller._update_fist(
        desktop_left,
        controller._palm_anchor(desktop_left),
        1.0,
    )

    return {
        "statuses": [
            scroll_status,
            scroll_end_status,
            right_status,
            desktop_status,
        ],
        "actions": [(action, value) for action, value, _x, _y in mouse.actions],
    }


def perspective_depth_scenario(**settings) -> dict:
    def run(strength: float) -> float:
        mouse = SimulatedMouse()
        clock = SimulationClock()
        run_settings = dict(settings)
        run_settings["perspective_strength"] = strength
        controller = make_controller(mouse, **run_settings)
        with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
            for _ in range(25):
                controller.update(BASE_HAND)
                clock.tick()
            controller.reset_cursor_motion()
            for _ in range(10):
                controller.update(scaled_hand(0.65))
                clock.tick()
            start_x = mouse.x
            for frame in range(1, 31):
                controller.update(
                    scaled_hand(0.65, dx=0.12 * 0.65 * frame / 30.0)
                )
                clock.tick()
        return round(mouse.x - start_x, 2)

    uncompensated = run(0.0)
    compensated = run(float(settings.get("perspective_strength", 2.40)))
    return {
        "far_scale": 0.65,
        "uncompensated_cursor_dx_px": uncompensated,
        "compensated_cursor_dx_px": compensated,
        "compensation_ratio": round(
            compensated / max(uncompensated, 0.01),
            3,
        ),
    }


def far_stationary_scenario(
    sigma: float,
    seed: int,
    frames: int = 300,
    **settings,
) -> dict:
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    noise = HandNoise(sigma, seed)
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(30):
            controller.update(BASE_HAND)
            clock.tick()
        controller.reset_cursor_motion()
        for _ in range(30):
            controller.update(scaled_hand(0.65))
            clock.tick()
        controller.reset_click_tracking()
        controller.reset_cursor_motion()
        controller.update(scaled_hand(0.65))
        clock.tick()
        start_index = len(mouse.positions) - 1
        start_actions = len(mouse.actions)
        for _ in range(frames):
            controller.update(noise.apply(scaled_hand(0.65)))
            clock.tick()
    positions = mouse.positions[start_index:]
    return {
        "path_px": round(path_length(positions), 2),
        "max_radius_px": round(max_radius(positions), 2),
        "false_actions": len(mouse.actions) - start_actions,
        "perspective_gain": round(controller.last_perspective_gain, 3),
    }


def whole_hand_click_suppression_scenario(**settings) -> dict:
    """Move the whole hand while injecting a false index-tip deformation."""
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    statuses: dict[str, int] = {}

    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(30):
            controller.update(BASE_HAND)
            clock.tick()
        start_position = (mouse.x, mouse.y)
        start_actions = len(mouse.actions)

        moving_hand = BASE_HAND
        for frame in range(1, 19):
            moving_hand = shifted_hand(dy=frame * 0.004)
            tip_x, tip_y, tip_z = moving_hand[controller.INDEX_TIP]
            false_press = min(0.03, frame * 0.008)
            moving_hand[controller.INDEX_TIP] = (
                tip_x,
                tip_y + false_press,
                tip_z + false_press * 0.45,
            )
            status = controller.update(moving_hand)
            statuses[status] = statuses.get(status, 0) + 1
            clock.tick()

        for _ in range(8):
            status = controller.update(moving_hand)
            statuses[status] = statuses.get(status, 0) + 1
            clock.tick()

    return {
        "cursor_delta_px": round(
            math.hypot(mouse.x - start_position[0], mouse.y - start_position[1]),
            2,
        ),
        "false_actions": len(mouse.actions) - start_actions,
        "suppressed_frames": statuses.get("hand move: clicks suppressed", 0),
        "statuses": statuses,
    }


def wrist_rotation_scenario(degrees: float, **settings) -> dict:
    mouse = SimulatedMouse()
    clock = SimulationClock()
    controller = make_controller(mouse, **settings)
    with patch("handpilot_engine.time.monotonic", side_effect=clock.monotonic):
        for _ in range(20):
            controller.update(BASE_HAND)
            clock.tick()
        start_x = mouse.x
        statuses = []
        for frame in range(1, 25):
            statuses.append(
                controller.update(rotated_hand(degrees * frame / 24.0))
            )
            clock.tick()
    return {
        "cursor_dx_px": round(mouse.x - start_x, 2),
        "rotation_frames": sum(
            status.startswith("wrist rotate") for status in statuses
        ),
        "false_actions": len(mouse.actions),
    }


def run_profile(name: str, settings: dict) -> dict:
    stationary = {}
    for label, sigma in (("clean", 0.0010), ("typical", 0.0025), ("noisy", 0.0040)):
        runs = [stationary_scenario(sigma, seed, 300, **settings) for seed in range(12)]
        stationary[label] = {
            "mean_path_px": round(sum(run["path_px"] for run in runs) / len(runs), 2),
            "worst_radius_px": round(max(run["max_radius_px"] for run in runs), 2),
            "mean_net_drift_px": round(
                sum(run["net_drift_px"] for run in runs) / len(runs),
                2,
            ),
            "false_actions": sum(run["false_actions"] for run in runs),
        }
    return {
        "name": name,
        "settings": settings,
        "stationary": stationary,
        "intentional_move": move_scenario(0.0025, 100, **settings),
        "clicks": {
            kind: click_scenario(kind, 0.0025, 200 + index, **settings)
            for index, kind in enumerate(("left", "double", "right"))
        },
        "ergonomic_gestures": ergonomic_gesture_scenario(**settings),
        "perspective_depth": perspective_depth_scenario(**settings),
        "far_stationary": far_stationary_scenario(
            0.0025,
            520,
            **settings,
        ),
        "whole_hand_click_suppression": whole_hand_click_suppression_scenario(
            **settings
        ),
    }


def run_oblique_profile(y_gain: float) -> dict:
    settings = {
        "sensitivity": 3.0,
        "y_gain": y_gain,
        "smoothing": 0.78,
        "deadzone": 4.2,
        "accel_gain": 0.25,
        "accel_at": 22.0,
        "accel_max_multiplier": 1.30,
    }
    horizontal = oblique_axis_scenario("x", 0.0025, 410, **settings)
    vertical = oblique_axis_scenario("y", 0.0025, 411, **settings)
    return {
        "y_gain": y_gain,
        "camera_vertical_scale": 0.58,
        "horizontal": horizontal,
        "vertical": vertical,
        "vertical_to_horizontal": round(
            vertical["cursor_delta_px"] / max(horizontal["cursor_delta_px"], 0.01),
            3,
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output")
    args = parser.parse_args()
    profiles = [
        run_profile("v1.1-current", {}),
        run_profile(
            "conservative-parameters",
            {
                "sensitivity": 3.6,
                "smoothing": 0.76,
                "deadzone": 3.2,
                "accel_gain": 0.45,
                "accel_max_multiplier": 1.45,
            },
        ),
        run_profile(
            "real-video-calm",
            {
                "sensitivity": 3.0,
                "y_gain": 2.20,
                "perspective_strength": 2.40,
                "perspective_max_gain": 3.00,
                "smoothing": 0.78,
                "deadzone": 4.2,
                "accel_gain": 0.25,
                "accel_at": 22.0,
                "accel_max_multiplier": 1.30,
            },
        ),
        run_profile(
            "balanced-a",
            {
                "sensitivity": 4.0,
                "smoothing": 0.74,
                "deadzone": 3.0,
                "accel_gain": 0.45,
                "accel_max_multiplier": 1.45,
            },
        ),
        run_profile(
            "balanced-b",
            {
                "sensitivity": 4.2,
                "smoothing": 0.72,
                "deadzone": 3.2,
                "accel_gain": 0.40,
                "accel_max_multiplier": 1.40,
            },
        ),
        run_profile(
            "balanced-c",
            {
                "sensitivity": 4.0,
                "smoothing": 0.72,
                "deadzone": 3.2,
                "accel_gain": 0.50,
                "accel_max_multiplier": 1.50,
            },
        ),
        run_profile(
            "stable-fast-a",
            {
                "sensitivity": 4.4,
                "smoothing": 0.70,
                "deadzone": 3.0,
                "accel_gain": 0.45,
                "accel_max_multiplier": 1.45,
            },
        ),
        run_profile(
            "stable-fast-b",
            {
                "sensitivity": 4.2,
                "smoothing": 0.70,
                "deadzone": 2.8,
                "accel_gain": 0.45,
                "accel_max_multiplier": 1.45,
            },
        ),
        run_profile(
            "stable-fast-c",
            {
                "sensitivity": 4.4,
                "smoothing": 0.72,
                "deadzone": 3.0,
                "accel_gain": 0.45,
                "accel_max_multiplier": 1.45,
            },
        ),
    ]
    report = {
        "profiles": profiles,
        "oblique_camera": [
            run_oblique_profile(y_gain)
            for y_gain in (1.0, 1.4, 1.7, 2.0, 2.2, 2.4)
        ],
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
