"""Entry point for muserouter.exe: start the gateway and open the dashboard.

``data/`` and ``.env`` are read from the folder holding the executable, whatever
the working directory is. Set ``MUSEROUTER_NO_BROWSER=1`` to skip the browser.

Build (needs ``pip install pyinstaller``), from the repository root::

    pyinstaller --onefile --console --name muserouter --specpath build --paths src \
        --add-data "<repo>/src/muse2api/web;muse2api/web" \
        --collect-submodules muse2api --collect-submodules uvicorn \
        --collect-submodules websockets scripts/muserouter_launcher.py
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from pathlib import Path

from muse2api.__main__ import main
from muse2api.config import get_settings


def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]  # run from source: the repository root


def _open_dashboard(base: str) -> None:
    # No proxy: the gateway is on this machine.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(120):
        try:
            with opener.open(f"{base}/healthz", timeout=2):
                break
        except OSError:
            time.sleep(0.5)
    else:
        return
    webbrowser.open(f"{base}/dashboard")


def _pause() -> None:
    """Keep a double-clicked console window open long enough to read the error."""
    if sys.stdin and sys.stdin.isatty():
        input("\nNhấn Enter để đóng...")


def _use_utf8() -> None:
    """Redirected output defaults to the ANSI code page, which cannot print Vietnamese."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def run() -> None:
    os.chdir(_app_dir())
    settings = get_settings()
    host = "127.0.0.1" if settings.host in ("", "0.0.0.0", "::") else settings.host
    base = f"http://{host}:{settings.port}"
    print(f"muserouter: {base}/dashboard (driver={settings.driver})")
    if settings.admin_key:
        print("Đăng nhập dashboard bằng MUSE2API_ADMIN_KEY trong .env")
    else:
        print(f"Key đăng nhập dashboard: MUSE2API_API_KEY trong .env, "
              f"hoặc file {settings.key_file.resolve()}")
    print("Đóng cửa sổ này để tắt gateway.\n", flush=True)
    if os.environ.get("MUSEROUTER_NO_BROWSER", "") in ("", "0"):
        # Only open once main() has had the chance to reject a busy port.
        from muse2api.startup_checks import gateway_port_problem

        if gateway_port_problem(settings.host, settings.port) is None:
            threading.Thread(target=_open_dashboard, args=(base,), daemon=True).start()
    main()


if __name__ == "__main__":
    _use_utf8()
    try:
        run()
    except KeyboardInterrupt:
        pass
    except SystemExit as exc:
        if exc.code not in (None, 0):
            print(exc.code, file=sys.stderr)
            _pause()
            sys.exit(1)
    except Exception:  # noqa: BLE001 - show it instead of closing the window
        traceback.print_exc()
        _pause()
        sys.exit(1)
