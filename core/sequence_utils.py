# ==============================================================================
# NucleoStudio - core/sequence_utils.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

# Sense鎖 5'→3' の -17〜-1 プロモーターコア配列（直後の塩基が +1 転写開始点）
PROMOTER_DEFINITIONS: Dict[str, str] = {
    "T7": "TAATACGACTCACTATA",
    "SP6": "ATTTAGGTGACACTATA",
    "T3": "AATTAACCCTCACTAAA",
}


@dataclass
class TranscriptionResult:
    """プロモーター認識対応の転写結果"""

    rna_sequence: str
    promoter_used: bool
    promoter_name: Optional[str] = None
    promoter_start: Optional[int] = None
    promoter_end: Optional[int] = None
    tss_position: Optional[int] = None
    note: str = ""

# RNAコドンとアミノ酸の対応表（コドンテーブル）
# アミノ酸は1文字表記で表す（終止コドンは '_'）
CODON_TABLE = {
    "AUU": "I", "AUC": "I", "AUA": "I",                                     # イソロイシン
    "CUU": "L", "CUC": "L", "CUA": "L", "CUG": "L", "UUA": "L", "UUG": "L", # ロイシン
    "GUU": "V", "GUC": "V", "GUA": "V", "GUG": "V",                         # バリン
    "UUU": "F", "UUC": "F",                                                 # フェニルアラニン
    "AUG": "M",                                                             # メチオニン (開始コドン)
    "UGU": "C", "UGC": "C",                                                 # システイン
    "GCU": "A", "GCC": "A", "GCA": "A", "GCG": "A",                         # アラニン
    "GGU": "G", "GGC": "G", "GGA": "G", "GGG": "G",                         # グリシン
    "CCU": "P", "CCC": "P", "CCA": "P", "CCG": "P",                         # プロリン
    "ACU": "T", "ACC": "T", "ACA": "T", "ACG": "T",                         # トレオニン
    "UCU": "S", "UCC": "S", "UCA": "S", "UCG": "S", "AGU": "S", "AGC": "S", # セリン
    "UAU": "Y", "UAC": "Y",                                                 # チロシン
    "UGG": "W",                                                             # トリプトファン
    "CAA": "Q", "CAG": "Q",                                                 # グルタミン
    "AAU": "N", "AAC": "N",                                                 # アスパラギン
    "CAU": "H", "CAC": "H",                                                 # ヒスチジン
    "GAA": "E", "GAG": "E",                                                 # グルタミン酸
    "GAU": "D", "GAC": "D",                                                 # アスパラギン酸
    "AAA": "K", "AAG": "K",                                                 # リシン
    "CGU": "R", "CGC": "R", "CGA": "R", "CGG": "R", "AGA": "R", "AGG": "R", # アルギニン
    "UAA": "_", "UAG": "_", "UGA": "_",                                     # 終止コドン
}


def clean_sequence(text: str) -> Tuple[str, List[str]]:
    """
    入力された配列から空白文字やWordのコメントタグ([AA1.1]等)を除去し、大文字化する。
    また、標準塩基 (A, T, G, C, U) 以外の文字が含まれている場合は、そのユニークな文字のリストを返す。

    Args:
        text (str): 入力塩基配列

    Returns:
        Tuple[str, List[str]]: (クリーンアップされた配列, 非標準文字のリスト)
    """
    # Wordのコメントタグ [...] を最短一致で削除
    remove_comment_tag = re.sub(r"\[.*?\]", "", text)
    # 空白・改行文字などをすべて除去
    remove_whitespace = "".join(remove_comment_tag.split())
    cleaned = remove_whitespace.upper()

    # 標準塩基 (A, T, G, C, U) 以外の文字を抽出
    non_standard = sorted(list({char for char in cleaned if char not in "ATGCU"}))

    return cleaned, non_standard


def transcription(dna_sequence: str) -> str:
    """
    DNA配列をRNA配列に転写する。
    クリーンアップ後に 'T' を 'U' に置換する。

    Args:
        dna_sequence (str): DNA配列

    Returns:
        str: 転写されたRNA配列
    """
    cleaned, _ = clean_sequence(dna_sequence)
    return cleaned.replace("T", "U")


