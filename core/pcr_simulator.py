# ==============================================================================
# NucleoStudio - core/pcr_simulator.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from typing import List, Tuple, Dict, Any, Optional
from core.dna_utils import DnaUtils
from core.sequence_utils import clean_sequence


def find_annealing_site(
    template: str, primer_seq: str, is_reverse_primer: bool = False, min_match_len: int = 10
) -> Tuple[int, int]:
    """
    プライマーの3'末端側がテンプレートのどこにアニーリングするかを探す。
    5'末端に付加配列がある場合を考慮し、5'側をトリミングしながら検索する。

    Args:
        template (str): テンプレート配列
        primer_seq (str): プライマー配列
        is_reverse_primer (bool): Reverseプライマーか否か
        min_match_len (int): 最小アニーリングマッチ塩基長

    Returns:
        Tuple[int, int]: (テンプレート上の開始インデックス, アニーリングした長さ)
                         見つからない場合は (-1, 0)
    """
    template_upper, _ = clean_sequence(template)
    primer_upper, _ = clean_sequence(primer_seq)

    primer_len = len(primer_upper)

    # プライマーの5'側を0文字から順に削って、残りの3'側がマッチするか確認
    # 例: "Ext+Anneal" -> "xt+Anneal" ... -> "Anneal"
    for i in range(primer_len - min_match_len + 1):
        # 検索対象となる3'側の配列候補
        search_candidate = primer_upper[i:]

        # Reverse Primerの場合は、テンプレート(Sense鎖)上では「逆相補鎖」として存在する
        if is_reverse_primer:
            query_seq = DnaUtils.get_reverse_complement(search_candidate)
        else:
            query_seq = search_candidate

        # テンプレート内を検索
        start_index = template_upper.find(query_seq)

        if start_index != -1:
            # 見つかった場合、その位置とアニーリングした長さを返す
            return start_index, len(query_seq)

    return -1, 0


def simulate_pcr_stage(
    current_template: str, fwd_primer: str, rev_primer: str, stage_num: int
) -> Dict[str, Any]:
    """
    1回分のPCR反応をシミュレートする（伸長を考慮）。

    Args:
        current_template (str): 現在のテンプレート配列
        fwd_primer (str): Forwardプライマー配列
        rev_primer (str): Reverseプライマー配列
        stage_num (int): 現在のステージ番号

    Returns:
        Dict[str, Any]: シミュレーション結果の情報
    """
    template_clean, _ = clean_sequence(current_template)
    fwd_clean, _ = clean_sequence(fwd_primer)
    rev_clean, _ = clean_sequence(rev_primer)

    # 1. Forward Primerのアニーリング位置を探す
    f_start, f_anneal_len = find_annealing_site(template_clean, fwd_clean, is_reverse_primer=False)

    # 2. Reverse Primerのアニーリング位置を探す
    r_start, r_anneal_len = find_annealing_site(template_clean, rev_clean, is_reverse_primer=True)

    # エラーチェック
    if f_start == -1:
        return {
            "success": False,
            "error_message": f"Stage {stage_num}: Forward Primerがテンプレートにアニーリングしません（3'末端不一致）。",
        }
    if r_start == -1:
        return {
            "success": False,
            "error_message": f"Stage {stage_num}: Reverse Primerがテンプレートにアニーリングしません（3'末端不一致）。",
        }

    # 位置関係の計算
    # Forwardのアニーリング終了位置（テンプレート上）
    f_end_on_template = f_start + f_anneal_len

    # 方向チェック
    if f_start >= r_start:
        return {
            "success": False,
            "error_message": f"Stage {stage_num}: プライマーの位置関係が不適切です。ForwardがReverseより下流、または重複しています。",
        }

    # 3. 新しいPCR産物の構築
    # (A) Forward Primerの全配列（5'付加配列含む）
    # (B) テンプレートの挟まれた領域（Forwardアニーリング終点 〜 Reverseアニーリング始点）
    # (C) Reverse Primerの全配列の逆相補鎖（5'付加配列含む）

    middle_region = template_clean[f_end_on_template:r_start]
    rev_primer_rc = DnaUtils.get_reverse_complement(rev_clean)

    new_product = fwd_clean + middle_region + rev_primer_rc

    return {
        "success": True,
        "product": new_product,
        "fwd_start": f_start,
        "fwd_anneal_len": f_anneal_len,
        "rev_start": r_start,
        "rev_anneal_len": r_anneal_len,
    }


def simulate_multi_stage_pcr(
    initial_template: str, primers_list: List[Tuple[str, str]]
) -> List[Dict[str, Any]]:
    """
    多段階PCR反応をシミュレートする。

    Args:
        initial_template (str): 初期鋳型DNA配列
        primers_list (List[Tuple[str, str]]): 各ステージのプライマー対のリスト [(Fwd, Rev)]

    Returns:
        List[Dict[str, Any]]: 各ステージのシミュレーション結果のリスト
    """
    results = []
    current_template, _ = clean_sequence(initial_template)

    for i, (fwd, rev) in enumerate(primers_list, 1):
        stage_res = simulate_pcr_stage(current_template, fwd, rev, i)
        stage_res["stage"] = i
        stage_res["fwd_primer"] = fwd
        stage_res["rev_primer"] = rev
        results.append(stage_res)

        if not stage_res["success"]:
            # 失敗した時点でシミュレーションを中断
            break

        current_template = stage_res["product"]

    return results
