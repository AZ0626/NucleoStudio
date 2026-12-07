# ==============================================================================
# NucleoStudio - core/structure/models.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Tuple


class CalculationCancelledError(RuntimeError):
    """ユーザーによる計算キャンセルを示す例外"""


class NucleicAcidType(Enum):
    """核酸種別と熱力学パラメータセット"""

    DNA = "dna"
    RNA = "rna"
    RNA_INVIVO = "rna_invivo"


class FoldingMode(Enum):
    """構造予測アルゴリズムのモード"""

    MFE = "mfe"
    MEA = "mea"
    PROBKNOT = "probknot"
    SHAPEKNOTS = "shapeknots"
    ALLSUB = "allsub"


@dataclass
class BasePair:
    """塩基対情報 (1-based index, 常に i < j)"""

    i: int
    j: int
    level: int = 0  # 0: 通常ネストペア, >=1: シュードノット交差ペア
    probability: Optional[float] = None


@dataclass
class RegionOfInterest:
    """注目領域 (ROI: 1-based closed [start, end])"""

    name: str
    start: int
    end: int
    color: str = "#ff9800"


@dataclass
class RoiAccessibility:
    """ROI ごとの露出度（一本鎖確率）および構造統計"""

    roi: RegionOfInterest
    mean_unpaired_prob: float
    mean_paired_prob: float
    pseudoknot_bases: int
    paired_bases_in_structure: int


@dataclass
class FoldingConstraint:
    """RNAstructure .con ファイル用の構造制約 (1-based index)"""

    single_stranded: List[int] = field(default_factory=list)
    double_stranded: List[int] = field(default_factory=list)
    forced_pairs: List[Tuple[int, int]] = field(default_factory=list)
    forbidden_pairs: List[Tuple[int, int]] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not (
            self.single_stranded
            or self.double_stranded
            or self.forced_pairs
            or self.forbidden_pairs
        )


@dataclass
class SvgNucleotide:
    """2D 構造描画用の塩基座標"""

    index: int  # 1-based
    base: str
    x: float
    y: float
    color: str = "#222222"


@dataclass
class SvgLine:
    """2D 構造描画用の線分（塩基対・骨格）"""

    x1: float
    y1: float
    x2: float
    y2: float
    color: str = "#666666"
    is_pair: bool = True
    width: float = 1.5


@dataclass
class SvgLayoutData:
    """GUI Canvas 描画および SVG 保存用の 2D レイアウトデータ"""

    width: float
    height: float
    nucleotides: List[SvgNucleotide] = field(default_factory=list)
    lines: List[SvgLine] = field(default_factory=list)
    raw_svg: str = ""
    is_fallback: bool = False


@dataclass
class CtStructure:
    """CT ファイル内の単一構造データ"""

    index: int
    sequence: str
    energy_kcal: Optional[float]
    pairs: List[BasePair]
    dot_bracket: str
    strand_break: Optional[int] = None
    title: str = ""


@dataclass
class FoldResult:
    """単鎖構造予測の結果"""

    sequence: str
    nucleic_acid: NucleicAcidType
    mode: FoldingMode
    temperature_c: float
    energy_kcal: Optional[float]
    dot_bracket: str
    pairs: List[BasePair]
    unpaired_probs: List[float] = field(default_factory=list)
    pair_probs: Dict[Tuple[int, int], float] = field(default_factory=dict)
    ct_content: str = ""
    svg_layout: Optional[SvgLayoutData] = None
    suboptimal_structures: List[CtStructure] = field(default_factory=list)
    engine_name: str = "RNAstructure"
    warnings: List[str] = field(default_factory=list)


@dataclass
class DimerResult:
    """2 鎖複合体 (ホモ/ヘテロダイマー・DNA-RNAハイブリッド) 予測の結果"""

    seq1: str
    seq2: str
    nucleic_acid: NucleicAcidType
    temperature_c: float
    energy_kcal: Optional[float]
    dot_bracket: str
    pairs: List[BasePair]
    intermolecular_pairs: List[BasePair]
    intramolecular_pairs_1: List[BasePair]
    intramolecular_pairs_2: List[BasePair]
    strand_break: int
    ct_content: str = ""
    svg_layout: Optional[SvgLayoutData] = None
    ascii_structure: str = ""
    engine_name: str = "RNAstructure"
    warnings: List[str] = field(default_factory=list)
    mode: FoldingMode = FoldingMode.MFE
    unpaired_probs: List[float] = field(default_factory=list)
    pair_probs: Dict[Tuple[int, int], float] = field(default_factory=dict)
    suboptimal_structures: List[CtStructure] = field(default_factory=list)
    strand1_type: str = ""
    strand2_type: str = ""


@dataclass
class RiboswitchComparisonResult:
    """リボスイッチ ON/OFF（無制約 vs 制約あり）の比較結果"""

    unconstrained: FoldResult
    constrained: FoldResult
    roi_unconstrained: List[RoiAccessibility] = field(default_factory=list)
    roi_constrained: List[RoiAccessibility] = field(default_factory=list)
    delta_dg_kcal: Optional[float] = None
