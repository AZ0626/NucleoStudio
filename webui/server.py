# ==============================================================================
# NucleoStudio - webui/server.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - pywebview: BSD-3-Clause License
# ==============================================================================

from __future__ import annotations

import ctypes
import functools
import sys
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional, Tuple

import webview

from core import __version__
from utils import app_base_dir, resource_path
from webui.api import NucleoStudioApi


class _QuietStaticHandler(SimpleHTTPRequestHandler):
    """標準出力へのアクセスログを抑止した静的ファイルハンドラ"""

    def log_message(self, format: str, *args) -> None:
        return


def _resolve_webui_dir() -> Path:
    """webui ディレクトリの位置を開発環境・PyInstaller 配布環境から解決する"""
    module_dir = Path(__file__).resolve().parent
    if (module_dir / "index.html").is_file():
        return module_dir
    for cand in (
        Path(resource_path("webui")),
        app_base_dir() / "webui",
        app_base_dir() / "_internal" / "webui",
    ):
        if (cand / "index.html").is_file():
            return cand
    return module_dir


def _resolve_window_icon() -> Optional[str]:
    """icon.ico の実在パスを開発環境・PyInstaller配布環境から探索する"""
    candidates = [
        Path(resource_path("icon.ico")),
        app_base_dir() / "icon.ico",
        app_base_dir() / "_internal" / "icon.ico",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    return None


def _start_static_server(webui_dir: Path) -> Tuple[ThreadingHTTPServer, int]:
    handler = functools.partial(_QuietStaticHandler, directory=str(webui_dir))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port


def run_app() -> None:
    """pywebview ウィンドウで NucleoStudio を起動する"""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("NucleoStudio.App")
        except Exception:
            pass

    webui_dir = _resolve_webui_dir()
    server, port = _start_static_server(webui_dir)
    api = NucleoStudioApi()
    icon_path = _resolve_window_icon()

    window = webview.create_window(
        title=f"NucleoStudio v{__version__}",
        url=f"http://127.0.0.1:{port}/index.html",
        js_api=api,
        width=1360,
        height=880,
        min_size=(980, 700),
    )
    api.attach_window(window)

    try:
        webview.start(debug=False, icon=icon_path)
    finally:
        server.shutdown()
        server.server_close()
