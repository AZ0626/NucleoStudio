# ==============================================================================
# NucleoStudio - core/pcr_designer.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from typing import List, Tuple, Dict, Any, Optional
from core.dna_utils import DnaUtils
from core.sequence_utils import clean_sequence


def find_core_alignment(template: str, target: str, min_len: int = 15) -> Tuple[int, int, int]:
    """
    Template配列とTarget配列の間の最長共通部分文字列（コア領域）を同定する。
    大文字で完全一致する最長の領域を探索する。

    Args:
        template (str): 初期鋳型DNA配列
        target (str): 最終目的DNA配列
        min_len (int): 最小コア領域長

    Returns:
        Tuple[int, int, int]: (template上の一致開始インデックス, target上の一致開始インデックス, 一致長)
                             見つからない場合は (-1, -1, 0)
    """
    t_clean, _ = clean_sequence(template)
    target_clean, _ = clean_sequence(target)

    t_len = len(t_clean)
    q_len = len(target_clean)

    best_t = -1
    best_q = -1
    best_len = 0

    # 長い方から順に一致する部分文字列を探す
    for length in range(q_len, min_len - 1, -1):
        for q_start in range(q_len - length + 1):
            sub = target_clean[q_start : q_start + length]
            t_start = t_clean.find(sub)
            if t_start != -1:
                return t_start, q_start, length

    return -1, -1, 0


def calc_optimal_annealing_len(seq: str, start_from_5c: bool = True, target_tm: float = 60.0) -> int:
    """
    与えられた配列の端から、目標Tm値（デフォルト60℃）に最も近くなるような
    最適なアニーリング部分の塩基長を決定する。

    Args:
        seq (str): 探索対象の塩基配列
        start_from_5c (bool): 5'側（左から）探索するか、3'側（右から）探索するか
        target_tm (float): 目標Tm値

    Returns:
        int: 最適なアニーリング長さ（通常 18〜30bp）
    """
    best_len = 20
    min_diff = 999.0

    # 通常のプライマーアニーリング長 18 〜 30bp で探索
    for length in range(18, 31):
        if length > len(seq):
            break

        if start_from_5c:
            sub_seq = seq[:length]
        else:
            sub_seq = seq[-length:]

        # Tm値を計算 (DnaUtils.calculate_tm)
        tm = DnaUtils.calculate_tm(sub_seq)
        diff = abs(tm - target_tm)

        if diff < min_diff:
            min_diff = diff
            best_len = length

    return best_len


