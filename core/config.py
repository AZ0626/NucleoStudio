# ==============================================================================
# NucleoStudio - core/config.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from utils import app_base_dir

CORE_TOOLS = ("Fold", "bifold", "partition", "ProbKnot", "ProbabilityPlot")
OPTIONAL_TOOLS = ("bipartition", "ShapeKnots", "AllSub", "MaxExpect", "ct2dot", "draw")
SMP_CAPABLE_TOOLS = frozenset({"Fold", "bifold", "bipartition", "partition", "ProbKnot", "ShapeKnots", "MaxExpect"})


@dataclass
class AppConfig:
    """アプリケーションのユーザー設定"""

    rnastructure_exe_dir: str = ""
    primer_structure_engine: str = "auto"  # "auto" | "rnastructure" | "primer3"
    primer_structure_temp_c: float = 55.0
    rna_default_temp_c: float = 26.0
    rna_default_mode: str = "mfe"


@dataclass
class RNAstructureStatus:
    """RNAstructure CLI バイナリの検出結果"""

    available: bool
    exe_dir: Optional[Path] = None
    data_tables_dir: Optional[Path] = None
    found_tools: Dict[str, Path] = field(default_factory=dict)
    missing_tools: List[str] = field(default_factory=list)
    message: str = ""
    version: str = ""
    configured_dir: str = ""
    using_configured_dir: bool = False
    fallback_warning: str = ""


def get_config_path() -> Path:
    """設定ファイル (~/.nucleostudio/config.json) のパスを返す"""
    return Path.home() / ".nucleostudio" / "config.json"


def load_config() -> AppConfig:
    """設定ファイルを読み込む（破損・未作成時はデフォルト値にフォールバック）"""
    path = get_config_path()
    if not path.is_file():
        return AppConfig()
    try:
        with path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            return AppConfig()
        defaults = AppConfig()
        engine = str(raw.get("primer_structure_engine", defaults.primer_structure_engine))
        if engine not in ("auto", "rnastructure", "primer3"):
            engine = defaults.primer_structure_engine
        return AppConfig(
            rnastructure_exe_dir=str(raw.get("rnastructure_exe_dir", defaults.rnastructure_exe_dir)),
            primer_structure_engine=engine,
            primer_structure_temp_c=float(raw.get("primer_structure_temp_c", defaults.primer_structure_temp_c)),
            rna_default_temp_c=float(raw.get("rna_default_temp_c", defaults.rna_default_temp_c)),
            rna_default_mode=str(raw.get("rna_default_mode", defaults.rna_default_mode)),
        )
    except Exception:
        return AppConfig()


