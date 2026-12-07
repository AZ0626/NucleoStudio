# ==============================================================================
# NucleoStudio - utils.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

import os
import sys
from pathlib import Path


def app_base_dir() -> Path:
    """アプリケーションのベースディレクトリを返す（開発環境 / PyInstaller --onedir・--onefile 対応）"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(relative_path: str) -> str:
    """Get absolute path to resource, works for dev and for PyInstaller onefile"""
    try:
        # PyInstaller creates a temp folder and stores path in _MEIPASS
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")
    return os.path.join(base_path, relative_path)