def transcribe_dna(dna_sequence: str, use_promoter: bool = True) -> TranscriptionResult:
    """
    DNA配列をRNA配列に転写する。
    use_promoter=True の場合、T7/SP6/T3 プロモーター配列を認識し +1 転写開始点以降を抽出する。
    プロモーターが見つからない場合や use_promoter=False の場合は全長を T→U 変換する。
    """
    cleaned, _ = clean_sequence(dna_sequence)
    dna_for_match = cleaned.replace("U", "T")
    if not dna_for_match:
        return TranscriptionResult(
            rna_sequence="",
            promoter_used=False,
            note="空の配列です",
        )

    if not use_promoter:
        return TranscriptionResult(
            rna_sequence=dna_for_match.replace("T", "U"),
            promoter_used=False,
            note="全長 T→U 変換",
        )

    best_match: Optional[Tuple[int, int, str]] = None
    for name, motif in PROMOTER_DEFINITIONS.items():
        idx = dna_for_match.find(motif)
        if idx != -1:
            if best_match is None or idx < best_match[0]:
                best_match = (idx, idx + len(motif), name)

    if best_match is not None:
        start0, end0, name = best_match
        start1 = start0 + 1
        end1 = end0
        tss_pos = end0 + 1
        transcribed = dna_for_match[end0:]
        rna_seq = transcribed.replace("T", "U")
        if not transcribed:
            note = f"{name}プロモーター検出 (nt {start1}–{end1}) しましたが、+1以降の転写領域がありません。"
        else:
            note = f"{name}プロモーター検出 (nt {start1}–{end1}) → +1位置 (nt {tss_pos}) 以降を転写抽出"
        return TranscriptionResult(
            rna_sequence=rna_seq,
            promoter_used=True,
            promoter_name=name,
            promoter_start=start1,
            promoter_end=end1,
            tss_position=tss_pos,
            note=note,
        )

    return TranscriptionResult(
        rna_sequence=dna_for_match.replace("T", "U"),
        promoter_used=False,
        note="プロモーター (T7/SP6/T3) 未検出のため全長を T→U 変換しました",
    )


def translate_sequence(sequence: str) -> str:
    """
    DNAまたはRNAの塩基配列をアミノ酸配列に翻訳する。
    DNAの場合は自動的にRNAに転写してから翻訳を行う。

    Args:
        sequence (str): 塩基配列 (DNA or RNA)

    Returns:
        str: 翻訳されたアミノ酸配列

    Raises:
        ValueError: 開始コドン(AUG)が見つからない場合
    """
    cleaned, _ = clean_sequence(sequence)

    # 配列内に 'T' が含まれており 'U' が含まれていない場合はDNAとみなして転写する
    if "T" in cleaned and "U" not in cleaned:
        rna = cleaned.replace("T", "U")
    else:
        # すでにRNAであるか、両方含まれない場合はそのまま (ただしDNAベースでTがあればUにする)
        rna = cleaned.replace("T", "U")

    # 1. 開始コドン(AUG)を探す
    try:
        start_index = rna.index("AUG")
    except ValueError:
        raise ValueError("開始コドン(AUG)が見つかりません。")

    protein_sequence = ""
    # 2. 開始コドン以降の配列を3文字ずつに区切って処理
    for i in range(start_index, len(rna), 3):
        codon = rna[i : i + 3]

        # コドンが3文字未満になったら終了
        if len(codon) < 3:
            break

        # 3. コドンテーブルを使ってアミノ酸に変換
        amino_acid = CODON_TABLE.get(codon, "X")  # テーブルにないコドンは 'X' と表記

        # 4. 終止コドンなら翻訳を終了
        if amino_acid == "_":
            break

        protein_sequence += amino_acid

    return protein_sequence


def get_complement(sequence: str) -> str:
    """
    塩基配列の逆相補鎖（方向を反転し 5' -> 3' にしたもの）を返す。
    DNAの場合は T -> A, A -> T、RNAの場合は U -> A, A -> U に変換する。

    Args:
        sequence (str): 塩基配列 (DNA or RNA)

    Returns:
        str: 逆相補鎖配列
    """
    cleaned, _ = clean_sequence(sequence)

    # 配列内に 'U' が含まれる場合は RNA と判断し、A の対合相手を U とする
    # ただし、DNAとRNAが混ざっているようなケースや、通常DNAの場合を考慮して、
    # どちらにも対応できるようにする。
    is_rna = "U" in cleaned

    if is_rna:
        mapping = {"A": "U", "U": "A", "G": "C", "C": "G", "T": "A"}
    else:
        mapping = {"A": "T", "T": "A", "G": "C", "C": "G", "U": "A"}

    complement_seq = "".join(mapping.get(base, base) for base in cleaned)
    return complement_seq[::-1]