def save_config(config: AppConfig) -> bool:
    """設定ファイルを保存する"""
    path = get_config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as f:
            json.dump(asdict(config), f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


def _resolve_tool_path(exe_dir: Path, tool_name: str) -> Optional[Path]:
    """ディレクトリ内から指定ツール実行ファイル (.exe または拡張子なし) を探す（SMP並列版優先）"""
    candidates: List[Path] = []
    if tool_name in SMP_CAPABLE_TOOLS:
        candidates.extend(
            [
                exe_dir / f"{tool_name}-smp.exe",
                exe_dir / f"{tool_name}-smp",
                exe_dir / f"{tool_name.lower()}-smp.exe",
                exe_dir / f"{tool_name.lower()}-smp",
            ]
        )
    candidates.extend(
        [
            exe_dir / f"{tool_name}.exe",
            exe_dir / tool_name,
            exe_dir / f"{tool_name.lower()}.exe",
            exe_dir / tool_name.lower(),
        ]
    )
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _resolve_data_tables(exe_dir: Path) -> Optional[Path]:
    """exe_dir に対応する data_tables ディレクトリを探索する"""
    candidates = [
        exe_dir.parent / "data_tables",
        exe_dir / "data_tables",
    ]
    env_datapath = os.environ.get("DATAPATH", "").strip()
    if env_datapath:
        candidates.append(Path(env_datapath))

    for cand in candidates:
        if cand.is_dir():
            return cand
    return None


def _parse_version_output(output: str) -> str:
    """Fold --version 等の標準出力・標準エラー文字列からバージョン番号を抽出する"""
    if not output:
        return ""
    m = re.search(r"Version\s+([0-9]+(?:\.[0-9]+)*)", output, re.IGNORECASE)
    return m.group(1) if m else ""


def _probe_rnastructure_version(fold_path: Optional[Path]) -> str:
    """Fold バイナリを実行して RNAstructure のバージョン番号を取得する"""
    if fold_path is None or not fold_path.is_file():
        return ""
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [str(fold_path), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3.0,
            creationflags=creationflags,
        )
        combined = f"{proc.stdout or ''}\n{proc.stderr or ''}"
        return _parse_version_output(combined)
    except Exception:
        return ""


def _dedupe_paths(paths: List[Path]) -> List[Path]:
    """順序を維持したまま大文字小文字非区別でパス重複を除去する"""
    unique: List[Path] = []
    seen = set()
    for p in paths:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def _configured_candidate_dirs(configured_dir: str) -> List[Path]:
    """ユーザー指定フォルダ直下・exe・1階層下サブフォルダを探索候補として列挙する"""
    cfg_str = (configured_dir or "").strip()
    if not cfg_str:
        return []
    cfg_path = Path(cfg_str)
    candidates: List[Path] = [cfg_path, cfg_path / "exe"]
    if cfg_path.is_dir():
        try:
            for sub in sorted(cfg_path.iterdir()):
                if sub.is_dir():
                    candidates.append(sub / "exe")
                    candidates.append(sub)
        except OSError:
            pass
    return _dedupe_paths(candidates)


def _candidate_exe_dirs(configured_dir: str = "") -> List[Path]:
    """優先順に RNAstructure の exe 候補ディレクトリを列挙する"""
    candidates: List[Path] = _configured_candidate_dirs(configured_dir)

    base = app_base_dir()
    candidates.append(base / "bin" / "rnastructure" / "exe")
    candidates.append(base / "bin" / "rnastructure")

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp_path = Path(meipass)
        candidates.append(mp_path / "bin" / "rnastructure" / "exe")
        candidates.append(mp_path / "bin" / "rnastructure")

    candidates.append(base / "_internal" / "bin" / "rnastructure" / "exe")
    candidates.append(base / "_internal" / "bin" / "rnastructure")

    env_path = os.environ.get("RNASTRUCTURE_PATH", "").strip()
    if env_path:
        env_p = Path(env_path)
        candidates.append(env_p)
        candidates.append(env_p / "exe")

    candidates.extend(
        [
            Path(r"C:\Program Files\RNAstructure\exe"),
            Path(r"C:\Program Files (x86)\RNAstructure\exe"),
            Path(r"C:\Program Files\RNAstructure"),
            Path(r"C:\Program Files (x86)\RNAstructure"),
        ]
    )

    which_fold = shutil.which("Fold") or shutil.which("Fold.exe")
    if which_fold:
        candidates.append(Path(which_fold).resolve().parent)

    return _dedupe_paths(candidates)


def _inspect_exe_dir(exe_dir: Path) -> Optional[RNAstructureStatus]:
    """単一ディレクトリ内の RNAstructure ツール群と data_tables を検証する"""
    if not exe_dir.is_dir():
        return None

    found_tools: Dict[str, Path] = {}
    missing_tools: List[str] = []

    for tool in CORE_TOOLS:
        resolved = _resolve_tool_path(exe_dir, tool)
        if resolved is not None:
            found_tools[tool] = resolved
        else:
            missing_tools.append(tool)

    for tool in OPTIONAL_TOOLS:
        resolved = _resolve_tool_path(exe_dir, tool)
        if resolved is not None:
            found_tools[tool] = resolved

    if not found_tools:
        return None

    data_tables_dir = _resolve_data_tables(exe_dir)
    if not missing_tools and data_tables_dir is not None:
        return RNAstructureStatus(
            available=True,
            exe_dir=exe_dir,
            data_tables_dir=data_tables_dir,
            found_tools=found_tools,
            missing_tools=[],
            message=f"利用可能 ({exe_dir})",
        )

    reason_parts = []
    if missing_tools:
        reason_parts.append(f"必須ツール不足: {', '.join(missing_tools)}")
    if data_tables_dir is None:
        reason_parts.append("data_tables フォルダが見つかりません")

    return RNAstructureStatus(
        available=False,
        exe_dir=exe_dir,
        data_tables_dir=data_tables_dir,
        found_tools=found_tools,
        missing_tools=missing_tools,
        message=" / ".join(reason_parts),
    )


def detect_rnastructure(configured_dir: str = "") -> RNAstructureStatus:
    """
    RNAstructure の実行ファイルと data_tables を探索し、利用可否・適用パス・バージョンを返す。
    """
    cfg_str = (configured_dir or "").strip()
    cfg_failure_reason = ""
    best_partial: Optional[RNAstructureStatus] = None

    if cfg_str:
        cfg_path = Path(cfg_str)
        best_cfg_partial: Optional[RNAstructureStatus] = None
        for exe_dir in _configured_candidate_dirs(cfg_str):
            st = _inspect_exe_dir(exe_dir)
            if st is None:
                continue
            if st.available:
                st.version = _probe_rnastructure_version(st.found_tools.get("Fold"))
                st.configured_dir = cfg_str
                st.using_configured_dir = True
                st.fallback_warning = ""
                return st
            if best_cfg_partial is None or len(st.found_tools) > len(best_cfg_partial.found_tools):
                best_cfg_partial = st
            if best_partial is None or len(st.found_tools) > len(best_partial.found_tools):
                best_partial = st

        if not cfg_path.exists():
            cfg_failure_reason = "指定フォルダが存在しません"
        elif not cfg_path.is_dir():
            cfg_failure_reason = "指定パスがディレクトリではありません"
        elif best_cfg_partial is not None:
            cfg_failure_reason = best_cfg_partial.message
        else:
            cfg_failure_reason = "RNAstructure CLI 実行ファイル (Fold.exe 等) が見つかりません"

    for exe_dir in _candidate_exe_dirs(""):
        st = _inspect_exe_dir(exe_dir)
        if st is None:
            continue
        if st.available:
            st.version = _probe_rnastructure_version(st.found_tools.get("Fold"))
            st.configured_dir = cfg_str
            st.using_configured_dir = False
            if cfg_str:
                st.fallback_warning = (
                    f"指定フォルダ ({cfg_str}) で検出できなかったため ({cfg_failure_reason})、"
                    f"自動検出パス ({st.exe_dir}) にフォールバックしました。"
                )
            return st
        if best_partial is None or len(st.found_tools) > len(best_partial.found_tools):
            best_partial = st

    if best_partial is not None:
        best_partial.configured_dir = cfg_str
        best_partial.using_configured_dir = False
        if cfg_str and cfg_failure_reason:
            best_partial.fallback_warning = f"指定フォルダ ({cfg_str}): {cfg_failure_reason}"
        return best_partial

    return RNAstructureStatus(
        available=False,
        exe_dir=None,
        data_tables_dir=None,
        found_tools={},
        missing_tools=list(CORE_TOOLS),
        message="RNAstructure が見つかりません。上部メニュー「設定 → 外部ツール設定」からフォルダを指定してください。",
        version="",
        configured_dir=cfg_str,
        using_configured_dir=False,
        fallback_warning=f"指定フォルダ ({cfg_str}): {cfg_failure_reason}" if cfg_str and cfg_failure_reason else "",
    )
