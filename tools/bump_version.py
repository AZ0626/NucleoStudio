#!/usr/bin/env python
# ==============================================================================
# NucleoStudio - tools/bump_version.py
#
# プロジェクト全体のバージョンを一括更新するスクリプト。
# 対象ファイル:
#   - pyproject.toml
#   - core/__init__.py
#   - installer/NucleoStudio.iss
#   - webui/index.html
# ==============================================================================

import os
import re
import sys

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

PYPROJECT_PATH = os.path.join(PROJECT_ROOT, "pyproject.toml")
INIT_PATH = os.path.join(PROJECT_ROOT, "core", "__init__.py")
ISS_PATH = os.path.join(PROJECT_ROOT, "installer", "NucleoStudio.iss")
INDEX_HTML_PATH = os.path.join(PROJECT_ROOT, "webui", "index.html")


def get_current_version() -> str:
    """pyproject.toml から現在のバージョンを取得する"""
    if not os.path.exists(PYPROJECT_PATH):
        return "Unknown"

    with open(PYPROJECT_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    match = re.search(r'^version\s*=\s*"(.*?)"', content, re.MULTILINE)
    if match:
        return match.group(1)
    return "Unknown"


def update_pyproject(new_version: str) -> None:
    """pyproject.toml のバージョンを更新する"""
    with open(PYPROJECT_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    updated, count = re.subn(
        r'^version\s*=\s*".*?"',
        f'version = "{new_version}"',
        content,
        count=1,
        flags=re.MULTILINE,
    )
    if count == 0:
        raise ValueError("pyproject.toml に version 定義が見つかりません。")

    with open(PYPROJECT_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(updated)
    print(f"[OK] Updated pyproject.toml -> {new_version}")


def update_core_init(new_version: str) -> None:
    """core/__init__.py のバージョンを更新する"""
    with open(INIT_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    updated, count = re.subn(
        r'^__version__\s*=\s*".*?"',
        f'__version__ = "{new_version}"',
        content,
        count=1,
        flags=re.MULTILINE,
    )
    if count == 0:
        raise ValueError("core/__init__.py に __version__ 定義が見つかりません。")

    with open(INIT_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(updated)
    print(f"[OK] Updated core/__init__.py -> {new_version}")


def update_installer_iss(new_version: str) -> None:
    """installer/NucleoStudio.iss の AppVersion を更新する"""
    if not os.path.exists(ISS_PATH):
        print("[SKIP] installer/NucleoStudio.iss not found.")
        return

    with open(ISS_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    updated, count = re.subn(
        r'^(\s*#define\s+AppVersion\s+")[^"]*(")',
        rf'\g<1>{new_version}\g<2>',
        content,
        count=1,
        flags=re.MULTILINE,
    )
    if count == 0:
        raise ValueError("installer/NucleoStudio.iss に #define AppVersion が見つかりません。")

    with open(ISS_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(updated)
    print(f"[OK] Updated installer/NucleoStudio.iss -> {new_version}")


def update_index_html(new_version: str) -> None:
    """webui/index.html の初期表示バージョン表記を更新する"""
    if not os.path.exists(INDEX_HTML_PATH):
        print("[SKIP] webui/index.html not found.")
        return

    with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
        content = f.read()

    updated, count = re.subn(
        r'(<span[^>]*id="app-version"[^>]*>)v?[^<]*(</span>)',
        rf'\g<1>v{new_version}\g<2>',
        content,
        count=1,
    )
    if count == 0:
        raise ValueError('webui/index.html に id="app-version" の表記が見つかりません。')

    with open(INDEX_HTML_PATH, "w", encoding="utf-8", newline="\n") as f:
        f.write(updated)
    print(f"[OK] Updated webui/index.html -> v{new_version}")


def main() -> None:
    current_version = get_current_version()
    print(f"Current version: {current_version}")

    if len(sys.argv) > 1:
        new_version = sys.argv[1].strip().lstrip("vV")
    else:
        try:
            new_version = input("Enter new version (e.g. 1.0.3 or 1.1.0-beta): ").strip().lstrip("vV")
        except (KeyboardInterrupt, EOFError):
            print("\nAborted.")
            return

    if not new_version:
        print("[ERROR] Version cannot be empty.")
        sys.exit(1)

    if not re.match(r"^\d+\.\d+\.\d+(-[a-zA-Z0-9.]+)?$", new_version):
        print(f"[WARN] '{new_version}' does not look like standard semantic versioning (X.Y.Z or X.Y.Z-pre).")
        confirm = input("Continue anyway? (y/n): ").strip().lower()
        if confirm != "y":
            print("Aborted.")
            return

    try:
        update_pyproject(new_version)
        update_core_init(new_version)
        update_installer_iss(new_version)
        update_index_html(new_version)
        print(f"\nSuccessfully bumped version from {current_version} to {new_version}.")
    except Exception as exc:
        print(f"[ERROR] Failed to update versions: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
