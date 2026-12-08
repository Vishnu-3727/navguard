"""NavGuard Ground Control: double-click to start.

Starts the NavGuard dashboard server (with optional DEV STAND-IN target),
loads settings from %APPDATA%\\NavGuard\\settings.json, and opens a desktop window.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

if getattr(sys, "frozen", False):
    BASE = Path(sys._MEIPASS)  # type: ignore[attr-defined]
else:
    BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

from host.dashboard import server  # noqa: E402
from host.dev import fake_target  # noqa: E402,F401

TITLE = "NavGuard Ground Control"
PAPER_BG = "#08090C"
DEFAULT_SETTINGS = {
    "target_host": "127.0.0.1",
    "target_port": 47910,
    "stand_in": True,
    "ui_port": 8080,
}
VIEW_TITLES = {
    "overview": "Overview",
    "faults": "Faults",
    "realtime": "Real-time",
    "map": "Map",
    "log": "Log",
}


def settings_path() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return base / "NavGuard" / "settings.json"


def load_settings() -> dict:
    path = settings_path()
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(DEFAULT_SETTINGS, indent=2) + "\n", encoding="utf-8")
        return dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raw = {}
    except (OSError, ValueError):
        raw = {}
    merged = dict(DEFAULT_SETTINGS)
    merged.update(raw)
    return merged


def already_running(ui_port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{ui_port}/", timeout=1) as r:
            body = r.read(1024)
            return b"NavGuard" in body and b'id="state-word"' in body
    except Exception:
        return False


def free_port(preferred: int) -> int:
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", preferred))
        return preferred
    except OSError:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
    finally:
        s.close()


def edge_window(url: str) -> bool:
    for exe in (
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ):
        if exe and Path(exe).exists():
            subprocess.Popen([exe, f"--app={url}", "--window-size=1440,900"])
            return True
    return False


class JsApi:
    """pywebview JS API for opening dashboard views in separate windows."""

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def open_view(self, view: str) -> None:
        import webview

        slug = (view or "overview").strip().lower()
        label = VIEW_TITLES.get(slug, slug.capitalize())
        target_url = f"{self.base_url}/#{slug}"
        webview.create_window(
            f"NavGuard - {label}",
            target_url,
            width=1440,
            height=900,
            min_size=(900, 600),
            background_color=PAPER_BG,
            js_api=self,
        )


def open_window(url: str) -> bool:
    """Open pywebview window, falling back to Edge --app or default browser."""
    try:
        import webview

        webview.create_window(
            TITLE,
            url,
            width=1440,
            height=900,
            min_size=(900, 600),
            background_color=PAPER_BG,
            js_api=JsApi(url),
        )
        webview.start(gui="edgechromium" if os.name == "nt" else None)
        return True
    except Exception:
        if not edge_window(url):
            import webbrowser

            webbrowser.open(url)
        return False


def main() -> None:
    cfg = load_settings()
    ui_port = int(cfg["ui_port"])
    target_host = str(cfg["target_host"])
    target_port = int(cfg["target_port"])
    stand_in = bool(cfg["stand_in"])

    if already_running(ui_port):
        url = f"http://127.0.0.1:{ui_port}/"
        if "--headless" not in sys.argv:
            open_window(url)
        return

    port = free_port(ui_port)
    runs_dir = (
        Path.home() / "Documents" / "NavGuard" / "runs"
        if getattr(sys, "frozen", False)
        else None
    )
    srv = server.DashboardServer(
        target_host=target_host,
        target_port=target_port,
        http_host="127.0.0.1",
        http_port=port,
        stand_in=stand_in,
        runs_dir=runs_dir,
    )
    srv.start()
    url = f"http://127.0.0.1:{srv.port}/"

    if "--headless" in sys.argv:
        print(f"{TITLE} running at {url} (target {target_host}:{target_port}, stand_in={stand_in})", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            srv.stop()
        return

    try:
        used_webview = open_window(url)
        if not used_webview:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    finally:
        srv.stop()


if __name__ == "__main__":
    main()
