# ==============================================================================
# NucleoStudio - core/updater.py
#
# GitHub Releases API を用いたバージョン確認・インストーラーダウンロードモジュール
# ==============================================================================

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.structure.models import CalculationCancelledError

GITHUB_REPO = "az0626/NucleoStudio"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"

_VERSION_RE = re.compile(
    r"^\s*[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-_.]?([a-zA-Z]+)[-_.]?(\d*))?\s*$"
)
_PRE_RANK = {
    "dev": 0,
    "a": 1,
    "alpha": 1,
    "b": 2,
    "beta": 2,
    "rc": 3,
}


@dataclass
class UpdateInfo:
    """GitHub Releases の最新バージョン確認結果"""

    current_version: str
    latest_version: str
    update_available: bool
    release_url: str
    release_notes: str = ""
    published_at: str = ""
    installer_name: str = ""
    installer_url: str = ""
    installer_size_bytes: int = 0


def parse_version(version_str: str) -> Tuple[int, int, int, int, int, int]:
    """
    バージョン文字列を比較可能なタプル (major, minor, patch, is_stable, pre_rank, pre_num) に変換する。
    例: 1.0.2-beta < 1.0.2-beta.2 < 1.0.2 < 1.0.3-alpha < 1.0.3
    """
    raw = (version_str or "").strip()
    m = _VERSION_RE.match(raw)
    if not m:
        nums = [int(n) for n in re.findall(r"\d+", raw)[:3]]
        while len(nums) < 3:
            nums.append(0)
        return (nums[0], nums[1], nums[2], 1, 99, 0)

    major = int(m.group(1) or 0)
    minor = int(m.group(2) or 0)
    patch = int(m.group(3) or 0)
    pre_label = (m.group(4) or "").lower()
    pre_num_str = m.group(5) or ""

    if not pre_label:
        return (major, minor, patch, 1, 99, 0)

    rank = _PRE_RANK.get(pre_label, 2)
    pre_num = int(pre_num_str) if pre_num_str.isdigit() else 0
    return (major, minor, patch, 0, rank, pre_num)


def is_newer_version(latest: str, current: str) -> bool:
    """latest が current より新しいバージョンなら True"""
    return parse_version(latest) > parse_version(current)


def select_installer_asset(assets: List[Dict[str, Any]]) -> Tuple[str, str, int]:
    """
    Release アセット一覧から Windows インストーラー (.exe) を優先選択する。
    返り値: (name, browser_download_url, size_bytes)
    """
    fallback_exe: Optional[Tuple[str, str, int]] = None
    for asset in assets or []:
        name = str(asset.get("name", ""))
        url = str(asset.get("browser_download_url", ""))
        size = int(asset.get("size", 0) or 0)
        low = name.lower()
        if not url.lower().startswith("https://"):
            continue
        if low.endswith(".exe"):
            if "setup" in low or "installer" in low:
                return name, url, size
            if fallback_exe is None:
                fallback_exe = (name, url, size)
    return fallback_exe if fallback_exe is not None else ("", "", 0)


def check_for_updates(
    current_version: str,
    timeout_sec: float = 8.0,
    repo: str = GITHUB_REPO,
) -> UpdateInfo:
    """GitHub Releases API で最新リリースを確認する"""
    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    page_url = f"https://github.com/{repo}/releases"

    req = urllib.request.Request(
        api_url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"NucleoStudio/{current_version}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            # リリースがまだ 1 件も公開されていない場合
            return UpdateInfo(
                current_version=current_version,
                latest_version=current_version,
                update_available=False,
                release_url=page_url,
                release_notes="公開済みのリリースはまだありません。",
            )
        raise RuntimeError(f"GitHub API エラー (HTTP {exc.code}): {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"更新サーバーへ接続できません: {exc.reason}") from exc

    tag_name = str(payload.get("tag_name") or payload.get("name") or current_version)
    latest_clean = tag_name.lstrip("vV")
    release_url = str(payload.get("html_url") or page_url)
    release_notes = str(payload.get("body") or "").strip()
    published_at = str(payload.get("published_at") or "")

    inst_name, inst_url, inst_size = select_installer_asset(payload.get("assets") or [])
    update_available = is_newer_version(latest_clean, current_version)

    return UpdateInfo(
        current_version=current_version,
        latest_version=latest_clean,
        update_available=update_available,
        release_url=release_url,
        release_notes=release_notes,
        published_at=published_at,
        installer_name=inst_name,
        installer_url=inst_url,
        installer_size_bytes=inst_size,
    )


def download_installer(
    url: str,
    filename: str,
    on_progress: Optional[Callable[[int, int], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout_sec: float = 30.0,
) -> Path:
    """
    HTTPS URL からインストーラーを一時フォルダへストリーミングダウンロードする。
    途中キャンセル時は一時ファイルを削除して CalculationCancelledError を送出する。
    """
    if not url or not url.lower().startswith("https://"):
        raise ValueError("安全な HTTPS URL のインストーラーのみダウンロードできます。")

    safe_name = Path(filename or "NucleoStudio-Setup.exe").name
    dest_dir = Path(tempfile.gettempdir()) / "NucleoStudio_Updates"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = dest_dir / safe_name
    part_path = dest_dir / f"{safe_name}.part"

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "NucleoStudio-Updater"},
    )
    downloaded = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            total_header = resp.headers.get("Content-Length")
            total_bytes = int(total_header) if total_header and total_header.isdigit() else 0

            with part_path.open("wb") as out_f:
                while True:
                    if cancel_event is not None and cancel_event.is_set():
                        raise CalculationCancelledError("ダウンロードがキャンセルされました。")
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    out_f.write(chunk)
                    downloaded += len(chunk)
                    if on_progress is not None:
                        on_progress(downloaded, total_bytes)

        if cancel_event is not None and cancel_event.is_set():
            raise CalculationCancelledError("ダウンロードがキャンセルされました。")

        os.replace(part_path, dest_path)
        return dest_path
    except Exception:
        try:
            if part_path.is_file():
                part_path.unlink()
        except Exception:
            pass
        raise


def launch_installer(installer_path: Path, silent: bool = True) -> None:
    """ダウンロード済みインストーラーを別プロセスとして起動する"""
    if not installer_path.is_file():
        raise FileNotFoundError(f"インストーラーが見つかりません: {installer_path}")

    cmd = [str(installer_path)]
    if silent:
        cmd.append("/SILENT")

    creationflags = (
        getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    )
    subprocess.Popen(cmd, creationflags=creationflags, close_fds=True)
