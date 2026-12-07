# ==============================================================================
# NucleoStudio - core/dna_utils.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================


class DnaUtils:
    """DNA配列操作"""

    @staticmethod
    def get_reverse_complement(seq: str) -> str:
        """DNA配列の逆相補鎖を返す"""
        complement = {"A": "T", "T": "A", "G": "C", "C": "G"}
        return "".join(complement.get(base, base) for base in reversed(seq))

    # 古いcalculate_tmは後方互換性や一部で使用されている可能性があるため残しつつ、
    # 基本的にはThermodynamicsChecker.calc_tmを利用します。
    @staticmethod
    def calculate_tm(seq: str) -> float:
        """DNA配列のTMを計算する (簡易版)"""
        if not seq:
            return 0.0
        gc_count = seq.count("G") + seq.count("C")
        return 64.9 + 41 * (gc_count / len(seq)) - 610 / (len(seq) + 16)
