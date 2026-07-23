from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from tkinter import messagebox
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageGrab, ImageTk

from camera_worker import CameraWorker
from handpilot_contact import valid_lift_profile
from handpilot_engine import WinMouse
from mobi_pet import MobiSpriteLibrary, PetAnimationController
from handpilot_config import (
    APP_NAME,
    DEFAULT_CONFIG,
    DISPLAY_NAME,
    VERSION,
    click_sensitivity_to_thresholds,
    config_path,
    load_config,
    local_data_dir,
    log_path,
    resource_path,
    save_config,
    set_startup,
    startup_enabled,
    thresholds_to_click_sensitivity,
)

try:
    import pystray
except ImportError:
    pystray = None


COLORS = {
    "bg": "#070b12",
    "panel": "#0d1521",
    "card": "#111c2b",
    "card_alt": "#18263a",
    "card_hover": "#20344c",
    "preview": "#04070d",
    "accent": "#62d1ff",
    "accent_hover": "#86ddff",
    "accent_dark": "#16769f",
    "accent_soft": "#102d40",
    "success": "#4de0b5",
    "success_soft": "#102f2a",
    "warning": "#f5c873",
    "danger": "#ff8293",
    "danger_soft": "#391c27",
    "text": "#f5f7fb",
    "muted": "#b5c1d0",
    "subtle": "#8292a8",
    "line": "#26364a",
    "line_soft": "#192638",
    "focus": "#b5e9ff",
}

FONT_UI = "Microsoft YaHei UI"
FONT_DISPLAY = "Segoe UI Variable Display Semibold"
FONT_MONO = "Cascadia Mono"


def enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class SingleInstance:
    def __init__(self) -> None:
        self.handle = None
        self.already_running = False
        if os.name == "nt":
            self.handle = ctypes.windll.kernel32.CreateMutexW(
                None,
                False,
                "Local\\HandPilotDesktopHandMouse-2A5C18D9",
            )
            self.already_running = ctypes.windll.kernel32.GetLastError() == 183


class WindowsGlobalHotkey:
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    WM_QUIT = 0x0012

    def __init__(
        self,
        callback,
        *,
        hotkey_id: int,
        virtual_key: int,
        thread_name: str,
    ) -> None:
        self.callback = callback
        self.hotkey_id = hotkey_id
        self.virtual_key = virtual_key
        self.thread_name = thread_name
        self.thread: threading.Thread | None = None
        self.thread_id: int | None = None
        self.registered = False
        self._ready = threading.Event()

    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self.thread and self.thread.is_alive():
            return self.registered
        self._ready.clear()
        self.thread = threading.Thread(
            target=self._run,
            name=self.thread_name,
            daemon=True,
        )
        self.thread.start()
        self._ready.wait(0.75)
        return self.registered

    def stop(self) -> None:
        thread = self.thread
        thread_id = self.thread_id
        if thread and thread.is_alive() and thread_id is not None:
            ctypes.windll.user32.PostThreadMessageW(
                thread_id,
                self.WM_QUIT,
                0,
                0,
            )
            thread.join(0.75)
        self.thread = None
        self.thread_id = None
        self.registered = False

    def _run(self) -> None:
        user32 = ctypes.windll.user32
        self.thread_id = int(ctypes.windll.kernel32.GetCurrentThreadId())
        self.registered = bool(
            user32.RegisterHotKey(
                None,
                self.hotkey_id,
                self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT,
                self.virtual_key,
            )
        )
        self._ready.set()
        if not self.registered:
            return
        message = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if (
                    message.message == self.WM_HOTKEY
                    and int(message.wParam) == self.hotkey_id
                ):
                    self.callback()
        finally:
            user32.UnregisterHotKey(None, self.hotkey_id)
            self.registered = False


class WindowsDesktopHotkey(WindowsGlobalHotkey):
    def __init__(self, callback) -> None:
        super().__init__(
            callback,
            hotkey_id=0x4844,
            virtual_key=0x44,
            thread_name="HandPilotDesktopHotkey",
        )


class WindowsTrackingHotkey(WindowsGlobalHotkey):
    def __init__(self, callback) -> None:
        super().__init__(
            callback,
            hotkey_id=0x4850,
            virtual_key=0x20,
            thread_name="HandPilotTrackingHotkey",
        )


class CommandHud:
    """Always-on-top Mobi pet that visualizes the latest mouse command."""

    TOPMOST_GUARD_MS = 900
    ANIMATION_TICK_MS = 24
    WIDTH = 252
    HEIGHT = 286
    TRANSPARENT_KEY = "#010203"

    def __init__(
        self,
        root: tk.Tk,
        on_close,
        *,
        click_through: bool = True,
    ) -> None:
        self.root = root
        self.on_close = on_close
        self.click_through = bool(click_through)
        self.window = tk.Toplevel(root)
        self.window.title("HandPilot Mobi 悬浮宠物")
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-topmost", True)
        try:
            self.window.attributes("-transparentcolor", self.TRANSPARENT_KEY)
        except tk.TclError:
            pass
        self.window.configure(bg=self.TRANSPARENT_KEY)
        self.window.geometry(f"{self.WIDTH}x{self.HEIGHT}")
        self._drag_origin: tuple[int, int, int, int] | None = None
        self._topmost_after: str | None = None
        self._animation_after: str | None = None
        self._destroyed = False
        self._last_rendered: tuple[str, int] | None = None
        self._last_status_state: str | None = None
        self._status_by_state: dict[str, tuple[str, str, str]] = {
            "idle": ("等待手势", "Mobi 正在监听你的操作", COLORS["muted"]),
            "move": ("光标移动", "掌心正在控制光标", COLORS["accent"]),
            "left_click": ("左键", "青色左键耳已响应", COLORS["success"]),
            "double_click": ("双击", "连续两次点击", "#ff9fd6"),
            "right_click": ("右键", "珊瑚色右键耳已响应", "#bca6ff"),
            "scroll_up": ("向上滚动", "滚轮持续向上", COLORS["warning"]),
            "scroll_down": ("向下滚动", "滚轮持续向下", COLORS["warning"]),
            "desktop_toggle": ("桌面切换", "显示桌面 / 返回窗口", COLORS["danger"]),
            "tracking_lost": ("重新定位", "正在等待手掌稳定落下", COLORS["warning"]),
        }

        self.sprite_library = MobiSpriteLibrary(
            resource_path("mobi_pet_assets/animation-manifest.json"),
            resource_path("mobi_pet_assets/mobi-spritesheet.webp"),
        )
        self.animation = PetAnimationController(self.sprite_library.specs)
        self._photo_frames: dict[str, tuple[ImageTk.PhotoImage, ...]] = {
            state_id: tuple(
                ImageTk.PhotoImage(frame, master=self.window)
                for frame in self.sprite_library.frames_for(state_id)
            )
            for state_id in self.sprite_library.specs
        }

        self.canvas = tk.Canvas(
            self.window,
            width=self.WIDTH,
            height=self.HEIGHT,
            bg=self.TRANSPARENT_KEY,
            highlightthickness=0,
            borderwidth=0,
        )
        self.canvas.pack(fill="both", expand=True)
        initial_photo = self._photo_frames["idle"][0]
        self._current_photo = initial_photo
        self.pet_item = self.canvas.create_image(
            self.WIDTH // 2,
            106,
            image=initial_photo,
            anchor="center",
        )
        self.bubble = self.canvas.create_rectangle(
            16,
            214,
            self.WIDTH - 16,
            self.HEIGHT - 10,
            fill=COLORS["panel"],
            outline=COLORS["accent_dark"],
            width=1,
        )
        self.status_dot = self.canvas.create_oval(
            29,
            229,
            37,
            237,
            fill=COLORS["muted"],
            outline="",
        )
        self.command_text = self.canvas.create_text(
            45,
            224,
            anchor="nw",
            text="等待手势",
            fill=COLORS["text"],
            font=(FONT_UI, 11, "bold"),
        )
        self.detail_text = self.canvas.create_text(
            29,
            249,
            anchor="nw",
            text="Mobi 正在监听你的操作",
            fill=COLORS["muted"],
            font=(FONT_UI, 8),
        )
        self.canvas.bind("<ButtonPress-1>", self._start_drag)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<Button-3>", lambda _event: self.on_close())
        self.window.update_idletasks()
        self._place_default()
        self.set_click_through(self.click_through)
        self._schedule_animation()

    def _place_default(self) -> None:
        x = max(12, self.window.winfo_screenwidth() - self.WIDTH - 24)
        self.window.geometry(f"{self.WIDTH}x{self.HEIGHT}+{x}+28")

    def _start_drag(self, event: tk.Event) -> None:
        if self.click_through:
            return
        self._drag_origin = (
            int(event.x_root),
            int(event.y_root),
            self.window.winfo_x(),
            self.window.winfo_y(),
        )

    def _drag(self, event: tk.Event) -> None:
        if self.click_through or self._drag_origin is None:
            return
        start_x, start_y, window_x, window_y = self._drag_origin
        x = window_x + int(event.x_root) - start_x
        y = window_y + int(event.y_root) - start_y
        self.window.geometry(f"+{x}+{y}")

    def push(self, key: str, label: str, detail: str, color: str) -> None:
        now = time.monotonic()
        accepted = self.animation.notify(key, now=now)
        target = self.animation.COMMAND_TO_STATE.get(key)
        if target is not None and (accepted or self.animation.state == target):
            self._status_by_state[target] = (label, detail, color)
            self._render_status(target)

    def set_click_through(self, enabled: bool) -> None:
        self.click_through = bool(enabled)
        if os.name != "nt":
            return
        try:
            self.window.update_idletasks()
            user32 = ctypes.windll.user32
            hwnd = int(self.window.winfo_id())
            parent = int(user32.GetParent(hwnd))
            if parent:
                hwnd = parent
            style = int(user32.GetWindowLongW(hwnd, -20))
            style |= 0x00000080  # WS_EX_TOOLWINDOW
            style |= 0x08000000  # WS_EX_NOACTIVATE
            if self.click_through:
                style |= 0x00080000  # WS_EX_LAYERED
                style |= 0x00000020  # WS_EX_TRANSPARENT
            else:
                style &= ~0x00000020
            user32.SetWindowLongW(hwnd, -20, style)
            user32.SetWindowPos(
                hwnd,
                -1,
                0,
                0,
                0,
                0,
                0x0073,  # NOMOVE | NOSIZE | NOACTIVATE | FRAMECHANGED
            )
        except (tk.TclError, OSError, AttributeError):
            pass

    def _schedule_animation(self) -> None:
        if self._destroyed or self._animation_after is not None:
            return
        self._animation_after = self.window.after(
            self.ANIMATION_TICK_MS,
            self._animate,
        )

    def _animate(self) -> None:
        self._animation_after = None
        if self._destroyed:
            return
        state_id, frame_index, _changed = self.animation.snapshot()
        rendered = (state_id, frame_index)
        if rendered != self._last_rendered:
            photo = self._photo_frames[state_id][frame_index]
            self._current_photo = photo
            self.canvas.itemconfigure(self.pet_item, image=photo)
            self._last_rendered = rendered
        if state_id != self._last_status_state:
            self._render_status(state_id)
        self._schedule_animation()

    def _render_status(self, state_id: str) -> None:
        label, detail, color = self._status_by_state[state_id]
        self.canvas.itemconfigure(self.command_text, text=label, fill=color)
        self.canvas.itemconfigure(self.detail_text, text=detail)
        self.canvas.itemconfigure(self.status_dot, fill=color)
        self.canvas.itemconfigure(self.bubble, outline=color)
        self._last_status_state = state_id

    def show(self) -> None:
        self.window.deiconify()
        self.set_click_through(self.click_through)
        self._force_topmost()
        self._schedule_topmost_guard()
        self._schedule_animation()

    def hide(self) -> None:
        if self._topmost_after is not None:
            try:
                self.window.after_cancel(self._topmost_after)
            except tk.TclError:
                pass
            self._topmost_after = None
        self.window.withdraw()

    def destroy(self) -> None:
        self._destroyed = True
        if self._animation_after is not None:
            try:
                self.window.after_cancel(self._animation_after)
            except tk.TclError:
                pass
            self._animation_after = None
        if self._topmost_after is not None:
            try:
                self.window.after_cancel(self._topmost_after)
            except tk.TclError:
                pass
            self._topmost_after = None
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _force_topmost(self) -> None:
        """Keep the HUD above normal windows without stealing keyboard focus."""
        try:
            self.window.attributes("-topmost", True)
            self.window.lift()
            if os.name == "nt":
                ctypes.windll.user32.SetWindowPos(
                    int(self.window.winfo_id()),
                    -1,  # HWND_TOPMOST
                    0,
                    0,
                    0,
                    0,
                    0x0053,  # NOMOVE | NOSIZE | NOACTIVATE | SHOWWINDOW
                )
        except (tk.TclError, OSError):
            pass

    def _schedule_topmost_guard(self) -> None:
        if self._topmost_after is None:
            self._topmost_after = self.window.after(
                self.TOPMOST_GUARD_MS,
                self._maintain_topmost,
            )

    def _maintain_topmost(self) -> None:
        self._topmost_after = None
        try:
            visible = str(self.window.state()) != "withdrawn"
        except tk.TclError:
            return
        if visible:
            self._force_topmost()
            self._schedule_topmost_guard()


class HandPilotApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        minimized: bool = False,
        no_autostart: bool = False,
        no_tray: bool = False,
        ui_smoke_output: str | None = None,
        ui_smoke_compact: bool = False,
        ui_smoke_page: str = "main",
    ) -> None:
        self.root = root
        self.config = load_config()
        self.events: queue.Queue = queue.Queue(maxsize=5)
        self._desktop_hotkey_events: queue.Queue = queue.Queue(maxsize=2)
        self._tracking_hotkey_events: queue.Queue = queue.Queue(maxsize=2)
        self._desktop_hotkey = WindowsDesktopHotkey(
            self._queue_desktop_hotkey,
        )
        self._tracking_hotkey = WindowsTrackingHotkey(
            self._queue_tracking_hotkey,
        )
        self._enable_native_hotkeys = ui_smoke_output is None
        self.worker: CameraWorker | None = None
        self.tray = None
        self.photo: ImageTk.PhotoImage | None = None
        self.last_frame = None
        self._quitting = False
        self._tray_notice_shown = False
        self._no_tray = no_tray
        self._ui_smoke_output = ui_smoke_output
        self._ui_smoke_compact = ui_smoke_compact
        self._ui_smoke_page = ui_smoke_page
        self._pending_calibration = False
        self._hotkey_pause_down = False
        self._hotkey_trace_down = False
        self._hotkey_desktop_down = False
        self._desktop_mouse: WinMouse | None = None
        self._layout_mode: str | None = None
        self._quick_window: tk.Toplevel | None = None
        self._advanced_window: tk.Toplevel | None = None
        self._calibration_window: tk.Toplevel | None = None
        self._settings_canvas: tk.Canvas | None = None
        self._pet_settings_anchor: tk.Widget | None = None
        self._calibration_step_widgets: list[dict[str, tk.Widget]] = []
        self._calibration_progress_var: tk.DoubleVar | None = None
        self._calibration_title_var: tk.StringVar | None = None
        self._calibration_instruction_var: tk.StringVar | None = None
        self._calibration_feedback_var: tk.StringVar | None = None
        self._calibration_action_button: tk.Button | None = None
        self._calibration_started = False
        self._save_buttons: list[tk.Button] = []
        self._tracking_only_buttons: list[tk.Button] = []
        self._settings_dirty = False
        self._save_feedback_after: str | None = None
        self._gesture_nodes: dict[str, tuple[int, ...]] = {}
        self._gesture_rows: dict[str, tuple[tk.Label, tk.Label]] = {}
        self._gesture_history: deque[tuple[str, str, str]] = deque(maxlen=5)
        self._timeline_labels: list[tuple[tk.Label, tk.Label]] = []
        self._last_gesture_kind: str | None = None
        self.command_hud: CommandHud | None = None

        self.root.title(f"{DISPLAY_NAME}  v{VERSION}")
        self.root.geometry("1280x840")
        self.root.minsize(820, 620)
        self.root.configure(bg=COLORS["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self.root.iconbitmap(resource_path("handpilot.ico"))
        except tk.TclError:
            pass

        self.vars: dict[str, tk.Variable] = {
            "camera": tk.IntVar(value=int(self.config["camera"])),
            "sensitivity": tk.DoubleVar(value=float(self.config["sensitivity"])),
            "rotation_sensitivity": tk.DoubleVar(
                value=float(self.config["rotation_sensitivity"])
            ),
            "smoothing": tk.DoubleVar(value=float(self.config["smoothing"])),
            "click_sensitivity": tk.DoubleVar(
                value=thresholds_to_click_sensitivity(float(self.config["press_click_delta"]))
            ),
            "fist_scroll_sensitivity": tk.DoubleVar(
                value=float(self.config["fist_scroll_sensitivity"])
            ),
            "auto_start_tracking": tk.BooleanVar(value=bool(self.config["auto_start_tracking"])),
            "minimize_to_tray": tk.BooleanVar(value=bool(self.config["minimize_to_tray"])),
            "show_landmarks": tk.BooleanVar(value=bool(self.config["show_landmarks"])),
            "startup": tk.BooleanVar(value=startup_enabled()),
            "enable_left_click": tk.BooleanVar(
                value=bool(self.config["enable_left_click"])
            ),
            "enable_double_click": tk.BooleanVar(
                value=bool(self.config["enable_double_click"])
            ),
            "enable_right_click": tk.BooleanVar(
                value=bool(self.config["enable_right_click"])
            ),
            "enable_fist_scroll": tk.BooleanVar(
                value=bool(self.config["enable_fist_scroll"])
            ),
            "enable_show_desktop": tk.BooleanVar(
                value=bool(self.config["enable_show_desktop"])
            ),
            "command_hud_enabled": tk.BooleanVar(
                value=bool(self.config["command_hud_enabled"])
            ),
            "command_hud_always": tk.BooleanVar(
                value=bool(self.config["command_hud_always"])
            ),
            "pet_click_through": tk.BooleanVar(
                value=bool(self.config["pet_click_through"])
            ),
        }
        self.advanced_vars: dict[str, tk.Variable] = {
            "y_gain": tk.DoubleVar(value=float(self.config["y_gain"])),
            "perspective_strength": tk.DoubleVar(
                value=float(self.config["perspective_strength"])
            ),
            "perspective_max_gain": tk.DoubleVar(
                value=float(self.config["perspective_max_gain"])
            ),
            "deadzone": tk.DoubleVar(value=float(self.config["deadzone"])),
            "max_step": tk.DoubleVar(value=float(self.config["max_step"])),
            "accel_gain": tk.DoubleVar(value=float(self.config["accel_gain"])),
            "accel_max_multiplier": tk.DoubleVar(
                value=float(self.config["accel_max_multiplier"])
            ),
            "right_combo_window": tk.DoubleVar(value=float(self.config["right_combo_window"])),
            "index_double_click_window": tk.DoubleVar(
                value=float(self.config["index_double_click_window"])
            ),
            "scroll_steps": tk.IntVar(value=int(self.config["scroll_steps"])),
            "desktop_swipe_distance_px": tk.DoubleVar(
                value=float(self.config["desktop_swipe_distance_px"])
            ),
            "contact_gate": tk.BooleanVar(value=bool(self.config["contact_gate"])),
            "invert_y": tk.BooleanVar(value=bool(self.config["invert_y"])),
            "adaptive_inference": tk.BooleanVar(
                value=bool(self.config["adaptive_inference"])
            ),
            "global_hotkeys": tk.BooleanVar(
                value=bool(self.config["global_hotkeys"])
            ),
        }

        self.status_var = tk.StringVar(value="● 尚未启动")
        self.fps_var = tk.StringVar(value="FPS --")
        self.camera_var = tk.StringVar(value=f"摄像头 {self.config['camera']}")
        self.active_gesture_var = tk.StringVar(value="等待手势")
        self.gesture_detail_var = tk.StringVar(value="将手掌放入摄像头画面")

        self._configure_styles()
        self._build_ui()
        self.command_hud = CommandHud(
            self.root,
            self._disable_command_hud,
            click_through=bool(self.vars["pet_click_through"].get()),
        )
        self._install_variable_feedback()
        self._bind_shortcuts()
        self.root.bind("<Configure>", self._on_root_resize, add="+")
        self.root.bind("<Map>", lambda _event: self.root.after(40, self._sync_command_hud), add="+")
        self.root.bind("<Unmap>", lambda _event: self.root.after(40, self._sync_command_hud), add="+")
        self.root.after_idle(self._update_responsive_layout)
        self.root.after(40, self._poll_events)
        self.root.after(250, self._start_tray)
        self.root.after(120, self._sync_native_hotkeys)
        self.root.after(160, self._sync_command_hud)

        should_minimize = minimized or bool(self.config.get("start_minimized", False))
        if should_minimize:
            self.root.withdraw()

        if ui_smoke_output:
            self.root.after(700, self._prepare_ui_smoke)
        elif bool(self.config["auto_start_tracking"]) and not no_autostart:
            self.root.after(650, self.start_tracking)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "HandPilot.Horizontal.TScale",
            background=COLORS["card"],
            troughcolor=COLORS["line"],
            borderwidth=0,
            lightcolor=COLORS["accent"],
            darkcolor=COLORS["accent"],
            sliderlength=18,
        )
        style.map(
            "HandPilot.Horizontal.TScale",
            background=[("active", COLORS["accent_hover"])],
        )
        style.configure(
            "HandPilot.Horizontal.TProgressbar",
            troughcolor=COLORS["card_alt"],
            background=COLORS["accent"],
            borderwidth=0,
            lightcolor=COLORS["accent"],
            darkcolor=COLORS["accent"],
            thickness=10,
        )
        style.configure(
            "HandPilot.TSpinbox",
            fieldbackground=COLORS["card_alt"],
            background=COLORS["card_alt"],
            foreground=COLORS["text"],
            bordercolor=COLORS["line"],
            arrowsize=15,
            padding=6,
        )
        style.map(
            "HandPilot.TSpinbox",
            fieldbackground=[("readonly", COLORS["card_alt"])],
            foreground=[("readonly", COLORS["text"])],
            bordercolor=[("focus", COLORS["focus"])],
        )
        style.configure(
            "HandPilot.TNotebook",
            background=COLORS["bg"],
            borderwidth=0,
            tabmargins=(0, 0, 0, 8),
        )
        style.configure(
            "HandPilot.TNotebook.Tab",
            background=COLORS["card"],
            foreground=COLORS["muted"],
            borderwidth=0,
            padding=(18, 10),
            font=(FONT_UI, 9, "bold"),
        )
        style.map(
            "HandPilot.TNotebook.Tab",
            background=[("selected", COLORS["card_alt"]), ("active", COLORS["card_hover"])],
            foreground=[("selected", COLORS["text"]), ("active", COLORS["text"])],
        )
        style.configure(
            "HandPilot.Vertical.TScrollbar",
            background=COLORS["card_alt"],
            troughcolor=COLORS["bg"],
            borderwidth=0,
            arrowcolor=COLORS["muted"],
        )

    def _build_ui(self) -> None:
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        self.header = tk.Frame(self.root, bg=COLORS["panel"], height=82)
        self.header.grid(row=0, column=0, sticky="ew")
        self.header.grid_propagate(False)
        self.header.grid_columnconfigure(1, weight=1)

        try:
            icon_image = Image.open(resource_path("handpilot.png")).resize((40, 40))
            self.header_icon = ImageTk.PhotoImage(icon_image)
            tk.Label(self.header, image=self.header_icon, bg=COLORS["panel"]).grid(
                row=0, column=0, padx=(20, 12), pady=17
            )
        except Exception:
            tk.Label(
                self.header,
                text="✋",
                font=("Segoe UI Emoji", 26),
                bg=COLORS["panel"],
                fg=COLORS["accent"],
            ).grid(row=0, column=0, padx=(20, 12), pady=17)

        title_box = tk.Frame(self.header, bg=COLORS["panel"])
        title_box.grid(row=0, column=1, sticky="w")
        tk.Label(
            title_box,
            text="HandPilot",
            font=(FONT_DISPLAY, 19),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        self.title_subtitle = tk.Label(
            title_box,
            text="本地手势控制  ·  画面不离开设备",
            font=(FONT_UI, 9),
            bg=COLORS["panel"],
            fg=COLORS["muted"],
        )
        self.title_subtitle.pack(anchor="w", pady=(2, 0))

        self.status_pill = tk.Label(
            self.header,
            textvariable=self.status_var,
            font=(FONT_UI, 9, "bold"),
            bg=COLORS["accent_soft"],
            fg=COLORS["muted"],
            padx=13,
            pady=7,
        )
        self.status_pill.grid(row=0, column=2, padx=(10, 7))

        self.settings_button = self._button(
            self.header,
            "控制设置",
            self.show_quick_settings,
            COLORS["card_alt"],
            COLORS["text"],
            width=9,
        )
        self.settings_button.grid(row=0, column=3, padx=4, pady=16)

        self.primary_button = self._button(
            self.header,
            "开始控制",
            self.toggle_tracking,
            COLORS["accent"],
            "#06131d",
            width=11,
        )
        self.primary_button.grid(row=0, column=4, padx=(4, 20), pady=16)

        tk.Frame(self.root, bg=COLORS["line"], height=1).grid(
            row=0,
            column=0,
            sticky="sew",
        )

        self.body = tk.Frame(self.root, bg=COLORS["bg"])
        self.body.grid(row=1, column=0, sticky="nsew", padx=16, pady=14)
        self.body.grid_rowconfigure(0, weight=1)
        self.body.grid_columnconfigure(1, weight=1)

        self.motion_rail = tk.Frame(
            self.body,
            bg=COLORS["panel"],
            width=216,
            highlightthickness=1,
            highlightbackground=COLORS["line"],
        )
        self.motion_rail.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
        self.motion_rail.pack_propagate(False)
        self._build_motion_rail(self.motion_rail)

        self.right = tk.Frame(self.body, bg=COLORS["bg"])
        self.right.grid(row=0, column=1, sticky="nsew", padx=(0, 12))
        self.right.grid_rowconfigure(0, weight=1)
        self.right.grid_columnconfigure(0, weight=1)
        self._build_preview(self.right)

        self.sidebar = tk.Frame(
            self.body,
            bg=COLORS["card"],
            width=300,
            highlightthickness=1,
            highlightbackground=COLORS["line"],
        )
        self.sidebar.grid(row=0, column=2, sticky="nse")
        self.sidebar.pack_propagate(False)
        self._build_sidebar(self.sidebar)

    def _build_motion_rail(self, parent: tk.Frame) -> None:
        tk.Label(
            parent,
            text="GESTURE MAP",
            font=(FONT_MONO, 8, "bold"),
            bg=COLORS["panel"],
            fg=COLORS["accent"],
        ).pack(anchor="w", padx=16, pady=(16, 2))
        tk.Label(
            parent,
            text="手势控制",
            font=(FONT_UI, 14, "bold"),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).pack(anchor="w", padx=16)
        tk.Label(
            parent,
            text="掌心负责定位，手指负责指令",
            font=(FONT_UI, 8),
            bg=COLORS["panel"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=16, pady=(3, 8))

        self.hand_map = tk.Canvas(
            parent,
            width=184,
            height=205,
            bg=COLORS["preview"],
            bd=0,
            highlightthickness=1,
            highlightbackground=COLORS["line"],
            cursor="hand2",
        )
        self.hand_map.pack(padx=16, fill="x")
        self._draw_hand_map()

        active = tk.Frame(
            parent,
            bg=COLORS["card_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["accent_dark"],
        )
        active.pack(fill="x", padx=16, pady=12)
        tk.Label(
            active,
            text="当前输入",
            font=(FONT_UI, 8),
            bg=COLORS["card_alt"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=11, pady=(8, 0))
        tk.Label(
            active,
            textvariable=self.active_gesture_var,
            font=(FONT_UI, 11, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["accent"],
        ).pack(anchor="w", padx=11, pady=(1, 0))
        tk.Label(
            active,
            textvariable=self.gesture_detail_var,
            wraplength=170,
            justify="left",
            font=(FONT_UI, 8),
            bg=COLORS["card_alt"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=11, pady=(1, 9))

        list_frame = tk.Frame(parent, bg=COLORS["panel"])
        list_frame.pack(fill="both", expand=True, padx=16)
        for key, label, shortcut, color in (
            ("move", "移动", "掌心", COLORS["accent"]),
            ("left", "左键", "食指 ×1", COLORS["success"]),
            ("double", "双击", "食指 ×2", "#ff9fd6"),
            ("right", "右键", "食指 + 中指", "#bca6ff"),
            ("scroll", "滚轮", "握拳", COLORS["warning"]),
            ("desktop", "桌面", "握拳横滑", COLORS["danger"]),
        ):
            row = tk.Frame(list_frame, bg=COLORS["card"])
            row.pack(fill="x", pady=2)
            dot = tk.Label(
                row,
                text="●",
                font=(FONT_UI, 8),
                bg=COLORS["card"],
                fg=COLORS["line"],
            )
            dot.pack(side="left", padx=(8, 0), pady=4)
            name = tk.Label(
                row,
                text=label,
                font=(FONT_UI, 8, "bold"),
                bg=COLORS["card"],
                fg=COLORS["muted"],
            )
            name.pack(side="left", padx=(6, 0), pady=4)
            tk.Label(
                row,
                text=shortcut,
                font=(FONT_UI, 7),
                bg=COLORS["card"],
                fg=COLORS["subtle"],
            ).pack(side="right", padx=(0, 8), pady=4)
            self._gesture_rows[key] = (dot, name)
            dot._handpilot_active_color = color  # type: ignore[attr-defined]

    def _draw_hand_map(self) -> None:
        canvas = self.hand_map
        canvas.delete("all")
        for radius in (30, 52, 72):
            canvas.create_oval(
                92 - radius,
                110 - radius,
                92 + radius,
                110 + radius,
                outline=COLORS["line"],
            )
        canvas.create_rectangle(72, 153, 112, 195, fill=COLORS["card_alt"], outline="")
        canvas.create_oval(52, 73, 132, 165, fill=COLORS["card_alt"], outline=COLORS["line"], width=2)
        fingers = {
            "index": (68, 88, 60, 28, COLORS["success"]),
            "middle": (86, 82, 84, 17, "#bca6ff"),
            "ring": (104, 85, 108, 27, COLORS["danger"]),
            "pinky": (121, 99, 136, 48, COLORS["warning"]),
        }
        node_map = {"index": "left", "middle": "right", "ring": "desktop", "pinky": "scroll"}
        for finger, (x1, y1, x2, y2, color) in fingers.items():
            tag = node_map[finger]
            canvas.create_line(x1, y1, x2, y2, width=17, fill=COLORS["card_alt"], capstyle="round")
            node = canvas.create_oval(x2 - 7, y2 - 7, x2 + 7, y2 + 7, fill=COLORS["panel"], outline=color, width=2, tags=(tag, "gesture_node"))
            self._gesture_nodes.setdefault(tag, tuple())
            self._gesture_nodes[tag] = self._gesture_nodes[tag] + (node,)
            canvas.tag_bind(tag, "<Button-1>", lambda _event: self.show_advanced())
        palm = canvas.create_oval(80, 112, 104, 136, fill=COLORS["preview"], outline=COLORS["accent"], width=2, tags=("move", "gesture_node"))
        self._gesture_nodes["move"] = (palm,)
        canvas.tag_bind("move", "<Button-1>", lambda _event: self.show_advanced())
        canvas.create_text(92, 188, text="PALM CORE", fill=COLORS["subtle"], font=(FONT_MONO, 7, "bold"))

    def _build_sidebar(self, parent: tk.Frame, *, modal: bool = False) -> None:
        shell = tk.Frame(parent, bg=COLORS["card"])
        shell.pack(fill="both", expand=True)
        shell.grid_rowconfigure(1, weight=1)
        shell.grid_columnconfigure(0, weight=1)

        heading = tk.Frame(shell, bg=COLORS["card"])
        heading.grid(row=0, column=0, columnspan=2, sticky="ew", padx=20, pady=(18, 12))
        tk.Label(
            heading,
            text="快速设置",
            font=(FONT_UI, 15, "bold"),
            bg=COLORS["card"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            heading,
            text="调整立即生效，保存后下次启动继续使用。",
            wraplength=260 if modal else 245,
            justify="left",
            font=(FONT_UI, 9),
            bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(anchor="w", pady=(5, 0))

        canvas = tk.Canvas(
            shell,
            bg=COLORS["card"],
            bd=0,
            highlightthickness=0,
        )
        scrollbar = ttk.Scrollbar(
            shell,
            orient="vertical",
            command=canvas.yview,
            style="HandPilot.Vertical.TScrollbar",
        )
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.grid(row=1, column=0, sticky="nsew", padx=(20, 0))
        scrollbar.grid(row=1, column=1, sticky="ns", padx=(4, 8))
        if not modal:
            self._settings_canvas = canvas
        content = tk.Frame(canvas, bg=COLORS["card"])
        content_id = canvas.create_window((0, 0), window=content, anchor="nw")
        content.bind(
            "<Configure>",
            lambda _event: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda event: canvas.itemconfigure(content_id, width=event.width),
        )

        self._section_label(content, "输入源")

        camera_row = tk.Frame(
            content,
            bg=COLORS["card_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["line"],
        )
        camera_row.pack(fill="x", pady=(6, 16))
        tk.Label(
            camera_row,
            text="摄像头编号",
            font=(FONT_UI, 9, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["text"],
        ).pack(side="left", padx=12, pady=10)
        camera_spin = ttk.Spinbox(
            camera_row,
            from_=0,
            to=9,
            width=5,
            textvariable=self.vars["camera"],
            style="HandPilot.TSpinbox",
            justify="center",
        )
        camera_spin.pack(side="right", padx=9, pady=7)

        self._section_label(content, "灵敏度")

        self._slider(
            content,
            "光标速度",
            self.vars["sensitivity"],
            1.0,
            10.0,
            "{:.1f}",
            hint="控制掌心移动对应的光标幅度",
            on_change=lambda value: self._apply_live_value(
                "sensitivity",
                value,
            ),
        )
        self._slider(
            content,
            "腕转微调",
            self.vars["rotation_sensitivity"],
            0.0,
            10.0,
            "{:.1f}",
            hint="掌心静止时，用手腕左右精细定位",
            on_change=lambda value: self._apply_live_value(
                "rotation_sensitivity",
                value,
            ),
        )
        self._slider(
            content,
            "稳定程度",
            self.vars["smoothing"],
            0.0,
            0.90,
            "{:.2f}",
            hint="数值越高越稳定，跟随会稍慢",
            on_change=lambda value: self._apply_live_value(
                "smoothing",
                value,
            ),
        )
        self._slider(
            content,
            "点击触发",
            self.vars["click_sensitivity"],
            1.0,
            10.0,
            "{:.1f}",
            hint="数值越高，食指短按越容易触发",
            on_change=self._apply_click_sensitivity,
        )
        self._slider(
            content,
            "滚轮速度",
            self.vars["fist_scroll_sensitivity"],
            1.0,
            10.0,
            "{:.1f}",
            hint="握拳上下移动时的滚动强度",
            on_change=self._apply_fist_scroll_sensitivity,
        )

        divider = tk.Frame(content, bg=COLORS["line"], height=1)
        divider.pack(fill="x", pady=(12, 14))

        self._section_label(content, "启动")
        self._check(content, "启动软件后自动开启控制", self.vars["auto_start_tracking"])
        self._check(content, "关闭窗口时最小化到托盘", self.vars["minimize_to_tray"])

        self._section_label(content, "Mobi 悬浮宠物")
        pet_intro = tk.Label(
            content,
            text=(
                "默认在主窗口最小化后出现；开启“主窗口打开时显示”"
                "可以立即预览。"
            ),
            wraplength=220 if modal else 190,
            justify="left",
            anchor="w",
            font=(FONT_UI, 8),
            bg=COLORS["card"],
            fg=COLORS["subtle"],
        )
        pet_intro.pack(fill="x", pady=(4, 7))
        if not modal:
            self._pet_settings_anchor = pet_intro
        self._check(
            content,
            "启用 Mobi 悬浮宠物",
            self.vars["command_hud_enabled"],
            command=self._apply_command_hud_setting,
        )
        self._check(
            content,
            "主窗口打开时显示",
            self.vars["command_hud_always"],
            command=self._apply_command_hud_setting,
        )
        self._check(
            content,
            "鼠标穿透（不遮挡下方点击）",
            self.vars["pet_click_through"],
            command=self._apply_command_hud_setting,
        )
        tk.Label(
            content,
            text="关闭鼠标穿透后，可以拖动 Mobi，右键可关闭。",
            wraplength=220 if modal else 190,
            justify="left",
            anchor="w",
            font=(FONT_UI, 7),
            bg=COLORS["card"],
            fg=COLORS["subtle"],
        ).pack(fill="x", pady=(3, 10))

        self._section_label(content, "预览")
        self._check(content, "预览中显示手部关键点", self.vars["show_landmarks"])
        self._check(content, "登录 Windows 时启动", self.vars["startup"])

        action_row = tk.Frame(shell, bg=COLORS["card"])
        action_row.grid(row=2, column=0, columnspan=2, sticky="ew", padx=20, pady=(12, 8))
        save_button = self._button(
            action_row,
            "保存设置",
            self.save_settings,
            COLORS["success"],
            "#071813",
            width=11,
        )
        save_button.pack(side="left", fill="x", expand=True, padx=(0, 5))
        self._button(
            action_row,
            "高级",
            self.show_advanced,
            COLORS["card_alt"],
            COLORS["text"],
            width=8,
        ).pack(side="left", padx=(5, 0))
        self._save_buttons.append(save_button)

        footer = tk.Frame(shell, bg=COLORS["card"])
        footer.grid(row=3, column=0, columnspan=2, sticky="ew", padx=20, pady=(0, 16))
        tk.Frame(footer, bg=COLORS["line"], height=1).pack(fill="x", pady=(0, 12))
        tk.Label(
            footer,
            text=(
                "● 画面只在本机内存中处理\n"
                f"v{VERSION}  ·  Ctrl+Alt+D 桌面 / 返回"
            ),
            justify="left",
            font=(FONT_UI, 8),
            bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(anchor="w")
        self._bind_sidebar_mousewheel(shell, canvas)

    def _bind_sidebar_mousewheel(
        self,
        shell: tk.Widget,
        canvas: tk.Canvas,
    ) -> None:
        """Route wheel input from every sidebar child to its shared canvas."""
        bind_tag = f"HandPilotSidebarWheel{id(canvas)}"

        def scroll(event) -> str | None:
            delta = int(getattr(event, "delta", 0))
            if delta == 0:
                return None
            units = max(1, abs(delta) // 120)
            canvas.yview_scroll(-units if delta > 0 else units, "units")
            return "break"

        canvas.bind_class(bind_tag, "<MouseWheel>", scroll)

        def install(widget: tk.Widget) -> None:
            tags = list(widget.bindtags())
            if bind_tag not in tags:
                widget.bindtags((bind_tag, *tags))
            for child in widget.winfo_children():
                install(child)

        install(shell)

    def _build_preview(self, parent: tk.Frame) -> None:
        preview_card = tk.Frame(
            parent,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["line"],
        )
        preview_card.grid(row=0, column=0, sticky="nsew")
        preview_card.grid_rowconfigure(2, weight=1)
        preview_card.grid_columnconfigure(0, weight=1)

        preview_header = tk.Frame(preview_card, bg=COLORS["panel"])
        preview_header.grid(row=0, column=0, sticky="ew", padx=18, pady=(13, 8))
        preview_header.grid_columnconfigure(0, weight=1)
        title_stack = tk.Frame(preview_header, bg=COLORS["panel"])
        title_stack.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_stack,
            text="实时预览",
            font=(FONT_UI, 14, "bold"),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            title_stack,
            text="掌心定位与动作反馈",
            font=(FONT_UI, 8),
            bg=COLORS["panel"],
            fg=COLORS["subtle"],
        ).pack(anchor="w", pady=(1, 0))
        calibration_button = self._button(
            preview_header,
            "重新校准",
            self.start_adaptive_calibration,
            COLORS["accent_soft"],
            COLORS["accent"],
            width=9,
        )
        calibration_button.grid(row=0, column=1, padx=(8, 4))
        reset_button = self._button(
            preview_header,
            "复位",
            self.reset_tracking,
            COLORS["card_alt"],
            COLORS["text"],
            width=5,
        )
        reset_button.grid(row=0, column=2, padx=4)
        trace_button = self._button(
            preview_header,
            "保存轨迹",
            self.save_diagnostic_trace,
            COLORS["card_alt"],
            COLORS["text"],
            width=7,
        )
        trace_button.grid(row=0, column=3, padx=(4, 0))
        self._tracking_only_buttons.extend((reset_button, trace_button))
        self._set_tracking_actions_enabled(False)

        preview_meta = tk.Frame(preview_card, bg=COLORS["card"])
        preview_meta.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        tk.Label(
            preview_meta,
            text="●  LOCAL VISION",
            font=(FONT_MONO, 8, "bold"),
            bg=COLORS["card"],
            fg=COLORS["success"],
        ).pack(side="left", padx=(12, 14), pady=6)
        tk.Label(
            preview_meta,
            textvariable=self.camera_var,
            font=(FONT_UI, 8),
            bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(side="left", pady=6)
        tk.Label(
            preview_meta,
            textvariable=self.fps_var,
            font=(FONT_MONO, 9),
            bg=COLORS["card"],
            fg=COLORS["success"],
        ).pack(side="right", padx=12, pady=6)

        self.preview_stage = tk.Frame(preview_card, bg=COLORS["preview"])
        self.preview_stage.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 14))
        self.preview_stage.grid_rowconfigure(0, weight=1)
        self.preview_stage.grid_columnconfigure(0, weight=1)
        self.idle_canvas = tk.Canvas(
            self.preview_stage,
            bg=COLORS["preview"],
            bd=0,
            highlightthickness=0,
        )
        self.idle_canvas.grid(row=0, column=0, sticky="nsew")
        self.idle_canvas.bind("<Configure>", self._draw_idle_stage)
        self.preview_label = tk.Label(
            self.preview_stage,
            text="",
            justify="center",
            font=(FONT_UI, 12),
            bg=COLORS["preview"],
            fg=COLORS["muted"],
            bd=0,
        )
        self.preview_label.grid(row=0, column=0, sticky="nsew")
        self._show_idle_preview()

        hint_section = tk.Frame(parent, bg=COLORS["bg"])
        hint_section.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        hint_header = tk.Frame(hint_section, bg=COLORS["bg"])
        hint_header.pack(fill="x", pady=(0, 8))
        tk.Label(
            hint_header,
            text="最近动作",
            font=(FONT_UI, 10, "bold"),
            bg=COLORS["bg"],
            fg=COLORS["text"],
        ).pack(side="left")
        tk.Label(
            hint_header,
            text="F8 保存轨迹   ·   Ctrl+Alt+D 桌面 / 返回",
            font=(FONT_UI, 8),
            bg=COLORS["bg"],
            fg=COLORS["subtle"],
        ).pack(side="right")
        hints = tk.Frame(hint_section, bg=COLORS["bg"])
        hints.pack(fill="x")
        gesture_hints = [("--", "等待动作", COLORS["subtle"])] * 5
        for column in range(5):
            hints.grid_columnconfigure(column, weight=1)
        for index, (title, detail, color) in enumerate(
            gesture_hints
        ):
            row, column = divmod(index, 5)
            card = tk.Frame(
                hints,
                bg=COLORS["card"],
                highlightthickness=1,
                highlightbackground=COLORS["line_soft"],
            )
            card.grid(
                row=row,
                column=column,
                sticky="ew",
                padx=(0 if column == 0 else 4, 0 if column == 4 else 4),
                pady=0,
            )
            title_label = tk.Label(
                card,
                text=title,
                font=(FONT_UI, 9, "bold"),
                bg=COLORS["card"],
                fg=color,
            )
            title_label.pack(anchor="w", padx=12, pady=(8, 1))
            detail_label = tk.Label(
                card,
                text=detail,
                wraplength=150,
                justify="left",
                font=(FONT_UI, 8),
                bg=COLORS["card"],
                fg=COLORS["muted"],
            )
            detail_label.pack(anchor="w", padx=12, pady=(0, 8))
            self._timeline_labels.append((title_label, detail_label))

    def _show_idle_preview(self) -> None:
        self.preview_label.grid_remove()
        self.idle_canvas.grid(row=0, column=0, sticky="nsew")

    def _show_live_preview(self) -> None:
        self.idle_canvas.grid_remove()
        self.preview_label.grid(row=0, column=0, sticky="nsew")

    def _draw_idle_stage(self, event: tk.Event) -> None:
        canvas = self.idle_canvas
        width = max(320, int(event.width))
        height = max(220, int(event.height))
        scale = min(1.0, max(0.68, min(width / 700.0, height / 420.0)))
        canvas.delete("all")
        grid = max(28, int(38 * scale))
        for x in range(0, width, grid):
            canvas.create_line(x, 0, x, height, fill=COLORS["line_soft"])
        for y in range(0, height, grid):
            canvas.create_line(0, y, width, y, fill=COLORS["line_soft"])

        center_x = width // 2
        center_y = max(int(92 * scale), height // 2 - int(20 * scale))
        for radius, color in (
            (int(88 * scale), COLORS["line"]),
            (int(120 * scale), COLORS["accent_soft"]),
            (int(152 * scale), COLORS["line_soft"]),
        ):
            canvas.create_oval(
                center_x - radius,
                center_y - radius,
                center_x + radius,
                center_y + radius,
                outline=color,
            )
        canvas.create_arc(
            center_x - int(144 * scale),
            center_y - int(144 * scale),
            center_x + int(144 * scale),
            center_y + int(144 * scale),
            start=18,
            extent=118,
            style="arc",
            outline=COLORS["accent"],
            width=max(2, int(3 * scale)),
        )
        canvas.create_arc(
            center_x - int(112 * scale),
            center_y - int(112 * scale),
            center_x + int(112 * scale),
            center_y + int(112 * scale),
            start=205,
            extent=92,
            style="arc",
            outline=COLORS["danger"],
            width=2,
        )

        palm_y = center_y + int(24 * scale)
        canvas.create_rectangle(
            center_x - int(27 * scale),
            palm_y + int(43 * scale),
            center_x + int(27 * scale),
            palm_y + int(70 * scale),
            fill=COLORS["card_alt"],
            outline="",
        )
        canvas.create_oval(
            center_x - int(54 * scale),
            palm_y - int(31 * scale),
            center_x + int(54 * scale),
            palm_y + int(68 * scale),
            fill=COLORS["card_alt"],
            outline=COLORS["accent_dark"],
            width=2,
        )
        for offset, length, color in (
            (-38, 94, COLORS["success"]),
            (-13, 112, COLORS["danger"]),
            (13, 103, "#bca6ff"),
            (38, 80, COLORS["warning"]),
        ):
            finger_x = center_x + int(offset * scale)
            tip_y = palm_y - int(length * scale)
            canvas.create_line(
                finger_x,
                palm_y - int(8 * scale),
                finger_x,
                tip_y,
                fill=COLORS["card_alt"],
                width=max(13, int(20 * scale)),
                capstyle="round",
            )
            canvas.create_oval(
                finger_x - max(4, int(5 * scale)),
                tip_y - max(4, int(5 * scale)),
                finger_x + max(4, int(5 * scale)),
                tip_y + max(4, int(5 * scale)),
                fill=color,
                outline="",
            )
        canvas.create_oval(
            center_x - int(8 * scale),
            palm_y + int(7 * scale),
            center_x + int(8 * scale),
            palm_y + int(23 * scale),
            fill=COLORS["preview"],
            outline=COLORS["accent"],
            width=2,
        )
        canvas.create_text(
            18,
            18,
            anchor="nw",
            text="READY  /  CAMERA STANDBY",
            fill=COLORS["accent"],
            font=(FONT_MONO, 8, "bold"),
        )
        canvas.create_text(
            center_x,
            height - int(38 * scale),
            text="把手掌放入画面，开始手势控制",
            fill=COLORS["text"],
            font=(FONT_UI, max(9, int(11 * scale)), "bold"),
        )
        canvas.create_text(
            center_x,
            height - int(18 * scale),
            text="摄像头画面与识别数据仅在本机处理",
            fill=COLORS["muted"],
            font=(FONT_UI, max(7, int(8 * scale))),
        )

    def _gesture_from_status(self, text: str) -> tuple[str, str, str] | None:
        value = text.lower()
        if "抬手" in text or "落桌" in text or "重新放置" in text:
            return "move", "抬手重定位", "落桌稳定后无跳变接续"
        if "double click" in value or "双击" in text:
            return "double", "食指连按 · 双击", "两次独立短按"
        if "right click" in value or "右键" in text:
            return "right", "双指轻点 · 右键", "食指 + 中指"
        if "left click" in value or "左键" in text:
            return "left", "食指短按 · 左键", "单次独立下压"
        if "desktop" in value or "桌面" in text:
            return "desktop", "握拳横滑 · 桌面切换", "左滑显示 · 右滑返回"
        if "scroll" in value or "滚轮" in text:
            return "scroll", "握拳移动 · 滚轮", "拳头上下移动"
        if (
            "palm move" in value
            or "wrist rotate" in value
            or value == "move"
            or "掌心移动" in text
            or "正在控制光标" in text
            or "手腕" in text
            or "恢复光标" in text
        ):
            return "move", "掌心移动", "光标跟随掌心核心"
        return None

    @staticmethod
    def _command_from_status(text: str) -> tuple[str, str, str, str] | None:
        value = text.lower()
        if (
            "show desk hand" in value
            or "等待手掌进入画面" in text
            or "请把手掌放入画面" in text
        ):
            return (
                "tracking_lost",
                "等待手掌",
                "把手掌放回摄像头画面",
                COLORS["warning"],
            )
        if "手已抬起" in text:
            return "reposition", "抬手重定位", "移动后重新放到桌面", COLORS["accent"]
        if "正在落桌" in text:
            return "reposition", "正在落桌", "短暂保持稳定即可接续", COLORS["warning"]
        if "重新放置完成" in text:
            return "ready", "重新放置完成", "光标已从新位置无跳变接续", COLORS["success"]
        if "double click" in value or "双击" in text:
            return "double", "双击", "食指快速连按两次", "#ff9fd6"
        if "right click" in value or "右键点击" in text:
            return "right", "右键", "食指与中指轻点", "#bca6ff"
        if "left click" in value or "左键点击" in text:
            return "left", "左键", "食指短按", COLORS["success"]
        if "桌面已切换" in text:
            return "desktop_toggle", "桌面切换", "Ctrl+Alt+D 或托盘指令", COLORS["danger"]
        if "show desktop" in value or "显示桌面" in text:
            return "desktop_down", "显示桌面", "握拳向左横滑", COLORS["danger"]
        if "restore windows" in value or "返回窗口" in text:
            return "desktop_up", "返回窗口", "握拳向右横滑", COLORS["danger"]
        if "scroll up" in value or "向上滚动" in text:
            return "scroll_up", "向上滚动", "握拳向上移动", COLORS["warning"]
        if "scroll down" in value or "向下滚动" in text:
            return "scroll_down", "向下滚动", "握拳向下移动", COLORS["warning"]
        if (
            "palm move" in value
            or "wrist rotate" in value
            or "正在控制光标" in text
            or "手腕" in text
            or "恢复光标" in text
            or "整手移动" in text
        ):
            return "move", "光标移动", "掌心核心正在控制光标", COLORS["accent"]
        if "控制已开启" in text:
            return "ready", "控制已开启", "正在等待手势指令", COLORS["success"]
        if "控制已停止" in text:
            return "stopped", "控制已停止", "点击开始控制重新启用", COLORS["muted"]
        return None

    @staticmethod
    def _should_show_command_hud(
        *,
        enabled: bool,
        always: bool,
        root_state: str,
    ) -> bool:
        return enabled and (always or root_state in {"iconic", "withdrawn"})

    def _sync_command_hud(self) -> None:
        hud = self.command_hud
        if hud is None or self._quitting:
            return
        try:
            root_state = str(self.root.state())
        except tk.TclError:
            return
        should_show = self._should_show_command_hud(
            enabled=bool(self.vars["command_hud_enabled"].get()),
            always=bool(self.vars["command_hud_always"].get()),
            root_state=root_state,
        )
        hud.set_click_through(bool(self.vars["pet_click_through"].get()))
        if should_show:
            hud.show()
        else:
            hud.hide()
        self._update_tray_menu()

    def _apply_command_hud_setting(self) -> None:
        self._sync_command_hud()

    def _disable_command_hud(self) -> None:
        self.vars["command_hud_enabled"].set(False)
        if self.command_hud:
            self.command_hud.hide()
        self.save_settings(silent=True)

    def _set_active_gesture(self, kind: str, label: str, detail: str) -> None:
        self.active_gesture_var.set(label)
        self.gesture_detail_var.set(detail)
        visual_kind = "left" if kind == "double" else kind
        for row_kind, (dot, name) in self._gesture_rows.items():
            active = row_kind == kind
            color = getattr(dot, "_handpilot_active_color", COLORS["accent"])
            dot.configure(fg=color if active else COLORS["line"])
            name.configure(fg=COLORS["text"] if active else COLORS["muted"])
        if hasattr(self, "hand_map"):
            for node_kind, nodes in self._gesture_nodes.items():
                for node in nodes:
                    self.hand_map.itemconfigure(
                        node,
                        width=3 if node_kind == visual_kind else 2,
                        fill=COLORS["card_hover"] if node_kind == visual_kind else COLORS["panel"],
                    )
        if kind != "move" and kind != self._last_gesture_kind:
            self._gesture_history.appendleft((kind, label, time.strftime("%H:%M:%S")))
            self._refresh_gesture_timeline()
        self._last_gesture_kind = kind

    def _refresh_gesture_timeline(self) -> None:
        palette = {
            "left": COLORS["success"],
            "double": "#ff9fd6",
            "right": "#bca6ff",
            "scroll": COLORS["warning"],
            "desktop": COLORS["danger"],
        }
        history = list(self._gesture_history)
        for index, (title_label, detail_label) in enumerate(self._timeline_labels):
            if index < len(history):
                kind, label, timestamp = history[index]
                title_label.configure(text=label.split(" · ")[-1], fg=palette.get(kind, COLORS["accent"]))
                detail_label.configure(text=timestamp)
            else:
                title_label.configure(text="--", fg=COLORS["subtle"])
                detail_label.configure(text="等待动作")

    @staticmethod
    def _section_label(parent: tk.Widget, text: str) -> None:
        background = str(parent.cget("bg"))
        tk.Label(
            parent,
            text=text.upper(),
            font=(FONT_UI, 8, "bold"),
            bg=background,
            fg=COLORS["accent"],
        ).pack(anchor="w", pady=(0, 5))
        tk.Frame(parent, bg=COLORS["line_soft"], height=1).pack(
            fill="x",
            pady=(0, 8),
        )

    def _slider(
        self,
        parent: tk.Widget,
        label: str,
        variable: tk.DoubleVar,
        minimum: float,
        maximum: float,
        fmt: str,
        hint: str | None = None,
        on_change=None,
    ) -> None:
        background = str(parent.cget("bg"))
        header = tk.Frame(parent, bg=background)
        header.pack(fill="x", pady=(3, 0))
        tk.Label(
            header,
            text=label,
            font=(FONT_UI, 9),
            bg=background,
            fg=COLORS["text"],
        ).pack(side="left")
        value_label = tk.Label(
            header,
            text=fmt.format(variable.get()),
            font=(FONT_MONO, 9, "bold"),
            bg=COLORS["accent_soft"],
            fg=COLORS["accent"],
            padx=7,
            pady=2,
        )
        value_label.pack(side="right")

        if hint:
            tk.Label(
                parent,
                text=hint,
                font=(FONT_UI, 7),
                bg=background,
                fg=COLORS["subtle"],
                anchor="w",
            ).pack(fill="x", pady=(1, 1))

        def update_value(value: str) -> None:
            value_label.configure(text=fmt.format(float(value)))
            if on_change is not None:
                on_change(float(value))

        scale = ttk.Scale(
            parent,
            from_=minimum,
            to=maximum,
            variable=variable,
            command=update_value,
            style="HandPilot.Horizontal.TScale",
            takefocus=True,
        )
        scale.pack(fill="x", pady=(3, 10))

    def _check(
        self,
        parent: tk.Widget,
        text: str,
        variable: tk.BooleanVar,
        *,
        command=None,
    ) -> None:
        row = tk.Frame(
            parent,
            bg=COLORS["card_alt"],
            highlightthickness=1,
            highlightbackground=COLORS["line"],
            cursor="hand2",
            takefocus=False,
        )
        row.pack(fill="x", pady=3)
        row.grid_columnconfigure(0, weight=1)
        label = tk.Label(
            row,
            text=text,
            bg=COLORS["card_alt"],
            fg=COLORS["text"],
            font=(FONT_UI, 9),
            justify="left",
            anchor="w",
            bd=0,
            cursor="hand2",
        )
        label.grid(row=0, column=0, sticky="ew", padx=(10, 6), pady=8)
        toggle = tk.Button(
            row,
            width=6,
            relief="flat",
            bd=0,
            cursor="hand2",
            takefocus=True,
            highlightthickness=2,
            highlightbackground=COLORS["card_alt"],
            highlightcolor=COLORS["focus"],
            font=(FONT_UI, 8, "bold"),
            padx=5,
            pady=4,
        )
        toggle.grid(row=0, column=1, sticky="e", padx=(0, 8), pady=6)

        def render(*_args) -> None:
            try:
                enabled = bool(variable.get())
                if not row.winfo_exists():
                    return
                toggle.configure(
                    text="已开启" if enabled else "已关闭",
                    bg=COLORS["success_soft"] if enabled else COLORS["card"],
                    fg=COLORS["success"] if enabled else COLORS["muted"],
                    activebackground=(
                        COLORS["accent_soft"] if enabled else COLORS["card_hover"]
                    ),
                    activeforeground=(
                        COLORS["success"] if enabled else COLORS["text"]
                    ),
                )
                row.configure(
                    highlightbackground=(
                        COLORS["accent_dark"] if enabled else COLORS["line"]
                    )
                )
            except tk.TclError:
                pass

        def toggle_value(_event=None) -> str:
            variable.set(not bool(variable.get()))
            if command is not None:
                command()
            return "break"

        toggle.configure(command=toggle_value)
        row.bind("<Button-1>", toggle_value)
        label.bind("<Button-1>", toggle_value)
        row.bind(
            "<Configure>",
            lambda event: label.configure(
                wraplength=max(110, int(event.width) - 92)
            ),
        )
        trace_name = variable.trace_add("write", render)

        def remove_trace(event) -> None:
            if event.widget is not row:
                return
            try:
                variable.trace_remove("write", trace_name)
            except tk.TclError:
                pass

        row.bind("<Destroy>", remove_trace, add="+")
        render()

    def _button(
        self,
        parent: tk.Widget,
        text: str,
        command,
        bg: str,
        fg: str,
        *,
        width: int,
    ) -> tk.Button:
        parent_bg = str(parent.cget("bg"))
        button = tk.Button(
            parent,
            text=text,
            command=command,
            width=width,
            bg=bg,
            fg=fg,
            activebackground=self._hover_color(bg),
            activeforeground=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=12,
            pady=9,
            font=(FONT_UI, 9, "bold"),
            takefocus=True,
            highlightthickness=2,
            highlightbackground=parent_bg,
            highlightcolor=COLORS["focus"],
            disabledforeground=COLORS["subtle"],
        )
        button._handpilot_bg = bg  # type: ignore[attr-defined]
        button._handpilot_fg = fg  # type: ignore[attr-defined]
        button.bind(
            "<Enter>",
            lambda _event, item=button: self._button_hover(item, True),
        )
        button.bind(
            "<Leave>",
            lambda _event, item=button: self._button_hover(item, False),
        )
        return button

    @staticmethod
    def _hover_color(color: str) -> str:
        color = color.lstrip("#")
        if len(color) != 6:
            return COLORS["card_hover"]
        channels = [int(color[index:index + 2], 16) for index in (0, 2, 4)]
        lightened = [min(255, round(channel + (255 - channel) * 0.12)) for channel in channels]
        return "#" + "".join(f"{channel:02x}" for channel in lightened)

    def _button_hover(self, button: tk.Button, hovered: bool) -> None:
        if str(button.cget("state")) == "disabled":
            return
        background = getattr(button, "_handpilot_bg", COLORS["card_alt"])
        button.configure(bg=self._hover_color(background) if hovered else background)

    def _set_button_palette(self, button: tk.Button, bg: str, fg: str) -> None:
        button._handpilot_bg = bg  # type: ignore[attr-defined]
        button._handpilot_fg = fg  # type: ignore[attr-defined]
        button.configure(
            bg=bg,
            fg=fg,
            activebackground=self._hover_color(bg),
            activeforeground=fg,
        )

    def _set_tracking_actions_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for button in self._tracking_only_buttons:
            button.configure(state=state)

    def _install_variable_feedback(self) -> None:
        seen: set[int] = set()
        for variable in (*self.vars.values(), *self.advanced_vars.values()):
            if id(variable) in seen:
                continue
            seen.add(id(variable))
            variable.trace_add("write", self._mark_settings_dirty)

    def _mark_settings_dirty(self, *_args) -> None:
        self._settings_dirty = True
        self._refresh_save_buttons("保存更改")

    def _refresh_save_buttons(self, text: str) -> None:
        alive: list[tk.Button] = []
        for button in self._save_buttons:
            try:
                if button.winfo_exists():
                    button.configure(text=text)
                    alive.append(button)
            except tk.TclError:
                continue
        self._save_buttons = alive

    def _show_saved_feedback(self) -> None:
        self._settings_dirty = False
        self._refresh_save_buttons("已保存 ✓")
        if self._save_feedback_after is not None:
            self.root.after_cancel(self._save_feedback_after)

        def restore_label() -> None:
            self._save_feedback_after = None
            self._refresh_save_buttons(
                "保存更改" if self._settings_dirty else "保存设置"
            )

        self._save_feedback_after = self.root.after(1400, restore_label)

    def _bind_shortcuts(self) -> None:
        self.root.bind(
            "<Control-Return>",
            lambda _event: (self.toggle_tracking(), "break")[1],
        )
        self.root.bind(
            "<Control-s>",
            lambda _event: (self.save_settings(), "break")[1],
        )
        self.root.bind(
            "<Control-comma>",
            lambda _event: (self.show_quick_settings(), "break")[1],
        )

    def _on_root_resize(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self._update_responsive_layout()

    def _update_responsive_layout(self) -> None:
        if not hasattr(self, "body"):
            return
        width = self.root.winfo_width()
        mode = "compact" if width < 980 else "wide" if width < 1240 else "deck"
        if mode == self._layout_mode:
            return
        self._layout_mode = mode
        if mode == "compact":
            self.motion_rail.grid_remove()
            self.sidebar.grid_remove()
            self.right.grid_configure(row=0, column=0, padx=0)
            self.body.grid_columnconfigure(0, weight=1)
            self.body.grid_columnconfigure(1, weight=0)
            self.body.grid_columnconfigure(2, weight=0)
            self.title_subtitle.configure(text="本地控制  ·  紧凑视图")
        elif mode == "wide":
            self.motion_rail.grid_remove()
            self.body.grid_columnconfigure(0, weight=0)
            self.body.grid_columnconfigure(1, weight=1)
            self.body.grid_columnconfigure(2, weight=0)
            self.sidebar.grid(row=0, column=0, sticky="nsw", padx=(0, 18))
            self.right.grid_configure(row=0, column=1, padx=0)
            self.title_subtitle.configure(text="状态优先  ·  画面不离开设备")
        else:
            self.body.grid_columnconfigure(0, weight=0)
            self.body.grid_columnconfigure(1, weight=1)
            self.body.grid_columnconfigure(2, weight=0)
            self.motion_rail.grid(row=0, column=0, sticky="nsw", padx=(0, 12))
            self.right.grid_configure(row=0, column=1, padx=(0, 12))
            self.sidebar.grid(row=0, column=2, sticky="nse", padx=0)
            self.title_subtitle.configure(text="实时手势控制台  ·  本地处理")

    def _position_child(self, window: tk.Toplevel) -> None:
        self.root.update_idletasks()
        window.update_idletasks()
        x = self.root.winfo_rootx() + max(
            20,
            (self.root.winfo_width() - window.winfo_width()) // 2,
        )
        y = self.root.winfo_rooty() + max(
            20,
            (self.root.winfo_height() - window.winfo_height()) // 2,
        )
        window.geometry(f"+{x}+{y}")

    def _activate_child(self, window: tk.Toplevel) -> None:
        self._position_child(window)
        window.lift()
        window.focus_force()

    def show_quick_settings(self) -> None:
        if self._quick_window and self._quick_window.winfo_exists():
            self._quick_window.deiconify()
            self._quick_window.lift()
            self._quick_window.focus_force()
            return
        window = tk.Toplevel(self.root)
        self._quick_window = window
        window.title("HandPilot 控制设置")
        window.geometry("460x740")
        window.minsize(420, 620)
        window.resizable(True, True)
        window.configure(bg=COLORS["card"])
        window.transient(self.root)
        window.grab_set()
        try:
            window.iconbitmap(resource_path("handpilot.ico"))
        except tk.TclError:
            pass

        def close_window() -> None:
            self._quick_window = None
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        self._build_sidebar(window, modal=True)
        self.root.after_idle(lambda: self._activate_child(window))

    def _collect_config(self) -> dict:
        config = self.config.copy()
        config["camera"] = int(self.vars["camera"].get())
        config["sensitivity"] = round(float(self.vars["sensitivity"].get()), 2)
        config["rotation_sensitivity"] = round(
            float(self.vars["rotation_sensitivity"].get()),
            2,
        )
        config["smoothing"] = round(float(self.vars["smoothing"].get()), 3)
        press_delta, velocity_delta = click_sensitivity_to_thresholds(
            float(self.vars["click_sensitivity"].get())
        )
        config["press_click_delta"] = round(press_delta, 5)
        config["press_velocity_delta"] = round(velocity_delta, 5)
        config["fist_scroll_sensitivity"] = round(
            float(self.vars["fist_scroll_sensitivity"].get()),
            2,
        )
        config["auto_start_tracking"] = bool(self.vars["auto_start_tracking"].get())
        config["minimize_to_tray"] = bool(self.vars["minimize_to_tray"].get())
        config["command_hud_enabled"] = bool(self.vars["command_hud_enabled"].get())
        config["command_hud_always"] = bool(self.vars["command_hud_always"].get())
        config["pet_click_through"] = bool(self.vars["pet_click_through"].get())
        config["show_landmarks"] = bool(self.vars["show_landmarks"].get())
        for key in (
            "enable_left_click",
            "enable_double_click",
            "enable_right_click",
            "enable_fist_scroll",
            "enable_show_desktop",
        ):
            config[key] = bool(self.vars[key].get())
        for key, variable in self.advanced_vars.items():
            config[key] = variable.get()
        return config

    def _apply_live_value(self, key: str, value: float) -> None:
        worker = self.worker
        if worker and worker.running:
            worker.update_live_settings({key: float(value)})

    def _apply_click_sensitivity(self, value: float) -> None:
        press_delta, velocity_delta = click_sensitivity_to_thresholds(value)
        worker = self.worker
        if worker and worker.running:
            worker.update_live_settings(
                {
                    "press_click_delta": press_delta,
                    "press_velocity_delta": velocity_delta,
                }
            )

    def _apply_fist_scroll_sensitivity(self, value: float) -> None:
        worker = self.worker
        if worker and worker.running:
            worker.set_fist_scroll_sensitivity(value)

    def _apply_live_flag(self, key: str, variable: tk.Variable) -> None:
        if (
            key == "contact_gate"
            and bool(variable.get())
            and not valid_lift_profile(self.config.get("lift_profile"))
        ):
            variable.set(False)
            self._set_status("请先运行个性化校准，再启用抬手重新放置", "warning")
            return
        worker = self.worker
        if worker and worker.running:
            worker.update_live_settings({key: bool(variable.get())})
        if key == "global_hotkeys":
            self._sync_native_hotkeys()

    def save_settings(self, *, silent: bool = False) -> bool:
        try:
            config = self._collect_config()
            save_config(config)
            set_startup(bool(self.vars["startup"].get()))
            self.config = config
            if self.worker and self.worker.running:
                self.worker.update_live_settings(config)
            self._sync_command_hud()
            if not silent:
                self._set_status("设置已保存", "success")
                self._show_saved_feedback()
            else:
                self._settings_dirty = False
                self._refresh_save_buttons("保存设置")
            return True
        except Exception as exc:
            if not silent:
                messagebox.showerror("无法保存设置", str(exc), parent=self.root)
            return False

    def start_tracking(self) -> None:
        if self.worker and self.worker.running:
            return
        if not self.save_settings(silent=True):
            return
        self.events = queue.Queue(maxsize=5)
        self.worker = CameraWorker(self.config, self.events)
        self._set_status("正在启动摄像头…", "warning")
        self.primary_button.configure(text="停止控制")
        self._set_button_palette(self.primary_button, COLORS["danger"], "#24070c")
        self.worker.start()
        self._update_tray_menu()

    def stop_tracking(self) -> None:
        worker = self.worker
        if not worker:
            return
        self._set_status("正在停止…", "warning")
        threading.Thread(target=worker.stop, name="HandPilotStop", daemon=True).start()

    def toggle_tracking(self) -> None:
        if self.worker and self.worker.running:
            self.stop_tracking()
        else:
            self.start_tracking()

    def reset_tracking(self) -> None:
        if self.worker and self.worker.running:
            self.worker.reset_tracking()
            self._set_status("追踪已复位", "success")
        else:
            self._set_status("请先开始控制", "warning")

    def start_adaptive_calibration(self) -> None:
        if self._calibration_window and self._calibration_window.winfo_exists():
            self._calibration_window.lift()
            self._calibration_window.focus_force()
            return
        window = tk.Toplevel(self.root)
        self._calibration_window = window
        window.title("HandPilot 个性化校准")
        window.geometry("680x740")
        window.resizable(False, False)
        window.configure(bg=COLORS["bg"])
        window.transient(self.root)
        window.grab_set()
        self._calibration_started = False
        self._calibration_step_widgets = []
        try:
            window.iconbitmap(resource_path("handpilot.ico"))
        except tk.TclError:
            pass

        header = tk.Frame(window, bg=COLORS["bg"])
        header.pack(fill="x", padx=30, pady=(20, 12))
        header.grid_columnconfigure(0, weight=1)
        title_stack = tk.Frame(header, bg=COLORS["bg"])
        title_stack.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_stack,
            text="个性化校准",
            font=(FONT_UI, 19, "bold"),
            bg=COLORS["bg"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            title_stack,
            text="动作达标后由你确认下一步；全程仅在本机处理。",
            font=(FONT_UI, 9),
            bg=COLORS["bg"],
            fg=COLORS["muted"],
        ).pack(anchor="w", pady=(5, 0))
        tk.Label(
            header,
            text="约 2–3 分钟",
            font=(FONT_UI, 8, "bold"),
            bg=COLORS["accent_soft"],
            fg=COLORS["accent"],
            padx=10,
            pady=5,
        ).grid(row=0, column=1, sticky="ne")

        steps = tk.Frame(window, bg=COLORS["bg"])
        steps.pack(fill="x", padx=30)
        for step_index, (number, title, detail) in enumerate((
            ("01", "保持手掌静止约 3 秒", "采集更完整的自然抖动，生成死区与平滑参数"),
            ("02", "贴桌左右往返两轮", "使用较大幅度，学习横向范围与桌面平面"),
            ("03", "贴桌上下往返两轮", "使用较大幅度，学习斜拍补偿与远近尺寸变化"),
            ("04", "抬起并重新放下三次", "正常抬起、挪动、落桌，学习你的离桌特征"),
        )):
            row = tk.Frame(
                steps,
                bg=COLORS["card"],
                highlightthickness=1,
                highlightbackground=(
                    COLORS["accent_dark"] if step_index == 0 else COLORS["line"]
                ),
            )
            row.pack(fill="x", pady=3)
            number_label = tk.Label(
                row,
                text=number,
                font=(FONT_MONO, 10, "bold"),
                bg=COLORS["card_alt"],
                fg=COLORS["accent"] if step_index == 0 else COLORS["subtle"],
                padx=12,
                pady=8,
            )
            number_label.pack(side="left", fill="y")
            copy = tk.Frame(row, bg=COLORS["card"])
            copy.pack(side="left", fill="both", expand=True, padx=14, pady=5)
            title_label = tk.Label(
                copy,
                text=title,
                font=(FONT_UI, 10, "bold"),
                bg=COLORS["card"],
                fg=COLORS["text"] if step_index == 0 else COLORS["muted"],
            )
            title_label.pack(anchor="w")
            detail_label = tk.Label(
                copy,
                text=detail,
                font=(FONT_UI, 8),
                bg=COLORS["card"],
                fg=COLORS["subtle"],
            )
            detail_label.pack(anchor="w", pady=(2, 0))
            self._calibration_step_widgets.append(
                {
                    "row": row,
                    "number": number_label,
                    "copy": copy,
                    "title": title_label,
                    "detail": detail_label,
                }
            )

        live = tk.Frame(
            window,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["line"],
        )
        live.pack(fill="x", padx=30, pady=(14, 0))
        self._calibration_title_var = tk.StringVar(value="准备开始")
        self._calibration_instruction_var = tk.StringVar(
            value="将手掌放入画面，然后点击“开始第一步”"
        )
        self._calibration_feedback_var = tk.StringVar(
            value="校准不会自动跳步，也不会控制鼠标"
        )
        self._calibration_progress_var = tk.DoubleVar(value=0.0)
        tk.Label(
            live,
            textvariable=self._calibration_title_var,
            font=(FONT_UI, 11, "bold"),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).pack(anchor="w", padx=16, pady=(12, 2))
        tk.Label(
            live,
            textvariable=self._calibration_instruction_var,
            font=(FONT_UI, 9),
            bg=COLORS["panel"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=16)
        ttk.Progressbar(
            live,
            variable=self._calibration_progress_var,
            maximum=100,
            style="HandPilot.Horizontal.TProgressbar",
        ).pack(fill="x", padx=16, pady=(10, 7))
        tk.Label(
            live,
            textvariable=self._calibration_feedback_var,
            font=(FONT_UI, 8),
            bg=COLORS["panel"],
            fg=COLORS["warning"],
            wraplength=520,
            justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 12))

        actions = tk.Frame(window, bg=COLORS["bg"])
        actions.pack(fill="x", padx=30, pady=(14, 16))

        def close_window() -> None:
            self._close_calibration_window(cancel=True)

        def primary_action() -> None:
            if (
                self._calibration_action_button is not None
                and str(self._calibration_action_button.cget("state")) == "disabled"
            ):
                return
            if not self._calibration_started:
                self._calibration_started = True
                if self._calibration_action_button:
                    self._calibration_action_button.configure(
                        text="正在检测动作…",
                        state="disabled",
                    )
                self._begin_adaptive_calibration()
                return
            if self.worker and self.worker.running:
                self._calibration_action_button.configure(
                    text="正在切换…",
                    state="disabled",
                )
                self.worker.advance_adaptive_calibration()

        self._button(
            actions,
            "取消",
            close_window,
            COLORS["card_alt"],
            COLORS["text"],
            width=9,
        ).pack(side="right", padx=(8, 0))
        self._calibration_action_button = self._button(
            actions,
            "开始第一步",
            primary_action,
            COLORS["accent"],
            "#06131d",
            width=12,
        )
        self._calibration_action_button.pack(side="right")
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        window.bind("<Return>", lambda _event: primary_action())
        self.root.after_idle(lambda: self._activate_child(window))

    def _close_calibration_window(self, *, cancel: bool) -> None:
        window = self._calibration_window
        self._pending_calibration = False
        if cancel and self._calibration_started and self.worker:
            self.worker.cancel_adaptive_calibration()
            self._set_status("个性化校准已取消，原配置未改变", "muted")
        self._calibration_window = None
        self._calibration_started = False
        self._calibration_step_widgets = []
        self._calibration_progress_var = None
        self._calibration_title_var = None
        self._calibration_instruction_var = None
        self._calibration_feedback_var = None
        self._calibration_action_button = None
        if window and window.winfo_exists():
            try:
                window.grab_release()
            except tk.TclError:
                pass
            window.destroy()

    def _update_calibration_progress(self, progress: dict) -> None:
        window = self._calibration_window
        if not window or not window.winfo_exists():
            return
        stage = int(progress.get("stage", 0))
        ready = bool(progress.get("ready", False))
        if self._calibration_title_var is not None:
            self._calibration_title_var.set(str(progress.get("title", "校准中")))
        if self._calibration_instruction_var is not None:
            self._calibration_instruction_var.set(
                str(progress.get("instruction", "请按提示完成动作"))
            )
        if self._calibration_feedback_var is not None:
            self._calibration_feedback_var.set(str(progress.get("feedback", "")))
        if self._calibration_progress_var is not None:
            self._calibration_progress_var.set(float(progress.get("progress", 0)))

        for index, widgets in enumerate(self._calibration_step_widgets):
            if index < stage:
                number_fg = title_fg = COLORS["success"]
                border = COLORS["success"]
            elif index == stage:
                number_fg = COLORS["success"] if ready else COLORS["accent"]
                title_fg = COLORS["text"]
                border = COLORS["success"] if ready else COLORS["accent"]
            else:
                number_fg = title_fg = COLORS["subtle"]
                border = COLORS["line"]
            widgets["row"].configure(highlightbackground=border)
            widgets["number"].configure(fg=number_fg)
            widgets["title"].configure(fg=title_fg)

        button = self._calibration_action_button
        if button is not None:
            button.configure(
                text=str(progress.get("action_label", "进入下一步")),
                state="normal" if ready else "disabled",
            )
            if ready:
                self._set_button_palette(button, COLORS["success"], "#061812")
            else:
                self._set_button_palette(button, COLORS["accent"], "#06131d")

    def _begin_adaptive_calibration(self) -> None:
        self._pending_calibration = True
        if self.worker and self.worker.running:
            self.worker.start_adaptive_calibration()
            self._pending_calibration = False
        else:
            self.start_tracking()
        self._set_status("个性化校准准备中", "warning")

    def save_diagnostic_trace(self) -> None:
        if self.worker and self.worker.running:
            self.worker.save_diagnostic_trace()
            self._set_status("正在保存诊断轨迹", "warning")
        else:
            self._set_status("请先开始控制再保存轨迹", "warning")

    def toggle_desktop(self) -> None:
        if os.name != "nt":
            self._set_status("桌面切换仅支持 Windows", "warning")
            return
        try:
            if self._desktop_mouse is None:
                self._desktop_mouse = WinMouse()
            self._desktop_mouse.show_desktop()
            self._set_status("桌面已切换；再次使用可返回", "success")
        except Exception as exc:
            self._set_status(f"桌面切换失败：{exc}", "danger")

    def _queue_desktop_hotkey(self) -> None:
        try:
            self._desktop_hotkey_events.put_nowait(True)
        except queue.Full:
            pass

    def _queue_tracking_hotkey(self) -> None:
        try:
            self._tracking_hotkey_events.put_nowait(True)
        except queue.Full:
            pass

    def _sync_native_hotkeys(self) -> None:
        enabled = (
            self._enable_native_hotkeys
            and bool(self.advanced_vars["global_hotkeys"].get())
        )
        if enabled:
            self._desktop_hotkey.start()
            self._tracking_hotkey.start()
        else:
            self._desktop_hotkey.stop()
            self._tracking_hotkey.stop()

    def _poll_global_hotkeys(self) -> None:
        enabled = bool(self.advanced_vars["global_hotkeys"].get())
        if os.name != "nt" or not enabled:
            self._hotkey_pause_down = False
            self._hotkey_trace_down = False
            self._hotkey_desktop_down = False
            return
        try:
            while self._desktop_hotkey_events.get_nowait():
                self.toggle_desktop()
        except queue.Empty:
            pass
        try:
            while self._tracking_hotkey_events.get_nowait():
                self.toggle_tracking()
        except queue.Empty:
            pass
        user32 = ctypes.windll.user32

        def key_active(virtual_key: int) -> bool:
            # The high bit means the key is currently held; the low bit keeps
            # very quick presses from being lost between 40 ms UI polls.
            return bool(user32.GetAsyncKeyState(virtual_key) & 0x8001)

        control = key_active(0x11)
        alt = key_active(0x12)
        space = False if self._tracking_hotkey.registered else key_active(0x20)
        key_d = False if self._desktop_hotkey.registered else key_active(0x44)
        pause_down = control and alt and space
        trace_down = key_active(0x77)
        desktop_down = control and alt and key_d
        if pause_down and not self._hotkey_pause_down:
            self.toggle_tracking()
        if trace_down and not self._hotkey_trace_down:
            self.save_diagnostic_trace()
        if desktop_down and not self._hotkey_desktop_down:
            self.toggle_desktop()
        self._hotkey_pause_down = pause_down
        self._hotkey_trace_down = trace_down
        self._hotkey_desktop_down = desktop_down

    def _poll_events(self) -> None:
        if self._quitting:
            return
        self._poll_global_hotkeys()
        last_frame_event = None
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "frame":
                    last_frame_event = event
                else:
                    self._handle_event(event)
        except queue.Empty:
            pass
        if last_frame_event:
            _, frame, status, fps = last_frame_event
            self._render_frame(frame)
            self._set_status(status, "success")
            self.fps_var.set(fps)
        self.root.after(40, self._poll_events)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "started":
            camera = event[1]
            self.camera_var.set(f"摄像头 {camera}")
            self._set_status("控制已开启", "success")
            self._set_tracking_actions_enabled(True)
            self.active_gesture_var.set("正在识别")
            self.gesture_detail_var.set("保持手掌贴近桌面")
            if self._pending_calibration and self.worker:
                self.worker.start_adaptive_calibration()
                self._pending_calibration = False
                self._set_status("个性化校准第一步：等待动作达标", "warning")
        elif kind == "error":
            message = event[1]
            self._pending_calibration = False
            if self._calibration_window:
                self._close_calibration_window(cancel=False)
            self._set_status("启动失败", "danger")
            self.primary_button.configure(text="开始控制")
            self._set_button_palette(self.primary_button, COLORS["accent"], "#06131d")
            self._set_tracking_actions_enabled(False)
            self._show_idle_preview()
            if not self._quitting:
                messagebox.showerror("HandPilot 无法启动", message, parent=self.root)
        elif kind == "stopped":
            self._pending_calibration = False
            if self._calibration_window and self._calibration_started:
                self._close_calibration_window(cancel=False)
            self.worker = None
            self.fps_var.set("FPS --")
            self.camera_var.set(f"摄像头 {self.vars['camera'].get()}")
            self._set_status("控制已停止", "muted")
            self.primary_button.configure(text="开始控制")
            self._set_button_palette(self.primary_button, COLORS["accent"], "#06131d")
            self._set_tracking_actions_enabled(False)
            self.preview_label.configure(image="", text="")
            self._show_idle_preview()
            self.active_gesture_var.set("等待手势")
            self.gesture_detail_var.set("点击开始控制重新启用")
            self._last_gesture_kind = None
            self.photo = None
            self._update_tray_menu()
        elif kind == "calibration_progress":
            progress = event[1]
            self._update_calibration_progress(progress)
            if bool(progress.get("ready", False)):
                self._set_status(
                    f"{progress.get('title', '当前步骤')}已达标，请确认下一步",
                    "success",
                )
            else:
                self._set_status(str(progress.get("feedback", "正在校准")), "warning")
        elif kind == "calibration_waiting":
            self._set_status(str(event[1]), "warning")
        elif kind == "calibration_cancelled":
            self._set_status("个性化校准已取消，原配置未改变", "muted")
        elif kind == "calibration_complete":
            result = event[1]
            self._close_calibration_window(cancel=False)
            self.vars["smoothing"].set(float(result["smoothing"]))
            self.advanced_vars["deadzone"].set(float(result["deadzone"]))
            self.advanced_vars["y_gain"].set(float(result["y_gain"]))
            lift_ready = bool(result.get("lift_ready", False))
            self.config["lift_profile"] = result.get("lift_profile", {})
            self.advanced_vars["contact_gate"].set(lift_ready)
            self.save_settings(silent=True)
            if lift_ready:
                self._set_status("个性化校准完成；抬手重新放置已启用", "success")
            else:
                self._set_status("移动参数已保存；抬手阶段不清晰，请重新校准", "warning")
            self._show_calibration_result(result)
        elif kind == "trace_saved":
            path = event[1]
            self._set_status("诊断轨迹已保存（不含摄像头画面）", "success")
            if self.tray:
                try:
                    self.tray.notify(f"诊断轨迹已保存到：\n{path}", DISPLAY_NAME)
                except Exception:
                    pass
        elif kind == "trace_error":
            self._set_status(f"无法保存轨迹：{event[1]}", "danger")
        elif kind == "inference_width":
            self._set_status(f"已自动调整识别宽度为 {event[1]}px", "warning")

    def _render_frame(self, frame) -> None:
        try:
            import cv2

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = Image.fromarray(rgb)
            width = max(self.preview_stage.winfo_width(), 640)
            height = max(self.preview_stage.winfo_height(), 360)
            image.thumbnail((width, height), Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (width, height), (5, 10, 18))
            canvas.paste(image, ((width - image.width) // 2, (height - image.height) // 2))
            self.photo = ImageTk.PhotoImage(canvas)
            self.preview_label.configure(image=self.photo, text="")
            self._show_live_preview()
        except Exception:
            pass

    def _set_status(self, text: str, tone: str) -> None:
        self.status_var.set(f"● {text}")
        palette = {
            "success": (COLORS["success"], COLORS["success_soft"]),
            "warning": (COLORS["warning"], "#30240f"),
            "danger": (COLORS["danger"], COLORS["danger_soft"]),
            "muted": (COLORS["muted"], COLORS["accent_soft"]),
        }
        fg, bg = palette.get(tone, palette["muted"])
        self.status_pill.configure(fg=fg, bg=bg)
        gesture = self._gesture_from_status(text)
        if gesture is not None:
            self._set_active_gesture(*gesture)
        command = self._command_from_status(text)
        if command is not None and self.command_hud is not None:
            self.command_hud.push(*command)

    def _show_calibration_result(self, result: dict) -> None:
        window = tk.Toplevel(self.root)
        window.title("HandPilot 校准完成")
        window.geometry("560x480")
        window.resizable(False, False)
        window.configure(bg=COLORS["bg"])
        window.transient(self.root)
        window.grab_set()
        try:
            window.iconbitmap(resource_path("handpilot.ico"))
        except tk.TclError:
            pass

        tk.Label(
            window,
            text="校准完成",
            font=(FONT_UI, 18, "bold"),
            bg=COLORS["bg"],
            fg=COLORS["success"],
        ).pack(anchor="w", padx=28, pady=(26, 4))
        tk.Label(
            window,
            text="个人移动参数与当前机位的桌面模型已即时保存。",
            font=(FONT_UI, 9),
            bg=COLORS["bg"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=28, pady=(0, 18))

        metrics = tk.Frame(window, bg=COLORS["bg"])
        metrics.pack(fill="x", padx=28)
        for column, (label, value) in enumerate(
            (
                ("平滑程度", f"{result['smoothing']:.3f}"),
                ("移动死区", f"{result['deadzone']:.2f}"),
                ("垂直补偿", f"{result['y_gain']:.2f}×"),
            )
        ):
            metrics.grid_columnconfigure(column, weight=1)
            card = tk.Frame(
                metrics,
                bg=COLORS["card"],
                highlightthickness=1,
                highlightbackground=COLORS["line"],
            )
            card.grid(
                row=0,
                column=column,
                sticky="ew",
                padx=(0 if column == 0 else 5, 0 if column == 2 else 5),
            )
            tk.Label(
                card,
                text=value,
                font=(FONT_MONO, 14, "bold"),
                bg=COLORS["card"],
                fg=COLORS["accent"],
            ).pack(pady=(16, 4))
            tk.Label(
                card,
                text=label,
                font=(FONT_UI, 8),
                bg=COLORS["card"],
                fg=COLORS["muted"],
            ).pack(pady=(0, 16))

        confidence = float(result["confidence"])
        lift_ready = bool(result.get("lift_ready", False))
        lift_box = tk.Frame(window, bg=COLORS["card_alt"])
        lift_box.pack(fill="x", padx=28, pady=(18, 0))
        tk.Label(
            lift_box,
            text="抬手重新放置",
            font=(FONT_UI, 9, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["text"],
        ).pack(side="left", padx=14, pady=12)
        tk.Label(
            lift_box,
            text="已启用" if lift_ready else "未启用 · 请重做抬手阶段",
            font=(FONT_UI, 9, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["success"] if lift_ready else COLORS["warning"],
        ).pack(side="right", padx=14, pady=12)

        confidence_box = tk.Frame(window, bg=COLORS["card_alt"])
        confidence_box.pack(fill="x", padx=28, pady=(8, 18))
        tk.Label(
            confidence_box,
            text="校准可信度",
            font=(FONT_UI, 9, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["text"],
        ).pack(side="left", padx=14, pady=12)
        tk.Label(
            confidence_box,
            text=f"{confidence:.0%}",
            font=(FONT_MONO, 11, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["success"] if confidence >= 0.75 else COLORS["warning"],
        ).pack(side="right", padx=14, pady=12)

        self._button(
            window,
            "完成",
            window.destroy,
            COLORS["accent"],
            "#06131d",
            width=12,
        ).pack(side="right", padx=28, pady=(0, 24))
        window.bind("<Escape>", lambda _event: window.destroy())
        window.bind("<Return>", lambda _event: window.destroy())
        self.root.after_idle(lambda: self._activate_child(window))

    def show_advanced(self) -> None:
        if self._advanced_window and self._advanced_window.winfo_exists():
            self._advanced_window.deiconify()
            self._advanced_window.lift()
            self._advanced_window.focus_force()
            return

        gesture_keys = (
            "enable_left_click",
            "enable_double_click",
            "enable_right_click",
            "enable_fist_scroll",
            "enable_show_desktop",
        )
        advanced_snapshot = {
            key: variable.get() for key, variable in self.advanced_vars.items()
        }
        gesture_snapshot = {key: self.vars[key].get() for key in gesture_keys}
        dirty_snapshot = self._settings_dirty

        window = tk.Toplevel(self.root)
        self._advanced_window = window
        window.title("HandPilot 高级设置")
        window.geometry("780x680")
        window.minsize(700, 600)
        window.resizable(True, True)
        window.configure(bg=COLORS["bg"])
        window.transient(self.root)
        window.grab_set()
        try:
            window.iconbitmap(resource_path("handpilot.ico"))
        except tk.TclError:
            pass

        header = tk.Frame(window, bg=COLORS["bg"])
        header.pack(fill="x", padx=28, pady=(22, 14))
        tk.Label(
            header,
            text="高级设置",
            font=(FONT_UI, 18, "bold"),
            bg=COLORS["bg"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            header,
            text="按使用习惯开启动作，再精细调整识别参数。修改会即时预览。",
            font=(FONT_UI, 9),
            bg=COLORS["bg"],
            fg=COLORS["muted"],
        ).pack(anchor="w", pady=(4, 0))

        notebook = ttk.Notebook(window, style="HandPilot.TNotebook")
        behavior_tab = tk.Frame(notebook, bg=COLORS["bg"])
        tuning_tab = tk.Frame(notebook, bg=COLORS["bg"])
        notebook.add(behavior_tab, text="手势与行为")
        notebook.add(tuning_tab, text="识别参数")

        behavior_tab.grid_columnconfigure(0, weight=1)
        behavior_tab.grid_columnconfigure(1, weight=1)
        behavior_tab.grid_rowconfigure(0, weight=1)

        gesture_card = self._settings_card(
            behavior_tab,
            "启用的手势",
            "关闭不常用动作，可以降低误触概率。",
        )
        gesture_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=4)
        for label, key in (
            ("食指单击 · 左键", "enable_left_click"),
            ("食指快速连按 · 双击", "enable_double_click"),
            ("食指与中指 · 右键", "enable_right_click"),
            ("握拳上下移动 · 滚轮", "enable_fist_scroll"),
            ("握拳左右横滑 · 桌面/窗口", "enable_show_desktop"),
        ):
            self._check(
                gesture_card,
                label,
                self.vars[key],
                command=lambda item=key: self._apply_live_flag(
                    item,
                    self.vars[item],
                ),
            )

        behavior_card = self._settings_card(
            behavior_tab,
            "识别行为",
            "这些开关会立即影响正在运行的控制。",
        )
        behavior_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=4)
        for label, key in (
            ("抬手重新放置（需个性化校准）", "contact_gate"),
            ("反转垂直移动方向", "invert_y"),
            ("自动降低延迟", "adaptive_inference"),
            ("启用全局快捷键（Ctrl+Alt+Space）", "global_hotkeys"),
        ):
            self._check(
                behavior_card,
                label,
                self.advanced_vars[key],
                command=lambda item=key: self._apply_live_flag(
                    item,
                    self.advanced_vars[item],
                ),
            )
        shortcut = tk.Label(
            behavior_card,
            text=(
                "快捷键\n"
                "Ctrl+Alt+Space  开始 / 停止\n"
                "Ctrl+Alt+D      桌面 / 返回\n"
                "Ctrl+S  保存   ·   Ctrl+,  设置"
            ),
            justify="left",
            font=(FONT_MONO, 8),
            bg=COLORS["card_alt"],
            fg=COLORS["muted"],
            padx=12,
            pady=10,
        )
        shortcut.pack(fill="x", pady=(14, 0))

        tuning_tab.grid_columnconfigure(0, weight=1)
        tuning_tab.grid_columnconfigure(1, weight=1)
        tuning_tab.grid_rowconfigure(0, weight=1)
        self._parameter_group(
            tuning_tab,
            "移动与视角",
            (
                ("垂直视角补偿", "y_gain"),
                ("远近透视补偿", "perspective_strength"),
                ("远端最大补偿", "perspective_max_gain"),
                ("移动死区", "deadzone"),
                ("单帧最大移动", "max_step"),
            ),
        ).grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=4)
        self._parameter_group(
            tuning_tab,
            "速度与动作",
            (
                ("加速度增益", "accel_gain"),
                ("最大加速倍率", "accel_max_multiplier"),
                ("右键组合时间窗", "right_combo_window"),
                ("食指连按时间窗", "index_double_click_window"),
                ("握拳横移触发距离", "desktop_swipe_distance_px"),
                ("滚轮每次步数", "scroll_steps"),
            ),
        ).grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=4)

        actions = tk.Frame(
            window,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["line_soft"],
        )
        actions.pack(fill="x", side="bottom")
        action_inner = tk.Frame(actions, bg=COLORS["panel"])
        action_inner.pack(fill="x", padx=26, pady=14)
        notebook.pack(fill="both", expand=True, padx=26, pady=(0, 12))

        def restore_defaults() -> None:
            for key, variable in self.advanced_vars.items():
                variable.set(DEFAULT_CONFIG[key])
            for key in (
                "enable_left_click",
                "enable_double_click",
                "enable_right_click",
                "enable_fist_scroll",
                "enable_show_desktop",
            ):
                self.vars[key].set(DEFAULT_CONFIG[key])
            if self.worker and self.worker.running:
                values = {
                    key: variable.get()
                    for key, variable in self.advanced_vars.items()
                }
                values.update(
                    {
                        key: self.vars[key].get()
                        for key in (
                            "enable_left_click",
                            "enable_double_click",
                            "enable_right_click",
                            "enable_fist_scroll",
                            "enable_show_desktop",
                        )
                    }
                )
                self.worker.update_live_settings(values)

        def close_window() -> None:
            self._advanced_window = None
            window.destroy()

        def cancel_changes() -> None:
            for key, value in advanced_snapshot.items():
                self.advanced_vars[key].set(value)
            for key, value in gesture_snapshot.items():
                self.vars[key].set(value)
            if self.worker and self.worker.running:
                values = advanced_snapshot.copy()
                values.update(gesture_snapshot)
                self.worker.update_live_settings(values)
            self._settings_dirty = dirty_snapshot
            self._refresh_save_buttons(
                "保存更改" if dirty_snapshot else "保存设置"
            )
            close_window()

        def apply_changes() -> None:
            if self.save_settings(silent=True):
                self._set_status("高级设置已保存", "success")
                self._show_saved_feedback()
                close_window()

        self._button(
            action_inner,
            "恢复推荐值",
            restore_defaults,
            COLORS["card_alt"],
            COLORS["text"],
            width=12,
        ).pack(side="left")
        self._button(
            action_inner,
            "数据目录",
            self.open_data_folder,
            COLORS["card_alt"],
            COLORS["text"],
            width=9,
        ).pack(side="left", padx=(8, 0))
        self._button(
            action_inner,
            "应用并保存",
            apply_changes,
            COLORS["accent"],
            "#06131d",
            width=12,
        ).pack(side="right")
        self._button(
            action_inner,
            "取消",
            cancel_changes,
            COLORS["card_alt"],
            COLORS["text"],
            width=8,
        ).pack(side="right", padx=(0, 8))

        window.protocol("WM_DELETE_WINDOW", cancel_changes)
        window.bind("<Escape>", lambda _event: cancel_changes())
        window.bind("<Control-s>", lambda _event: apply_changes())
        self.root.after_idle(lambda: self._activate_child(window))

    def _settings_card(
        self,
        parent: tk.Widget,
        title: str,
        description: str,
    ) -> tk.Frame:
        card = tk.Frame(
            parent,
            bg=COLORS["card"],
            highlightthickness=1,
            highlightbackground=COLORS["line_soft"],
        )
        tk.Frame(card, bg=COLORS["accent_dark"], height=3).pack(fill="x")
        tk.Label(
            card,
            text=title,
            font=(FONT_UI, 11, "bold"),
            bg=COLORS["card"],
            fg=COLORS["text"],
        ).pack(anchor="w", padx=18, pady=(14, 3))
        tk.Label(
            card,
            text=description,
            wraplength=250,
            justify="left",
            font=(FONT_UI, 8),
            bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=18, pady=(0, 12))
        return card

    def _parameter_group(
        self,
        parent: tk.Widget,
        title: str,
        fields: tuple[tuple[str, str], ...],
    ) -> tk.Frame:
        card = tk.Frame(
            parent,
            bg=COLORS["card"],
            highlightthickness=1,
            highlightbackground=COLORS["line_soft"],
        )
        card.grid_columnconfigure(0, weight=1)
        tk.Frame(card, bg=COLORS["accent_dark"], height=3).grid(
            row=0,
            column=0,
            columnspan=2,
            sticky="ew",
        )
        tk.Label(
            card,
            text=title,
            font=(FONT_UI, 11, "bold"),
            bg=COLORS["card"],
            fg=COLORS["text"],
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=18, pady=(14, 10))
        for row, (label, key) in enumerate(fields, start=1):
            tk.Label(
                card,
                text=label,
                font=(FONT_UI, 9),
                bg=COLORS["card"],
                fg=COLORS["text"],
            ).grid(row=row + 1, column=0, sticky="w", padx=(18, 8), pady=8)
            entry = tk.Entry(
                card,
                textvariable=self.advanced_vars[key],
                width=12,
                justify="center",
                bg=COLORS["card_alt"],
                fg=COLORS["text"],
                insertbackground=COLORS["text"],
                relief="flat",
                bd=0,
                font=(FONT_MONO, 9),
                takefocus=True,
                highlightthickness=2,
                highlightbackground=COLORS["card_alt"],
                highlightcolor=COLORS["focus"],
            )
            entry.grid(row=row + 1, column=1, sticky="e", padx=(8, 18), pady=7, ipady=6)
        return card

    def open_data_folder(self) -> None:
        path = str(local_data_dir())
        if os.name == "nt":
            os.startfile(path)
        else:
            subprocess.Popen(["xdg-open", path])

    def _start_tray(self) -> None:
        if self._no_tray or pystray is None or self.tray is not None:
            return
        try:
            image = Image.open(resource_path("handpilot.png")).convert("RGBA")
            menu = pystray.Menu(
                pystray.MenuItem("打开 HandPilot", self._tray_show, default=True),
                pystray.MenuItem("开始 / 停止控制", self._tray_toggle),
                pystray.MenuItem("显示桌面 / 返回窗口", self._tray_desktop),
                pystray.MenuItem("显示 / 隐藏指令悬浮窗", self._tray_hud),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("退出", self._tray_quit),
            )
            self.tray = pystray.Icon(APP_NAME, image, DISPLAY_NAME, menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None

    def _update_tray_menu(self) -> None:
        if self.tray:
            try:
                self.tray.update_menu()
            except Exception:
                pass

    def _tray_show(self, _icon=None, _item=None) -> None:
        self.root.after(0, self.show_window)

    def _tray_toggle(self, _icon=None, _item=None) -> None:
        self.root.after(0, self.toggle_tracking)

    def _tray_desktop(self, _icon=None, _item=None) -> None:
        self.root.after(0, self.toggle_desktop)

    def _tray_hud(self, _icon=None, _item=None) -> None:
        self.root.after(0, self.toggle_command_hud)

    def _tray_quit(self, _icon=None, _item=None) -> None:
        self.root.after(0, self.quit)

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.root.after(40, self._sync_command_hud)

    def toggle_command_hud(self) -> None:
        visible = bool(
            self.command_hud
            and str(self.command_hud.window.state()) != "withdrawn"
        )
        enabled = not visible
        self.vars["command_hud_enabled"].set(enabled)
        if enabled and str(self.root.state()) == "normal":
            self.vars["command_hud_always"].set(True)
        self.save_settings(silent=True)
        self._sync_command_hud()

    def on_close(self) -> None:
        if bool(self.vars["minimize_to_tray"].get()) and self.tray is not None:
            self.root.withdraw()
            self.root.after(40, self._sync_command_hud)
            if not self._tray_notice_shown:
                self._tray_notice_shown = True
                try:
                    self.tray.notify("HandPilot 已进入托盘，手势控制会继续运行。", DISPLAY_NAME)
                except Exception:
                    pass
        else:
            self.quit()

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        if not self._ui_smoke_output:
            self.save_settings(silent=True)
        if self.worker:
            self.worker.stop(timeout=1.5)
        self._desktop_hotkey.stop()
        self._tracking_hotkey.stop()
        if self.command_hud:
            self.command_hud.destroy()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def _prepare_ui_smoke(self) -> None:
        output = self._ui_smoke_output
        if not output:
            return
        self.root.deiconify()
        if self._ui_smoke_compact:
            self.root.geometry("820x620+20+20")
        else:
            self.root.geometry("1280x820+20+20")
        self.root.update_idletasks()
        self.root.update()
        if self._ui_smoke_page == "quick":
            self.show_quick_settings()
        elif self._ui_smoke_page == "settings" and self._settings_canvas:
            self._settings_canvas.update_idletasks()
            scroll_region = self._settings_canvas.bbox("all")
            anchor = self._pet_settings_anchor
            if scroll_region and anchor is not None:
                target_y = max(0, anchor.winfo_y() - 58)
                content_height = max(1, scroll_region[3] - scroll_region[1])
                self._settings_canvas.yview_moveto(target_y / content_height)
        elif self._ui_smoke_page == "advanced":
            self.show_advanced()
        elif self._ui_smoke_page == "calibration":
            self.start_adaptive_calibration()
        elif self._ui_smoke_page == "hud":
            self.vars["command_hud_enabled"].set(True)
            self.vars["command_hud_always"].set(True)
            self._set_status("握拳左滑：显示桌面", "success")
            self._sync_command_hud()
        self.root.after(350, lambda: self._capture_ui(output))

    def _capture_ui(self, output: str) -> None:
        try:
            target: tk.Misc = self.root
            if self._ui_smoke_page == "quick" and self._quick_window:
                target = self._quick_window
            elif self._ui_smoke_page == "advanced" and self._advanced_window:
                target = self._advanced_window
            elif self._ui_smoke_page == "calibration" and self._calibration_window:
                target = self._calibration_window
            elif self._ui_smoke_page == "hud" and self.command_hud:
                target = self.command_hud.window
            target.attributes("-topmost", True)
            target.lift()
            target.focus_force()
            target.update_idletasks()
            target.update()
            time.sleep(0.15)
            x = target.winfo_rootx()
            y = target.winfo_rooty()
            width = target.winfo_width()
            height = target.winfo_height()
            ImageGrab.grab(bbox=(x, y, x + width, y + height)).save(output)
        finally:
            try:
                target.attributes("-topmost", False)
            except (tk.TclError, UnboundLocalError):
                pass
            self.root.after(150, self.quit)


def run_self_test(output: str | None) -> int:
    from handpilot_engine import cv2, mp

    result = {
        "app": DISPLAY_NAME,
        "version": VERSION,
        "python": sys.version.split()[0],
        "frozen": bool(getattr(sys, "frozen", False)),
        "opencv": getattr(cv2, "__version__", "unknown"),
        "mediapipe": getattr(mp, "__version__", "unknown"),
        "model_exists": Path(resource_path("hand_landmarker.task")).exists(),
        "icon_exists": Path(resource_path("handpilot.ico")).exists(),
        "pet_manifest_exists": Path(
            resource_path("mobi_pet_assets/animation-manifest.json")
        ).exists(),
        "pet_spritesheet_exists": Path(
            resource_path("mobi_pet_assets/mobi-spritesheet.webp")
        ).exists(),
        "config_path": str(config_path()),
        "log_path": str(log_path()),
        "defaults_valid": (
            DEFAULT_CONFIG["deadzone"] > 0
            and 0.5 <= DEFAULT_CONFIG["y_gain"] <= 3.0
            and 0.0 <= DEFAULT_CONFIG["perspective_strength"] <= 3.0
            and 1.0 <= DEFAULT_CONFIG["perspective_max_gain"] <= 4.0
            and DEFAULT_CONFIG["scroll_steps"] >= 1
            and 1.0 <= DEFAULT_CONFIG["fist_scroll_sensitivity"] <= 10.0
            and 0.0 <= DEFAULT_CONFIG["rotation_sensitivity"] <= 10.0
            and 45.0 <= DEFAULT_CONFIG["desktop_swipe_distance_px"] <= 160.0
            and isinstance(DEFAULT_CONFIG["command_hud_enabled"], bool)
            and isinstance(DEFAULT_CONFIG["command_hud_always"], bool)
            and isinstance(DEFAULT_CONFIG["pet_click_through"], bool)
            and isinstance(DEFAULT_CONFIG["lift_profile"], dict)
            and DEFAULT_CONFIG["tuning_profile"] >= 15
            and 0 < DEFAULT_CONFIG["smoothing"] < 1
            and DEFAULT_CONFIG["press_release_delta"] < DEFAULT_CONFIG["press_click_delta"]
            and 0.10 <= DEFAULT_CONFIG["index_retrigger_cooldown"] <= 0.30
            and 0.22 <= DEFAULT_CONFIG["index_double_click_window"] <= 0.65
        ),
        "status": "ok",
    }
    if (
        not result["model_exists"]
        or not result["icon_exists"]
        or not result["pet_manifest_exists"]
        or not result["pet_spritesheet_exists"]
        or not result["defaults_valid"]
    ):
        result["status"] = "failed"
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if output:
        Path(output).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0 if result["status"] == "ok" else 2


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=DISPLAY_NAME)
    parser.add_argument("--minimized", action="store_true")
    parser.add_argument("--no-autostart", action="store_true")
    parser.add_argument("--no-tray", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--self-test-output")
    parser.add_argument("--ui-smoke-output")
    parser.add_argument("--ui-smoke-compact", action="store_true")
    parser.add_argument(
        "--ui-smoke-page",
        choices=("main", "settings", "quick", "advanced", "calibration", "hud"),
        default="main",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.self_test:
        return run_self_test(args.self_test_output)

    instance = SingleInstance()
    if instance.already_running:
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(
                None,
                "HandPilot 已经在运行，请检查任务栏托盘。",
                DISPLAY_NAME,
                0x40,
            )
        return 0

    enable_dpi_awareness()
    root = tk.Tk()
    HandPilotApp(
        root,
        minimized=args.minimized,
        no_autostart=args.no_autostart,
        no_tray=args.no_tray,
        ui_smoke_output=args.ui_smoke_output,
        ui_smoke_compact=args.ui_smoke_compact,
        ui_smoke_page=args.ui_smoke_page,
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
