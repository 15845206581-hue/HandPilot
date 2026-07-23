from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from handpilot_contact import valid_lift_profile

APP_NAME = "HandPilot"
DISPLAY_NAME = "HandPilot 桌面手势鼠标"
VERSION = "2.5.0"
STARTUP_VALUE_NAME = "HandPilot"

DEFAULT_CONFIG: dict[str, Any] = {
    "tuning_profile": 15,
    "camera": 1,
    "width": 960,
    "height": 540,
    "inference_width": 640,
    "adaptive_inference": True,
    "inference_min_width": 480,
    "preview_fps": 15,
    "sensitivity": 3.0,
    "rotation_sensitivity": 4.0,
    "y_gain": 2.55,
    "perspective_strength": 2.40,
    "perspective_max_gain": 3.00,
    "smoothing": 0.78,
    "deadzone": 4.2,
    "max_step": 145.0,
    "accel_gain": 0.25,
    "accel_at": 22.0,
    "accel_max_multiplier": 1.30,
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
    "enable_left_click": True,
    "enable_double_click": True,
    "enable_right_click": True,
    "enable_fist_scroll": True,
    "enable_show_desktop": True,
    "move_spread_open": 0.72,
    "move_spread_close": 0.52,
    "contact_gate": False,
    "contact_calibration_frames": 24,
    "contact_threshold": 0.032,
    "contact_scale_threshold": 0.16,
    "contact_finger_threshold": 0.055,
    "contact_flat_z_threshold": 0.28,
    "lift_profile": {},
    "invert_y": True,
    "show_landmarks": True,
    "auto_start_tracking": True,
    "minimize_to_tray": True,
    "start_minimized": False,
    "global_hotkeys": True,
    "command_hud_enabled": True,
    "command_hud_always": False,
    "pet_click_through": True,
    "diagnostic_buffer_seconds": 8.0,
}


def resource_path(name: str) -> str:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return str(base / name)


def config_dir() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    path = Path(base) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def local_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    path = Path(base) / APP_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return config_dir() / "config.json"


def log_path() -> Path:
    return local_data_dir() / "handpilot.log"


