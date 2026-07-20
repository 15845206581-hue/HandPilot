from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from tkinter import messagebox
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageGrab, ImageTk

from camera_worker import CameraWorker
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
    "bg": "#0b1322",
    "panel": "#111d30",
    "card": "#17243a",
    "card_alt": "#1c2c46",
    "accent": "#45c7ff",
    "accent_dark": "#147ca6",
    "success": "#38d6a0",
    "warning": "#ffbd5a",
    "danger": "#ff6b78",
    "text": "#f3f7ff",
    "muted": "#93a4bd",
    "line": "#263a58",
}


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


class HandPilotApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        minimized: bool = False,
        no_autostart: bool = False,
        no_tray: bool = False,
        ui_smoke_output: str | None = None,
    ) -> None:
        self.root = root
        self.config = load_config()
        self.events: queue.Queue = queue.Queue(maxsize=5)
        self.worker: CameraWorker | None = None
        self.tray = None
        self.photo: ImageTk.PhotoImage | None = None
        self.last_frame = None
        self._quitting = False
        self._tray_notice_shown = False
        self._no_tray = no_tray
        self._ui_smoke_output = ui_smoke_output

        self.root.title(f"{DISPLAY_NAME}  v{VERSION}")
        self.root.geometry("1120x780")
        self.root.minsize(1000, 650)
        self.root.configure(bg=COLORS["bg"])
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        try:
            self.root.iconbitmap(resource_path("handpilot.ico"))
        except tk.TclError:
            pass

        self.vars: dict[str, tk.Variable] = {
            "camera": tk.IntVar(value=int(self.config["camera"])),
            "sensitivity": tk.DoubleVar(value=float(self.config["sensitivity"])),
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
            "scroll_steps": tk.IntVar(value=int(self.config["scroll_steps"])),
            "contact_gate": tk.BooleanVar(value=bool(self.config["contact_gate"])),
            "invert_y": tk.BooleanVar(value=bool(self.config["invert_y"])),
        }

        self.status_var = tk.StringVar(value="尚未启动")
        self.fps_var = tk.StringVar(value="FPS --")
        self.camera_var = tk.StringVar(value=f"摄像头 {self.config['camera']}")

        self._configure_styles()
        self._build_ui()
        self.root.after(40, self._poll_events)
        self.root.after(250, self._start_tray)

        should_minimize = minimized or bool(self.config.get("start_minimized", False))
        if should_minimize:
            self.root.withdraw()

        if ui_smoke_output:
            self.root.after(900, lambda: self._capture_ui(ui_smoke_output))
        elif bool(self.config["auto_start_tracking"]) and not no_autostart:
            self.root.after(650, self.start_tracking)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            "HandPilot.Horizontal.TScale",
            background=COLORS["card"],
            troughcolor=COLORS["line"],
            sliderlength=20,
        )
        style.configure(
            "HandPilot.TSpinbox",
            fieldbackground=COLORS["card_alt"],
            background=COLORS["card_alt"],
            foreground=COLORS["text"],
            bordercolor=COLORS["line"],
            arrowsize=15,
        )
        style.map(
            "HandPilot.TSpinbox",
            fieldbackground=[("readonly", COLORS["card_alt"])],
            foreground=[("readonly", COLORS["text"])],
        )

    def _build_ui(self) -> None:
        self.root.grid_rowconfigure(1, weight=1)
        self.root.grid_columnconfigure(0, weight=1)

        header = tk.Frame(self.root, bg=COLORS["panel"], height=82)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.grid_columnconfigure(1, weight=1)

        try:
            icon_image = Image.open(resource_path("handpilot.png")).resize((48, 48))
            self.header_icon = ImageTk.PhotoImage(icon_image)
            tk.Label(header, image=self.header_icon, bg=COLORS["panel"]).grid(
                row=0, column=0, padx=(24, 14), pady=14
            )
        except Exception:
            tk.Label(
                header,
                text="✋",
                font=("Segoe UI Emoji", 26),
                bg=COLORS["panel"],
                fg=COLORS["accent"],
            ).grid(row=0, column=0, padx=(24, 14), pady=14)

        title_box = tk.Frame(header, bg=COLORS["panel"])
        title_box.grid(row=0, column=1, sticky="w")
        tk.Label(
            title_box,
            text="HandPilot",
            font=("Segoe UI Variable Display Semibold", 18),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            title_box,
            text="桌面手势鼠标 · 用手掌移动，用指尖点击与滚动",
            font=("Microsoft YaHei UI", 8),
            bg=COLORS["panel"],
            fg=COLORS["muted"],
        ).pack(anchor="w", pady=(2, 0))

        self.status_pill = tk.Label(
            header,
            textvariable=self.status_var,
            font=("Microsoft YaHei UI", 9, "bold"),
            bg=COLORS["card_alt"],
            fg=COLORS["muted"],
            padx=16,
            pady=7,
        )
        self.status_pill.grid(row=0, column=2, padx=(12, 10))

        self.primary_button = self._button(
            header,
            "开始控制",
            self.toggle_tracking,
            COLORS["accent"],
            "#06131d",
            width=12,
        )
        self.primary_button.grid(row=0, column=3, padx=(4, 24), pady=17)

        body = tk.Frame(self.root, bg=COLORS["bg"])
        body.grid(row=1, column=0, sticky="nsew", padx=20, pady=18)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)

        sidebar = tk.Frame(body, bg=COLORS["card"], width=285)
        sidebar.grid(row=0, column=0, sticky="nsw", padx=(0, 16))
        sidebar.grid_propagate(False)
        self._build_sidebar(sidebar)

        right = tk.Frame(body, bg=COLORS["bg"])
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)
        self._build_preview(right)

    def _build_sidebar(self, parent: tk.Frame) -> None:
        content = tk.Frame(parent, bg=COLORS["card"])
        content.pack(fill="both", expand=True, padx=18, pady=18)

        tk.Label(
            content,
            text="快速设置",
            font=("Microsoft YaHei UI", 13, "bold"),
            bg=COLORS["card"],
            fg=COLORS["text"],
        ).pack(anchor="w")
        tk.Label(
            content,
            text="滚轮灵敏度运行中即时生效；点击“保存设置”后永久保留。",
            wraplength=245,
            justify="left",
            font=("Microsoft YaHei UI", 8),
            bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(anchor="w", pady=(4, 14))

        camera_row = tk.Frame(content, bg=COLORS["card"])
        camera_row.pack(fill="x", pady=(0, 12))
        tk.Label(
            camera_row,
            text="摄像头编号",
            font=("Microsoft YaHei UI", 9),
            bg=COLORS["card"],
            fg=COLORS["text"],
        ).pack(side="left")
        camera_spin = ttk.Spinbox(
            camera_row,
            from_=0,
            to=9,
            width=5,
            textvariable=self.vars["camera"],
            style="HandPilot.TSpinbox",
            justify="center",
        )
        camera_spin.pack(side="right")

        self._slider(
            content,
            "移动速度",
            self.vars["sensitivity"],
            1.0,
            10.0,
            "{:.1f}",
        )
        self._slider(
            content,
            "平滑程度",
            self.vars["smoothing"],
            0.0,
            0.90,
            "{:.2f}",
        )
        self._slider(
            content,
            "点击灵敏度",
            self.vars["click_sensitivity"],
            1.0,
            10.0,
            "{:.1f}",
        )
        self._slider(
            content,
            "握拳滚轮灵敏度",
            self.vars["fist_scroll_sensitivity"],
            1.0,
            10.0,
            "{:.1f}",
            on_change=self._apply_fist_scroll_sensitivity,
        )

        divider = tk.Frame(content, bg=COLORS["line"], height=1)
        divider.pack(fill="x", pady=(12, 12))

        self._check(content, "启动软件后自动开启控制", self.vars["auto_start_tracking"])
        self._check(content, "关闭窗口时最小化到托盘", self.vars["minimize_to_tray"])
        self._check(content, "预览中显示手部关键点", self.vars["show_landmarks"])
        self._check(content, "登录 Windows 时启动", self.vars["startup"])

        action_row = tk.Frame(content, bg=COLORS["card"])
        action_row.pack(fill="x", pady=(14, 8))
        self._button(
            action_row,
            "保存设置",
            self.save_settings,
            COLORS["success"],
            "#071813",
            width=11,
        ).pack(side="left", fill="x", expand=True, padx=(0, 5))
        self._button(
            action_row,
            "高级",
            self.show_advanced,
            COLORS["card_alt"],
            COLORS["text"],
            width=8,
        ).pack(side="left", padx=(5, 0))

        self._button(
            content,
            "复位追踪",
            self.reset_tracking,
            COLORS["card_alt"],
            COLORS["text"],
            width=24,
        ).pack(fill="x", pady=(0, 7))
        self._button(
            content,
            "打开日志与配置目录",
            self.open_data_folder,
            COLORS["card_alt"],
            COLORS["text"],
            width=24,
        ).pack(fill="x")

        footer = tk.Frame(content, bg=COLORS["card"])
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        tk.Label(
            footer,
            text=f"v{VERSION}  ·  本地运行，不上传摄像头画面",
            font=("Microsoft YaHei UI", 8),
            bg=COLORS["card"],
            fg=COLORS["muted"],
        ).pack(anchor="w")

    def _build_preview(self, parent: tk.Frame) -> None:
        preview_card = tk.Frame(
            parent,
            bg=COLORS["panel"],
            highlightthickness=1,
            highlightbackground=COLORS["line"],
        )
        preview_card.grid(row=0, column=0, sticky="nsew")
        preview_card.grid_rowconfigure(1, weight=1)
        preview_card.grid_columnconfigure(0, weight=1)

        preview_header = tk.Frame(preview_card, bg=COLORS["panel"])
        preview_header.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 10))
        preview_header.grid_columnconfigure(0, weight=1)
        tk.Label(
            preview_header,
            text="摄像头预览",
            font=("Microsoft YaHei UI", 12, "bold"),
            bg=COLORS["panel"],
            fg=COLORS["text"],
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            preview_header,
            textvariable=self.camera_var,
            font=("Microsoft YaHei UI", 8),
            bg=COLORS["panel"],
            fg=COLORS["muted"],
        ).grid(row=0, column=1, padx=(8, 18))
        tk.Label(
            preview_header,
            textvariable=self.fps_var,
            font=("Consolas", 9),
            bg=COLORS["panel"],
            fg=COLORS["success"],
        ).grid(row=0, column=2)

        self.preview_label = tk.Label(
            preview_card,
            text="点击“开始控制”启用摄像头\n\n画面只在本机处理，不会上传",
            justify="center",
            font=("Microsoft YaHei UI", 13),
            bg="#070d17",
            fg=COLORS["muted"],
            bd=0,
        )
        self.preview_label.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 14))

        hints = tk.Frame(parent, bg=COLORS["bg"])
        hints.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        gesture_hints = [
            ("移动", "手掌贴住桌面平移", COLORS["accent"]),
            ("左键", "食指单独快速下压", COLORS["success"]),
            ("双击", "中指单独快速下压", "#ff9fd6"),
            ("右键", "食指与中指快速轻点", "#bca6ff"),
            ("滚轮", "握拳后上下移动", "#ffd166"),
            ("显示桌面", "四指同时按住约 1 秒", "#ff8a8a"),
        ]
        for column in range(3):
            hints.grid_columnconfigure(column, weight=1)
        for index, (title, detail, color) in enumerate(
            gesture_hints
        ):
            row, column = divmod(index, 3)
            card = tk.Frame(
                hints,
                bg=COLORS["card"],
                highlightthickness=1,
                highlightbackground=COLORS["line"],
            )
            card.grid(
                row=row,
                column=column,
                sticky="ew",
                padx=(0 if column == 0 else 5, 0 if column == 2 else 5),
                pady=(0 if row == 0 else 5, 0),
            )
            tk.Label(
                card,
                text=title,
                font=("Microsoft YaHei UI", 10, "bold"),
                bg=COLORS["card"],
                fg=color,
            ).pack(anchor="w", padx=12, pady=(10, 2))
            tk.Label(
                card,
                text=detail,
                wraplength=150,
                justify="left",
                font=("Microsoft YaHei UI", 8),
                bg=COLORS["card"],
                fg=COLORS["muted"],
            ).pack(anchor="w", padx=12, pady=(0, 10))

    def _slider(
        self,
        parent: tk.Widget,
        label: str,
        variable: tk.DoubleVar,
        minimum: float,
        maximum: float,
        fmt: str,
        on_change=None,
    ) -> None:
        header = tk.Frame(parent, bg=COLORS["card"])
        header.pack(fill="x", pady=(3, 0))
        tk.Label(
            header,
            text=label,
            font=("Microsoft YaHei UI", 9),
            bg=COLORS["card"],
            fg=COLORS["text"],
        ).pack(side="left")
        value_label = tk.Label(
            header,
            text=fmt.format(variable.get()),
            font=("Consolas", 9),
            bg=COLORS["card"],
            fg=COLORS["accent"],
        )
        value_label.pack(side="right")

        def update_value(value: str) -> None:
            value_label.configure(text=fmt.format(float(value)))
            if on_change is not None:
                on_change(float(value))

        ttk.Scale(
            parent,
            from_=minimum,
            to=maximum,
            variable=variable,
            command=update_value,
            style="HandPilot.Horizontal.TScale",
        ).pack(fill="x", pady=(2, 7))

    def _check(self, parent: tk.Widget, text: str, variable: tk.BooleanVar) -> None:
        tk.Checkbutton(
            parent,
            text=text,
            variable=variable,
            bg=COLORS["card"],
            fg=COLORS["text"],
            activebackground=COLORS["card"],
            activeforeground=COLORS["text"],
            selectcolor=COLORS["card_alt"],
            font=("Microsoft YaHei UI", 9),
            bd=0,
            highlightthickness=0,
        ).pack(anchor="w", pady=3)

    @staticmethod
    def _button(
        parent: tk.Widget,
        text: str,
        command,
        bg: str,
        fg: str,
        *,
        width: int,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            width=width,
            bg=bg,
            fg=fg,
            activebackground=bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            padx=12,
            pady=8,
            font=("Microsoft YaHei UI", 9, "bold"),
        )

    def _collect_config(self) -> dict:
        config = self.config.copy()
        config["camera"] = int(self.vars["camera"].get())
        config["sensitivity"] = round(float(self.vars["sensitivity"].get()), 2)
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
        config["show_landmarks"] = bool(self.vars["show_landmarks"].get())
        for key, variable in self.advanced_vars.items():
            config[key] = variable.get()
        return config

    def _apply_fist_scroll_sensitivity(self, value: float) -> None:
        worker = self.worker
        if worker and worker.running:
            worker.set_fist_scroll_sensitivity(value)

    def save_settings(self, *, silent: bool = False) -> bool:
        try:
            config = self._collect_config()
            save_config(config)
            set_startup(bool(self.vars["startup"].get()))
            self.config = config
            if not silent:
                self._set_status("设置已保存", "success")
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
        self.primary_button.configure(
            text="停止控制",
            bg=COLORS["danger"],
            activebackground=COLORS["danger"],
            fg="#21070a",
            activeforeground="#21070a",
        )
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

    def _poll_events(self) -> None:
        if self._quitting:
            return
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
        elif kind == "error":
            message = event[1]
            self._set_status("启动失败", "danger")
            self.primary_button.configure(
                text="开始控制",
                bg=COLORS["accent"],
                activebackground=COLORS["accent"],
                fg="#06131d",
                activeforeground="#06131d",
            )
            if not self._quitting:
                messagebox.showerror("HandPilot 无法启动", message, parent=self.root)
        elif kind == "stopped":
            self.worker = None
            self.fps_var.set("FPS --")
            self.camera_var.set(f"摄像头 {self.vars['camera'].get()}")
            self._set_status("控制已停止", "muted")
            self.primary_button.configure(
                text="开始控制",
                bg=COLORS["accent"],
                activebackground=COLORS["accent"],
                fg="#06131d",
                activeforeground="#06131d",
            )
            self.preview_label.configure(
                image="",
                text="控制已停止\n\n点击“开始控制”重新启用",
                fg=COLORS["muted"],
            )
            self.photo = None
            self._update_tray_menu()

    def _render_frame(self, frame) -> None:
        try:
            import cv2

            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            image = Image.fromarray(rgb)
            width = max(self.preview_label.winfo_width(), 640)
            height = max(self.preview_label.winfo_height(), 360)
            image.thumbnail((width, height), Image.Resampling.LANCZOS)
            canvas = Image.new("RGB", (width, height), (7, 13, 23))
            canvas.paste(image, ((width - image.width) // 2, (height - image.height) // 2))
            self.photo = ImageTk.PhotoImage(canvas)
            self.preview_label.configure(image=self.photo, text="")
        except Exception:
            pass

    def _set_status(self, text: str, tone: str) -> None:
        self.status_var.set(text)
        palette = {
            "success": (COLORS["success"], "#08221a"),
            "warning": (COLORS["warning"], "#2a1b06"),
            "danger": (COLORS["danger"], "#2c0a0f"),
            "muted": (COLORS["muted"], COLORS["card_alt"]),
        }
        fg, bg = palette.get(tone, palette["muted"])
        self.status_pill.configure(fg=fg, bg=bg)

    def show_advanced(self) -> None:
        window = tk.Toplevel(self.root)
        window.title("HandPilot 高级设置")
        window.geometry("520x590")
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
            text="高级识别参数",
            font=("Microsoft YaHei UI", 16, "bold"),
            bg=COLORS["bg"],
            fg=COLORS["text"],
        ).pack(anchor="w", padx=24, pady=(22, 4))
        tk.Label(
            window,
            text="默认值来自你当前已经调好的桌面手势参数。",
            font=("Microsoft YaHei UI", 9),
            bg=COLORS["bg"],
            fg=COLORS["muted"],
        ).pack(anchor="w", padx=24, pady=(0, 16))

        form = tk.Frame(window, bg=COLORS["card"])
        form.pack(fill="x", padx=24, pady=4)
        fields = [
            ("垂直视角补偿", "y_gain"),
            ("远近透视补偿强度", "perspective_strength"),
            ("远端最大补偿倍率", "perspective_max_gain"),
            ("移动死区", "deadzone"),
            ("单帧最大移动", "max_step"),
            ("加速度增益", "accel_gain"),
            ("最大加速倍率", "accel_max_multiplier"),
            ("右键组合时间窗", "right_combo_window"),
            ("滚轮每次步数", "scroll_steps"),
        ]
        for row, (label, key) in enumerate(fields):
            tk.Label(
                form,
                text=label,
                font=("Microsoft YaHei UI", 9),
                bg=COLORS["card"],
                fg=COLORS["text"],
            ).grid(row=row, column=0, sticky="w", padx=16, pady=8)
            tk.Entry(
                form,
                textvariable=self.advanced_vars[key],
                width=14,
                justify="center",
                bg=COLORS["card_alt"],
                fg=COLORS["text"],
                insertbackground=COLORS["text"],
                relief="flat",
                font=("Consolas", 10),
            ).grid(row=row, column=1, sticky="e", padx=16, pady=8)
        form.grid_columnconfigure(0, weight=1)

        toggles = tk.Frame(window, bg=COLORS["bg"])
        toggles.pack(fill="x", padx=24, pady=(12, 4))
        self._check(toggles, "启用桌面接触校准门控", self.advanced_vars["contact_gate"])
        self._check(toggles, "反转垂直移动方向", self.advanced_vars["invert_y"])

        actions = tk.Frame(window, bg=COLORS["bg"])
        actions.pack(fill="x", padx=24, pady=(14, 0))

        def restore_defaults() -> None:
            for key, variable in self.advanced_vars.items():
                variable.set(DEFAULT_CONFIG[key])

        self._button(
            actions,
            "恢复默认高级参数",
            restore_defaults,
            COLORS["card_alt"],
            COLORS["text"],
            width=16,
        ).pack(side="left")
        self._button(
            actions,
            "完成",
            window.destroy,
            COLORS["accent"],
            "#06131d",
            width=10,
        ).pack(side="right")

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

    def _tray_quit(self, _icon=None, _item=None) -> None:
        self.root.after(0, self.quit)

    def show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def on_close(self) -> None:
        if bool(self.vars["minimize_to_tray"].get()) and self.tray is not None:
            self.root.withdraw()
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
        self.save_settings(silent=True)
        if self.worker:
            self.worker.stop(timeout=1.5)
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def _capture_ui(self, output: str) -> None:
        try:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
            self.root.lift()
            self.root.focus_force()
            self.root.update_idletasks()
            self.root.update()
            time.sleep(0.15)
            x = self.root.winfo_rootx()
            y = self.root.winfo_rooty()
            width = self.root.winfo_width()
            height = self.root.winfo_height()
            ImageGrab.grab(bbox=(x, y, x + width, y + height)).save(output)
        finally:
            self.root.attributes("-topmost", False)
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
        "config_path": str(config_path()),
        "log_path": str(log_path()),
        "defaults_valid": (
            DEFAULT_CONFIG["deadzone"] > 0
            and 0.5 <= DEFAULT_CONFIG["y_gain"] <= 3.0
            and 0.0 <= DEFAULT_CONFIG["perspective_strength"] <= 3.0
            and 1.0 <= DEFAULT_CONFIG["perspective_max_gain"] <= 4.0
            and DEFAULT_CONFIG["scroll_steps"] >= 1
            and 1.0 <= DEFAULT_CONFIG["fist_scroll_sensitivity"] <= 10.0
            and 0 < DEFAULT_CONFIG["smoothing"] < 1
            and DEFAULT_CONFIG["press_release_delta"] < DEFAULT_CONFIG["press_click_delta"]
        ),
        "status": "ok",
    }
    if not result["model_exists"] or not result["icon_exists"] or not result["defaults_valid"]:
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
    )
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
