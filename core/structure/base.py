# ==============================================================================
# NucleoStudio - core/structure/base.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

from typing import Optional, Protocol

from core.structure.models import (
    DimerResult,
    FoldingConstraint,
    FoldingMode,
    FoldResult,
    NucleicAcidType,
)


class StructureEngine(Protocol):
    """核酸二次構造・複合体予測エンジンの共通インターフェース"""

    name: str

    def is_available(self) -> bool:
        """エンジンが現在の環境で利用可能かどうかを返す"""
        ...

    def fold_single(
        self,
        sequence: str,
        nucleic_acid: NucleicAcidType = NucleicAcidType.RNA,
        mode: FoldingMode = FoldingMode.PROBKNOT,
        temperature_c: float = 25.0,
        constraint: Optional[FoldingConstraint] = None,
        compute_probs: bool = True,
        render_svg: bool = True,
    ) -> FoldResult:
        """単鎖の二次構造を予測する"""
        ...

    def fold_dimer(
        self,
        seq1: str,
        seq2: str,
        nucleic_acid: NucleicAcidType = NucleicAcidType.DNA,
        temperature_c: float = 55.0,
        render_svg: bool = True,
    ) -> DimerResult:
        """2 鎖の複合体（ホモ/ヘテロダイマー）を予測する"""
        ...
