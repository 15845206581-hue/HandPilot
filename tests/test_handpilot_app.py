from __future__ import annotations

import unittest
import queue
from unittest.mock import Mock, patch

from handpilot_app import HandPilotApp, WindowsTrackingHotkey


class GlobalHotkeyTests(unittest.TestCase):
    def test_ctrl_alt_d_toggles_once_per_key_press(self) -> None:
        app = object.__new__(HandPilotApp)
        enabled = Mock()
        enabled.get.return_value = True
        app.advanced_vars = {"global_hotkeys": enabled}
        app._hotkey_pause_down = False
        app._hotkey_trace_down = False
        app._hotkey_desktop_down = False
        app._desktop_hotkey_events = queue.Queue(maxsize=2)
        app._desktop_hotkey = Mock(registered=False)
        app._tracking_hotkey_events = queue.Queue(maxsize=2)
        app._tracking_hotkey = Mock(registered=False)
        app.toggle_tracking = Mock()
        app.save_diagnostic_trace = Mock()
        app.toggle_desktop = Mock()

        user32 = Mock()
        pressed = {0x11, 0x12, 0x44}
        user32.GetAsyncKeyState.side_effect = (
            lambda key: 0x8000 if key in pressed else 0
        )
        fake_ctypes = Mock()
        fake_ctypes.windll.user32 = user32

        with patch("handpilot_app.ctypes", fake_ctypes):
            app._poll_global_hotkeys()
            app._poll_global_hotkeys()
            pressed.clear()
            app._poll_global_hotkeys()
            pressed.update({0x11, 0x12, 0x44})
            app._poll_global_hotkeys()

        self.assertEqual(app.toggle_desktop.call_count, 2)
        app.toggle_tracking.assert_not_called()
        app.save_diagnostic_trace.assert_not_called()

    def test_registered_desktop_hotkey_queue_invokes_toggle(self) -> None:
        app = object.__new__(HandPilotApp)
        enabled = Mock()
        enabled.get.return_value = True
        app.advanced_vars = {"global_hotkeys": enabled}
        app._hotkey_pause_down = False
        app._hotkey_trace_down = False
        app._hotkey_desktop_down = False
        app._desktop_hotkey_events = queue.Queue(maxsize=2)
        app._desktop_hotkey_events.put_nowait(True)
        app._desktop_hotkey = Mock(registered=True)
        app._tracking_hotkey_events = queue.Queue(maxsize=2)
        app._tracking_hotkey = Mock(registered=False)
        app.toggle_tracking = Mock()
        app.save_diagnostic_trace = Mock()
        app.toggle_desktop = Mock()

        user32 = Mock()
        user32.GetAsyncKeyState.return_value = 0
        fake_ctypes = Mock()
        fake_ctypes.windll.user32 = user32
        with patch("handpilot_app.ctypes", fake_ctypes):
            app._poll_global_hotkeys()

        app.toggle_desktop.assert_called_once_with()

    def test_registered_ctrl_alt_space_queue_invokes_tracking_toggle(self) -> None:
        app = object.__new__(HandPilotApp)
        enabled = Mock()
        enabled.get.return_value = True
        app.advanced_vars = {"global_hotkeys": enabled}
        app._hotkey_pause_down = False
        app._hotkey_trace_down = False
        app._hotkey_desktop_down = False
        app._desktop_hotkey_events = queue.Queue(maxsize=2)
        app._desktop_hotkey = Mock(registered=True)
        app._tracking_hotkey_events = queue.Queue(maxsize=2)
        app._tracking_hotkey_events.put_nowait(True)
        app._tracking_hotkey = Mock(registered=True)
        app.toggle_tracking = Mock()
        app.save_diagnostic_trace = Mock()
        app.toggle_desktop = Mock()

        user32 = Mock()
        user32.GetAsyncKeyState.return_value = 0
        fake_ctypes = Mock()
        fake_ctypes.windll.user32 = user32
        with patch("handpilot_app.ctypes", fake_ctypes):
            app._poll_global_hotkeys()

        app.toggle_tracking.assert_called_once_with()
        app.toggle_desktop.assert_not_called()

    def test_tracking_hotkey_is_ctrl_alt_space(self) -> None:
        hotkey = WindowsTrackingHotkey(Mock())

        self.assertEqual(hotkey.virtual_key, 0x20)
        self.assertEqual(
            hotkey.MOD_CONTROL | hotkey.MOD_ALT,
            0x0003,
        )


class CommandHudTests(unittest.TestCase):
    def test_hud_is_visible_when_main_window_is_hidden_or_always_enabled(self) -> None:
        self.assertTrue(
            HandPilotApp._should_show_command_hud(
                enabled=True,
                always=False,
                root_state="withdrawn",
            )
        )
        self.assertTrue(
            HandPilotApp._should_show_command_hud(
                enabled=True,
                always=True,
                root_state="normal",
            )
        )
        self.assertFalse(
            HandPilotApp._should_show_command_hud(
                enabled=True,
                always=False,
                root_state="normal",
            )
        )
        self.assertFalse(
            HandPilotApp._should_show_command_hud(
                enabled=False,
                always=True,
                root_state="withdrawn",
            )
        )

    def test_hud_maps_actual_mouse_commands(self) -> None:
        self.assertEqual(
            HandPilotApp._command_from_status("左键点击")[:2],
            ("left", "左键"),
        )
        self.assertEqual(
            HandPilotApp._command_from_status("握拳向上：向上滚动")[:2],
            ("scroll_up", "向上滚动"),
        )
        self.assertEqual(
            HandPilotApp._command_from_status("握拳左滑：显示桌面")[:2],
            ("desktop_down", "显示桌面"),
        )
        self.assertEqual(
            HandPilotApp._command_from_status("握拳右滑：返回窗口")[:2],
            ("desktop_up", "返回窗口"),
        )
        self.assertEqual(
            HandPilotApp._command_from_status("手腕右转：光标向右")[:2],
            ("move", "光标移动"),
        )
        self.assertEqual(
            HandPilotApp._command_from_status("等待手掌进入画面")[:2],
            ("tracking_lost", "等待手掌"),
        )


if __name__ == "__main__":
    unittest.main()
