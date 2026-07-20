from __future__ import annotations

import ctypes
import datetime as _datetime
import os
import sys
import traceback
from pathlib import Path


def _crash_log_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    path = Path(base) / "HandPilot"
    path.mkdir(parents=True, exist_ok=True)
    return path / "crash.log"


def _write_crash_log() -> str:
    path = _crash_log_path()
    text = (
        f"[{_datetime.datetime.now().isoformat(timespec='seconds')}]\n"
        f"Executable: {sys.executable}\n"
        f"Arguments: {sys.argv!r}\n"
        f"Frozen: {bool(getattr(sys, 'frozen', False))}\n\n"
        f"{traceback.format_exc()}\n"
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)
    return str(path)


def main() -> int:
    try:
        from handpilot_app import main as app_main

        return app_main()
    except SystemExit:
        raise
    except BaseException:
        path = _write_crash_log()
        if "--self-test" not in sys.argv and os.name == "nt":
            try:
                ctypes.windll.user32.MessageBoxW(
                    None,
                    f"HandPilot 启动失败。\n\n错误信息已写入：\n{path}",
                    "HandPilot",
                    0x10,
                )
            except Exception:
                pass
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
