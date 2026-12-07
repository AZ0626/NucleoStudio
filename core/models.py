# ==============================================================================
# NucleoStudio - core/models.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class ValidationResult:
    """検証結果を保持するデータクラス"""

    is_valid: bool  # 合格ならTrue
    message: str  # 表示用メッセージ
    category: str  # 検査項目名
    detail: List[str] = field(default_factory=list)  # 詳細情報


@dataclass
class MatchInfo:
    """マッチ情報を保持するデータクラス"""

    seq: str  # マッチした配列
    start: int  # マッチした配列の開始位置
    end: int  # マッチした配列の終了位置
    length: int  # マッチした配列の長さ
    offset: int  # マッチした配列のオフセット
    match_range: Tuple[int, int]  # マッチした配列の範囲


@dataclass
class SecondaryStructure:
    """二次構造の情報を保持するデータクラス"""

    category_name: str  # 二次構造のカテゴリ名
    primer: str  # 二次構造を形成するプライマー (Fwd or Rev)
    message: str  # 表示用メッセージ
    structure: str  # 二次構造の構造 (ASCII / Dot-Bracket)
    is_valid: bool = False  # 合格ならTrue
    engine: str = "primer3"  # 使用した予測エンジン名
    dot_bracket: str = ""  # Dot-Bracket 表記
    seq1: str = ""  # 鎖1配列 (GUI 可視化用)
    seq2: str = ""  # 鎖2配列 (ダイマー可視化用)
    pairs: List[Tuple[int, int]] = field(default_factory=list)  # (i, j) 1-based ペアリスト
    strand_break: Optional[int] = None  # 2鎖区切り位置
    raw_svg: str = ""  # draw --svg 出力の原本 SVG


@dataclass
class VisualizationData:
    """可視化用に収集するデータ"""

    template_seq: str = ""
    fwd_primer: str = ""
    rev_primer: str = ""

    # ハイブリ配列
    fwd_hybrid: str = ""
    rev_hybrid: str = ""

    # PCR産物
    amplicon_seq: str = ""

    # 辞書のリストに変更 (元のコードではDictがAppendされていたため、型アノテーションを実態に合わせて修正)
    fwd_ns_sense: List[Dict[str, Any]] = field(
        default_factory=list
    )  # Sense鎖に非特異的に結合するFwd primerの部分配列
    fwd_ns_anti: List[Dict[str, Any]] = field(
        default_factory=list
    )  # AntiSense鎖に非特異的に結合するFwd primerの部分配列
    rev_ns_sense: List[Dict[str, Any]] = field(
        default_factory=list
    )  # Sense鎖に非特異的に結合するRev primerの部分配列
    rev_ns_anti: List[Dict[str, Any]] = field(
        default_factory=list
    )  # AntiSense鎖に非特異的に結合するRev primerの部分配列

    # PCR産物特異性用
    fwd_ns_amplicon_sense: List[Dict[str, Any]] = field(
        default_factory=list
    )  # PCR産物のSense鎖に特異的に結合するFwd primerの部分配列
    fwd_ns_amplicon_anti: List[Dict[str, Any]] = field(
        default_factory=list
    )  # PCR産物のAntiSense鎖に特異的に結合するFwd primerの部分配列
    rev_ns_amplicon_sense: List[Dict[str, Any]] = field(
        default_factory=list
    )  # PCR産物のSense鎖に特異的に結合するRev primerの部分配列
    rev_ns_amplicon_anti: List[Dict[str, Any]] = field(
        default_factory=list
    )  # PCR産物のAntiSense鎖に特異的に結合するRev primerの部分配列

    # 二次構造の警告データ(HTML可視化用)
    thermo_warnings: List[SecondaryStructure] = field(default_factory=list)