def design_pcr_steps(
    template: str, target: str, max_intermediate_primer_len: int = 80, target_tm: float = 60.0
) -> Dict[str, Any]:
    """
    初期鋳型DNAと最終目的DNAから、制約条件を満たす多段階PCRステップ（プライマー設計含む）を自動設計する。

    制約条件:
    1. Final PCR (最終段階): プライマー長30mer以下、付加配列なし。
    2. 中間段階: プライマー長 max_intermediate_primer_len 未満、アニーリング部 + 5'付加配列。

    Args:
        template (str): 初期鋳型DNA配列
        target (str): 最終目的DNA配列
        max_intermediate_primer_len (int): 中間ステージの最大プライマー長 (デフォルト 80mer)
        target_tm (float): 目標Tm値

    Returns:
        Dict[str, Any]: 設計結果 (success, stages, message 等)
    """
    t_clean, t_ns = clean_sequence(template)
    tg_clean, tg_ns = clean_sequence(target)

    if not t_clean or not tg_clean:
        return {"success": False, "error": "入力された配列が空であるか、不正です。"}

    # 1. コア領域の探索
    t_start, tg_start, core_len = find_core_alignment(t_clean, tg_clean)

    if core_len == 0:
        return {
            "success": False,
            "error": "初期鋳型DNAと最終目的DNAの間に共通領域が見つかりません。\n配列が正しいか確認してください。",
        }

    # コア領域
    core_seq = tg_clean[tg_start : tg_start + core_len]

    # 左側（5'）および右側（3'）の必要な付加配列
    left_overhang = tg_clean[:tg_start]
    right_overhang = tg_clean[tg_start + core_len :]

    # すべての付加配列がすでに初期鋳型に含まれている（付加配列長がゼロ）場合は、
    # 1ステップの通常のPCR（付加配列なし）で増幅可能
    if len(left_overhang) == 0 and len(right_overhang) == 0:
        # Final PCR のみで完了
        fwd_len = calc_optimal_annealing_len(core_seq, start_from_5c=True, target_tm=target_tm)
        rev_len = calc_optimal_annealing_len(core_seq, start_from_5c=False, target_tm=target_tm)
        
        fwd_primer = core_seq[:fwd_len]
        rev_primer_rc = core_seq[-rev_len:]
        rev_primer = DnaUtils.get_reverse_complement(rev_primer_rc)

        return {
            "success": True,
            "message": "初期鋳型に目的配列がすべて含まれているため、1段階の通常のPCRで増幅可能です。",
            "stages": [
                {
                    "stage": 1,
                    "type": "Final PCR",
                    "fwd_primer": fwd_primer,
                    "fwd_len": len(fwd_primer),
                    "fwd_tm": DnaUtils.calculate_tm(fwd_primer),
                    "rev_primer": rev_primer,
                    "rev_len": len(rev_primer),
                    "rev_tm": DnaUtils.calculate_tm(rev_primer),
                    "description": "初期鋳型から目的領域を直接増幅します (付加配列なし)。",
                }
            ],
        }

    # --- 中間ステージの設計 (バックワードではなく、フォワードで付加配列を積み上げていく方が直感的) ---
    # 初期状態：現在の産物配列はコア領域 (コア配列) とする。
    # 段階的に両端にオーバーハングを足していき、最終的に tg_clean (目的配列) に到達させる。
    current_product = core_seq
    
    stages = []
    stage_idx = 1

    # まだ付加されていない残りのオーバーハング
    rem_left = left_overhang
    rem_right = right_overhang

    while len(rem_left) > 0 or len(rem_right) > 0:
        # 中間ステージのプライマーを設計する
        # 各プライマーの構成: [新しく付加する5'配列] + [現在のアニーリング対象(現在の産物の両端)へのアニーリング部分]
        
        # 1. アニーリング部の長さを計算 (目標Tmを満たす長さ)
        fwd_ann_len = calc_optimal_annealing_len(current_product, start_from_5c=True, target_tm=target_tm)
        rev_ann_len = calc_optimal_annealing_len(current_product, start_from_5c=False, target_tm=target_tm)
        
        fwd_ann_seq = current_product[:fwd_ann_len]
        rev_ann_seq_sense = current_product[-rev_ann_len:]

        # 2. 今回付加できる5'オーバーハングの長さを計算 (100mer未満制限)
        # Fwd側
        max_fwd_oh_len = max_intermediate_primer_len - fwd_ann_len - 5  # 安全マージン
        fwd_oh_to_add = rem_left[-max_fwd_oh_len:] if len(rem_left) > max_fwd_oh_len else rem_left
        
        # Rev側 (オーバーハングは目的配列の右端から逆相補鎖で付加されるが、
        # ここではフォワードで考えるので、目的配列の右端 overhang から切り出す)
        max_rev_oh_len = max_intermediate_primer_len - rev_ann_len - 5
        rev_oh_to_add = rem_right[:max_rev_oh_len] if len(rem_right) > max_rev_oh_len else rem_right

        # 3. プライマー配列の構築
        fwd_primer = fwd_oh_to_add + fwd_ann_seq
        
        # Revプライマーは、「アニーリング部 (Sense) + 付加配列 (Sense)」全体の逆相補鎖
        rev_primer_full_seq_sense = rev_ann_seq_sense + rev_oh_to_add
        rev_primer = DnaUtils.get_reverse_complement(rev_primer_full_seq_sense)

        # 4. 中間産物の更新
        # 今回の増幅による新規産物
        current_product = fwd_oh_to_add + current_product + rev_oh_to_add

        # 残りオーバーハングの更新
        rem_left = rem_left[:-len(fwd_oh_to_add)] if len(fwd_oh_to_add) > 0 else rem_left
        rem_right = rem_right[len(rev_oh_to_add):] if len(rev_oh_to_add) > 0 else rem_right

        stages.append({
            "stage": stage_idx,
            "type": "Intermediate PCR",
            "fwd_primer": fwd_primer,
            "fwd_len": len(fwd_primer),
            "fwd_tm": DnaUtils.calculate_tm(fwd_ann_seq),  # アニーリング部のTm
            "rev_primer": rev_primer,
            "rev_len": len(rev_primer),
            "rev_tm": DnaUtils.calculate_tm(rev_ann_seq_sense),  # アニーリング部のTm
            "description": f"テンプレートの両端に左側 {len(fwd_oh_to_add)}bp, 右側 {len(rev_oh_to_add)}bp を付加します。",
        })
        
        stage_idx += 1

    # --- 最終ステージ (Final PCR) ---
    # すべての付加配列が中間ステージで追加された後、
    # 最後に目的産物 (tg_clean) を完璧に切り出すための Final PCR を追加する。
    # この最終プライマーは付加配列を含まず (100%アニーリング)、長さは30mer以下。
    
    final_fwd_len = calc_optimal_annealing_len(tg_clean, start_from_5c=True, target_tm=target_tm)
    final_rev_len = calc_optimal_annealing_len(tg_clean, start_from_5c=False, target_tm=target_tm)
    
    # 30mer以下にクリップ
    final_fwd_len = min(final_fwd_len, 30)
    final_rev_len = min(final_rev_len, 30)

    final_fwd_primer = tg_clean[:final_fwd_len]
    final_rev_primer_rc = tg_clean[-final_rev_len:]
    final_rev_primer = DnaUtils.get_reverse_complement(final_rev_primer_rc)

    stages.append({
        "stage": stage_idx,
        "type": "Final PCR",
        "fwd_primer": final_fwd_primer,
        "fwd_len": len(final_fwd_primer),
        "fwd_tm": DnaUtils.calculate_tm(final_fwd_primer),
        "rev_primer": final_rev_primer,
        "rev_len": len(final_rev_primer),
        "rev_tm": DnaUtils.calculate_tm(final_rev_primer),
        "description": "付加配列が完了した産物から、目的の最終配列のみを30mer以下のプライマーで高純度に増幅します。",
    })

    return {
        "success": True,
        "stages": stages,
        "core_len": core_len,
        "left_overhang_len": len(left_overhang),
        "right_overhang_len": len(right_overhang),
        "message": f"多段階PCRの設計に成功しました。(全 {len(stages)} ステージ)",
    }
