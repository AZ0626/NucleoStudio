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
import shutil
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


def _candidate_exe_dirs(configured_dir: str = "") -> List[Path]:
    """優先順に RNAstructure の exe 候補ディレクトリを列挙する"""
    candidates: List[Path] = []
    if configured_dir and configured_dir.strip():
        cfg_path = Path(configured_dir.strip())
        candidates.append(cfg_path)
        candidates.append(cfg_path / "exe")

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

    # 重複排除しつつ順序維持
    unique: List[Path] = []
    seen = set()
    for p in candidates:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def detect_rnastructure(configured_dir: str = "") -> RNAstructureStatus:
    """
    RNAstructure の実行ファイルと data_tables を探索し、利用可否を返す。
    """
    best_partial: Optional[RNAstructureStatus] = None

    for exe_dir in _candidate_exe_dirs(configured_dir):
        if not exe_dir.is_dir():
            continue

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
            continue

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

        partial = RNAstructureStatus(
            available=False,
            exe_dir=exe_dir,
            data_tables_dir=data_tables_dir,
            found_tools=found_tools,
            missing_tools=missing_tools,
            message=" / ".join(reason_parts),
        )
        if best_partial is None or len(found_tools) > len(best_partial.found_tools):
            best_partial = partial

    if best_partial is not None:
        return best_partial

    return RNAstructureStatus(
        available=False,
        exe_dir=None,
        data_tables_dir=None,
        found_tools={},
        missing_tools=list(CORE_TOOLS),
        message="RNAstructure が見つかりません。上部メニュー「設定 → 外部ツール設定」からフォルダを指定してください。",
    )