def load_config() -> dict[str, Any]:
    config = DEFAULT_CONFIG.copy()
    path = config_path()
    if not path.exists():
        return config
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            loaded_profile = int(loaded.get("tuning_profile", 1))
            for key, default in DEFAULT_CONFIG.items():
                if key not in loaded:
                    continue
                value = loaded[key]
                if isinstance(default, bool):
                    config[key] = bool(value)
                elif isinstance(default, int) and not isinstance(default, bool):
                    config[key] = int(value)
                elif isinstance(default, float):
                    config[key] = float(value)
                elif isinstance(value, type(default)):
                    config[key] = value
            if loaded_profile < 3:
                migrations = {
                    "inference_width": ((480, 640), DEFAULT_CONFIG["inference_width"]),
                    "sensitivity": ((5.0, 4.4), DEFAULT_CONFIG["sensitivity"]),
                    "smoothing": ((0.66, 0.72), DEFAULT_CONFIG["smoothing"]),
                    "deadzone": ((2.0, 3.0), DEFAULT_CONFIG["deadzone"]),
                    "accel_gain": ((0.85, 0.45), DEFAULT_CONFIG["accel_gain"]),
                    "accel_at": ((18.0,), DEFAULT_CONFIG["accel_at"]),
                    "accel_max_multiplier": (
                        (1.85, 1.45),
                        DEFAULT_CONFIG["accel_max_multiplier"],
                    ),
                }
                for key, (old_values, new_value) in migrations.items():
                    if key not in loaded or any(
                        float(loaded[key]) == float(old_value)
                        for old_value in old_values
                    ):
                        config[key] = new_value
                config["tuning_profile"] = 3
            if loaded_profile < 4:
                config["y_gain"] = DEFAULT_CONFIG["y_gain"]
                config["scroll_steps"] = DEFAULT_CONFIG["scroll_steps"]
                config["tuning_profile"] = 4
            if loaded_profile < 5:
                config["tuning_profile"] = 5
            if loaded_profile < 6:
                config["perspective_strength"] = DEFAULT_CONFIG["perspective_strength"]
                config["perspective_max_gain"] = DEFAULT_CONFIG["perspective_max_gain"]
                config["tuning_profile"] = 6
            if loaded_profile < 7:
                config["tuning_profile"] = 7
            if loaded_profile < 8:
                config["fist_scroll_sensitivity"] = DEFAULT_CONFIG[
                    "fist_scroll_sensitivity"
                ]
                config["tuning_profile"] = 8
            if loaded_profile < 9:
                config["adaptive_inference"] = DEFAULT_CONFIG[
                    "adaptive_inference"
                ]
                config["inference_min_width"] = DEFAULT_CONFIG[
                    "inference_min_width"
                ]
                config["preview_fps"] = DEFAULT_CONFIG["preview_fps"]
                config["global_hotkeys"] = DEFAULT_CONFIG["global_hotkeys"]
                config["diagnostic_buffer_seconds"] = DEFAULT_CONFIG[
                    "diagnostic_buffer_seconds"
                ]
                for key in (
                    "enable_left_click",
                    "enable_double_click",
                    "enable_right_click",
                    "enable_fist_scroll",
                    "enable_show_desktop",
                ):
                    config[key] = DEFAULT_CONFIG[key]
                config["tuning_profile"] = 9
            if loaded_profile < 10:
                config["index_retrigger_cooldown"] = DEFAULT_CONFIG[
                    "index_retrigger_cooldown"
                ]
                config["index_double_click_window"] = DEFAULT_CONFIG[
                    "index_double_click_window"
                ]
                config["tuning_profile"] = 10
            if loaded_profile < 11:
                config["tuning_profile"] = 11
            if loaded_profile < 12:
                config["desktop_swipe_distance_px"] = DEFAULT_CONFIG[
                    "desktop_swipe_distance_px"
                ]
                config["command_hud_enabled"] = DEFAULT_CONFIG[
                    "command_hud_enabled"
                ]
                config["command_hud_always"] = DEFAULT_CONFIG[
                    "command_hud_always"
                ]
                config["tuning_profile"] = 12
            if loaded_profile < 13:
                config["rotation_sensitivity"] = DEFAULT_CONFIG[
                    "rotation_sensitivity"
                ]
                config["tuning_profile"] = 13
            if loaded_profile < 14:
                # The former single-baseline contact gate was too sensitive to
                # camera angle and finger pose. Require a fresh position-aware
                # personal calibration before lift-to-reposition can run.
                config["lift_profile"] = DEFAULT_CONFIG["lift_profile"].copy()
                config["contact_gate"] = False
                config["tuning_profile"] = 14
            if loaded_profile < 15:
                # 2.1's first calibration profile made vertical cursor travel
                # merely equal to horizontal travel.  A small comfort boost
                # reduces the physical forward/back hand movement required.
                if loaded_profile >= 14 and "y_gain" in loaded:
                    config["y_gain"] = max(
                        0.5,
                        min(5.0, float(config["y_gain"]) * 1.16),
                    )
                elif abs(float(config["y_gain"]) - 2.20) < 1e-6:
                    config["y_gain"] = DEFAULT_CONFIG["y_gain"]
                config["tuning_profile"] = 15
            if config["contact_gate"] and not valid_lift_profile(
                config.get("lift_profile")
            ):
                config["contact_gate"] = False
    except (OSError, ValueError, TypeError):
        pass
    return config


def save_config(config: dict[str, Any]) -> None:
    clean = DEFAULT_CONFIG.copy()
    for key in clean:
        if key in config:
            clean[key] = config[key]
    path = config_path()
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    app = Path(__file__).resolve().with_name("handpilot_app.py")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    executable = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{executable}" "{app}" --minimized'


def startup_enabled() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            winreg.QueryValueEx(key, STARTUP_VALUE_NAME)
        return True
    except OSError:
        return False


def set_startup(enabled: bool) -> None:
    if os.name != "nt":
        return
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Run",
        0,
        winreg.KEY_SET_VALUE,
    ) as key:
        if enabled:
            winreg.SetValueEx(key, STARTUP_VALUE_NAME, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                winreg.DeleteValue(key, STARTUP_VALUE_NAME)
            except FileNotFoundError:
                pass


def click_sensitivity_to_thresholds(value: float) -> tuple[float, float]:
    value = max(1.0, min(10.0, float(value)))
    press_delta = 0.032 - value * (0.014 / 6.0)
    velocity_delta = 0.012 - value * (0.004 / 6.0)
    return max(0.009, press_delta), max(0.004, velocity_delta)


def thresholds_to_click_sensitivity(press_delta: float) -> float:
    value = (0.032 - float(press_delta)) / (0.014 / 6.0)
    return max(1.0, min(10.0, value))
