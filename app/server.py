#!/usr/bin/env python3
"""
HonTex — Zero-Limit Local LaTeX Studio (CLI Entrypoint)
Pure Python 3.7+ standard library backend: zero pip/npm runtime dependencies.
All core subsystems live cleanly inside app/hontex/*.py.
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from http.server import ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from hontex.app import HonTexApp  # noqa: E402
from hontex.http_handler import SERVER_CODE_HASH, make_handler  # noqa: E402


def open_app_window(url, use_app_mode=True):
    """Open HonTex in a native app window (or default browser fallback)."""
    if use_app_mode:
        sys_name = platform.system()
        candidates = []
        if sys_name == "Windows":
            candidates = [
                r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
                r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            ]
        elif sys_name == "Darwin":
            candidates = [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            ]
        else:
            for b in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
                found = shutil.which(b)
                if found:
                    candidates.append(found)

        for exe in candidates:
            if Path(exe).is_file():
                try:
                    kwargs = {"creationflags": 0x08000000} if sys_name == "Windows" else {}
                    if sys_name == "Windows":
                        si = subprocess.STARTUPINFO()
                        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                        si.wShowWindow = 0
                        kwargs["startupinfo"] = si
                    subprocess.Popen(
                        [exe, "--app=" + url, "--window-size=1440,920"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs
                    )
                    return True
                except Exception:
                    pass
    webbrowser.open(url)
    return True


def is_server_already_running(host, port):
    """Return True if the exact current build is already listening; auto-stop stale servers."""
    url = "http://{}:{}".format(host, port)
    try:
        with urllib.request.urlopen(url + "/health", timeout=0.9) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
            if r.status == 200 and data.get("app") == "hontex":
                if data.get("codeHash") == SERVER_CODE_HASH:
                    return True
                try:
                    req = urllib.request.Request(
                        url + "/api/shutdown",
                        data=b"{}",
                        headers={"Content-Type": "application/json", "X-HonTex-Requested-With": "1"},
                        method="POST",
                    )
                    urllib.request.urlopen(req, timeout=1.0).read()
                    time.sleep(0.5)
                except Exception:
                    pass
                return False
    except Exception:
        return False
    return False


def main():
    parser = argparse.ArgumentParser(description="HonTex — Zero-Limit Local LaTeX Studio")
    parser.add_argument("--port", type=int, default=0, help="Port to listen on")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--open", action="store_true", help="Open in default browser")
    parser.add_argument("--app-window", action="store_true", help="Open in frameless browser app window")
    parser.add_argument("--sidecar", action="store_true", help="Run as Antigravity UI sidecar")
    args = parser.parse_args()

    port = args.port
    if not port:
        env_port = os.environ.get("ANTIGRAVITY_SIDECAR_WEB_PORT") or os.environ.get("PORT")
        port = int(env_port) if env_port and env_port.isdigit() else 8787

    url = "http://{}:{}".format(args.host, port)
    if not args.sidecar and (args.open or args.app_window) and is_server_already_running(args.host, port):
        open_app_window(url, use_app_mode=args.app_window)
        return

    app = HonTexApp()
    handler = make_handler(app)
    ThreadingHTTPServer.allow_reuse_address = True
    server = ThreadingHTTPServer((args.host, port), handler)
    app.server_ref = server

    print("HonTex Studio running at {}".format(url), flush=True)
    if not args.sidecar and (args.open or args.app_window):
        threading.Timer(0.45, lambda: open_app_window(url, use_app_mode=args.app_window)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        app.close()
        server.server_close()


if __name__ == "__main__":
    main()
