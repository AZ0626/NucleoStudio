# ==============================================================================
# NucleoStudio - core/structure/hybrid_folder.py
#
# DNA-RNA ハイブリッド複合体予測 (Sugimoto et al. 1995 Nearest-Neighbor モデル)
# RNAstructure data_tables の stackdr.dh / stackdr.ds / helixdr.dat と整合した
# ΔH / ΔS パラメータを用い、任意の反応温度で分子間ハイブリッドと各鎖分子内折畳みを評価する。
# ==============================================================================

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core.structure.ct_parser import (
    assign_pseudoknot_levels,
    format_dimer_ascii,
    pairs_to_dot_bracket,
)
from core.structure.models import (
    BasePair,
    CalculationCancelledError,
    CtStructure,
    DimerResult,
    FoldingConstraint,
    FoldingMode,
    NucleicAcidType,
)

# (r5->3 first, d3<-5 first, r5->3 second, d3<-5 second) -> (dH kcal/mol, dS eu)
# Sugimoto et al., Biochemistry 1995, 34, 11211-11216 (RNAstructure stackdr.dh / stackdr.ds)
_BUILTIN_HYBRID_STACKS: Dict[Tuple[str, str, str, str], Tuple[float, float]] = {
    # rAX / dUY
    ("A", "U", "A", "U"): (-7.8, -21.9),
    ("A", "U", "C", "G"): (-5.9, -12.3),
    ("A", "U", "G", "C"): (-9.1, -23.5),
    ("A", "U", "U", "A"): (-8.3, -23.9),
    # rCX / dGY
    ("C", "G", "A", "U"): (-9.0, -26.1),
    ("C", "G", "C", "G"): (-9.3, -23.2),
    ("C", "G", "G", "C"): (-16.3, -47.1),
    ("C", "G", "U", "A"): (-7.0, -19.7),
    # rGX / dCY
    ("G", "C", "A", "U"): (-5.5, -13.5),
    ("G", "C", "C", "G"): (-8.0, -17.1),
    ("G", "C", "G", "C"): (-12.8, -31.9),
    ("G", "C", "U", "A"): (-7.8, -21.6),
    # rUX / dAY
    ("U", "A", "A", "U"): (-7.8, -23.2),
    ("U", "A", "C", "G"): (-8.6, -22.9),
    ("U", "A", "G", "C"): (-10.4, -28.4),
    ("U", "A", "U", "A"): (-11.5, -36.4),
}

_BUILTIN_INIT_DH = 1.9
_BUILTIN_INIT_DS = -3.9
_BUILTIN_TERM_AU_DH = 0.0
_BUILTIN_TERM_AU_DS = 0.0

_WC_PAIRS = {("A", "U"), ("U", "A"), ("G", "C"), ("C", "G")}
_BASES = ("A", "C", "G", "U")


def _parse_hybrid_tables(data_tables_dir: Optional[Path]) -> Tuple[
    Dict[Tuple[str, str, str, str], Tuple[float, float]],
    Tuple[float, float, float, float],
]:
    """
    RNAstructure data_tables の helixdr.dat / stackdr.dh / stackdr.ds が利用可能なら読み込む。
    未存在やパース失敗時は Sugimoto (1995) ビルトイン値を使用する。
    """
    stacks = dict(_BUILTIN_HYBRID_STACKS)
    init_dh, init_ds = _BUILTIN_INIT_DH, _BUILTIN_INIT_DS
    term_dh, term_ds = _BUILTIN_TERM_AU_DH, _BUILTIN_TERM_AU_DS

    if data_tables_dir is None or not data_tables_dir.is_dir():
        return stacks, (init_dh, init_ds, term_dh, term_ds)

    helix_path = data_tables_dir / "helixdr.dat"
    if helix_path.is_file():
        text = helix_path.read_text(encoding="utf-8", errors="replace")
        for line in text.splitlines():
            m = re.search(r"([A-Za-z\s]+)=\s*([-+]?\d+(?:\.\d+)?)", line)
            if not m:
                continue
            key, val = m.group(1).strip().lower(), float(m.group(2))
            if "dh of initiation" in key:
                init_dh = val
            elif "ds of initiation" in key:
                init_ds = val
            elif "dh of terminal au" in key:
                term_dh = val
            elif "ds of terminal au" in key:
                term_ds = val

    dh_path = data_tables_dir / "stackdr.dh"
    ds_path = data_tables_dir / "stackdr.ds"
    if dh_path.is_file() and ds_path.is_file():
        try:
            dh_vals = _parse_stack_matrix_file(dh_path.read_text(encoding="utf-8", errors="replace"))
            ds_vals = _parse_stack_matrix_file(ds_path.read_text(encoding="utf-8", errors="replace"))
            if len(dh_vals) == 16 and len(ds_vals) == 16:
                for k in dh_vals:
                    if k in ds_vals:
                        stacks[k] = (dh_vals[k], ds_vals[k])
        except Exception:
            pass

    return stacks, (init_dh, init_ds, term_dh, term_ds)


def _parse_stack_matrix_file(text: str) -> Dict[Tuple[str, str, str, str], float]:
    """stackdr.dh / stackdr.ds の STACKING ENERGIES 部 (4ブロック x 4行) をパース"""
    lines = text.splitlines()
    start_idx = 0
    for idx, line in enumerate(lines):
        if "STACKING ENERGIES" in line.upper():
            start_idx = idx + 1
            break

    result: Dict[Tuple[str, str, str, str], float] = {}
    block_idx = 0
    cursor = start_idx
    num_or_dot = re.compile(r"[-+]?\d+(?:\.\d+)?|\.")

    while cursor < len(lines) and block_idx < 4:
        line = lines[cursor].strip()
        cursor += 1
        if "3' <-- 5'" in line:
            b1 = _BASES[block_idx]
            rows_collected = 0
            while cursor < len(lines) and rows_collected < 4:
                row_line = lines[cursor].strip()
                cursor += 1
                if not row_line:
                    continue
                tokens = num_or_dot.findall(row_line)
                if len(tokens) == 16:
                    x_base = _BASES[rows_collected]
                    for sub_idx, b2 in enumerate(_BASES):
                        for col_idx, y_base in enumerate(_BASES):
                            tok = tokens[sub_idx * 4 + col_idx]
                            if tok != ".":
                                result[(b1, b2, x_base, y_base)] = float(tok)
                    rows_collected += 1
            block_idx += 1

    return result


def compute_hybrid_stack_dg(
    stacks: Dict[Tuple[str, str, str, str], Tuple[float, float]],
    init_params: Tuple[float, float, float, float],
    temperature_c: float,
) -> Tuple[Dict[Tuple[str, str, str, str], float], float, float]:
    """反応温度 T (K) に応じた ΔG_stack, ΔG_init, ΔG_termAU を算出"""
    kelvin = max(1.0, float(temperature_c) + 273.15)
    t_scale = kelvin / 1000.0
    dg_stacks: Dict[Tuple[str, str, str, str], float] = {
        key: dh - t_scale * ds for key, (dh, ds) in stacks.items()
    }
    init_dh, init_ds, term_dh, term_ds = init_params
    dg_init = init_dh - t_scale * init_ds
    dg_term_au = term_dh - t_scale * term_ds
    return dg_stacks, dg_init, dg_term_au


def _is_au_pair(b1: str, b2: str) -> bool:
    return (b1 == "A" and b2 == "U") or (b1 == "U" and b2 == "A")


def _bulge_penalty(k: int) -> float:
    # Mathews / Turner 系近似バルジペナルティ (kcal/mol)
    base_map = {1: 3.8, 2: 2.8, 3: 3.2, 4: 3.6, 5: 4.0, 6: 4.4}
    return base_map.get(k, 4.4 + 0.3 * (k - 6))


def _internal_loop_penalty(k1: int, k2: int) -> float:
    total = k1 + k2
    asym = abs(k1 - k2) * 0.5
    base_map = {2: 1.4, 3: 2.0, 4: 2.4, 5: 2.8, 6: 3.2}
    return base_map.get(total, 3.2 + 0.3 * (total - 6)) + asym


def _score_intermolecular_alignment(
    rna_seq: str,
    dna_rev: str,
    aligned_pairs: List[Tuple[int, int]],
    dg_stacks: Dict[Tuple[str, str, str, str], float],
    dg_init: float,
    dg_term_au: float,
) -> float:
    """実際の熱力学パラメータ（制約ボーナス抜き）で分子間ハイブリッド ΔG を再集計"""
    if len(aligned_pairs) < 2:
        if len(aligned_pairs) == 1:
            r_i, d_r = aligned_pairs[0]
            au = dg_term_au if _is_au_pair(rna_seq[r_i], dna_rev[d_r]) else 0.0
            return dg_init + 2.0 * au
        return 0.0

    total = dg_init
    first_r, first_d = aligned_pairs[0]
    last_r, last_d = aligned_pairs[-1]
    if _is_au_pair(rna_seq[first_r], dna_rev[first_d]):
        total += dg_term_au
    if _is_au_pair(rna_seq[last_r], dna_rev[last_d]):
        total += dg_term_au

    for idx in range(len(aligned_pairs) - 1):
        r1, d1 = aligned_pairs[idx]
        r2, d2 = aligned_pairs[idx + 1]
        dr = r2 - r1 - 1
        dd = d2 - d1 - 1
        if dr == 0 and dd == 0:
            stack_key = (rna_seq[r1], dna_rev[d1], rna_seq[r2], dna_rev[d2])
            total += dg_stacks.get(stack_key, 0.0)
        elif dr == 0 and dd > 0:
            total += _bulge_penalty(dd)
        elif dd == 0 and dr > 0:
            total += _bulge_penalty(dr)
        else:
            total += _internal_loop_penalty(dr, dd)

    return total


def _find_hybrid_candidates(
    rna_seq: str,
    dna_rev: str,
    rna_is_strand1: bool,
    len1: int,
    len_dna: int,
    dg_stacks: Dict[Tuple[str, str, str, str], float],
    dg_init: float,
    dg_term_au: float,
    constraint: Optional[FoldingConstraint],
    max_candidates: int = 5,
    cancel_event: Optional[threading.Event] = None,
) -> List[Tuple[float, List[Tuple[int, int]]]]:
    """
    逆平行 DP により RNA(5'->3') と DNA(3'->5') の安定なハイブリッド二重鎖候補を探索する。
    返り値: [(dg_hybrid, [(r_idx0, d_rev_idx0), ...]), ...]
    """
    nr = len(rna_seq)
    nd = len(dna_rev)
    if nr == 0 or nd == 0:
        return []

    ss_set = set(constraint.single_stranded) if constraint else set()
    forbid_set = set(constraint.forbidden_pairs) if constraint else set()
    forced_inter: set[Tuple[int, int]] = set()
    if constraint:
        for a, b in constraint.forced_pairs:
            p_lo, p_hi = min(a, b), max(a, b)
            if p_lo <= len1 < p_hi:
                forced_inter.add((p_lo, p_hi))

    def to_global_pair(r0: int, d_rev0: int) -> Tuple[int, int]:
        d_pos1 = len_dna - d_rev0  # 1-based on 5'->3' DNA
        if rna_is_strand1:
            return (r0 + 1, len1 + d_pos1)
        return (d_pos1, len1 + r0 + 1)

    def can_pair(r0: int, d_rev0: int) -> bool:
        g1, g2 = to_global_pair(r0, d_rev0)
        if g1 in ss_set or g2 in ss_set:
            return False
        if (g1, g2) in forbid_set:
            return False
        return (rna_seq[r0], dna_rev[d_rev0]) in _WC_PAIRS

    INF = 1e9
    # dp[i][j] = RNA[i], DNA_rev[j] を終端とする最小拡張スコア (initiation 除く)
    dp: List[List[float]] = [[INF] * nd for _ in range(nr)]
    prev_ptr: List[List[Optional[Tuple[int, int]]]] = [[None] * nd for _ in range(nr)]

    max_loop = 4
    FORCED_BONUS = -25.0

    for i in range(nr):
        if cancel_event is not None and cancel_event.is_set():
            raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")
        for j in range(nd):
            if not can_pair(i, j):
                continue
            g_pair = to_global_pair(i, j)
            forced_bonus = FORCED_BONUS if g_pair in forced_inter else 0.0
            start_au = dg_term_au if _is_au_pair(rna_seq[i], dna_rev[j]) else 0.0
            best = start_au + forced_bonus
            best_prev: Optional[Tuple[int, int]] = None

            # 直前ペアからの継続 (スタッキング / バルジ / インターナルループ)
            if i > 0 and j > 0 and dp[i - 1][j - 1] < INF / 2:
                stack_key = (rna_seq[i - 1], dna_rev[j - 1], rna_seq[i], dna_rev[j])
                cand = dp[i - 1][j - 1] + dg_stacks.get(stack_key, 0.0) + forced_bonus
                if cand < best:
                    best = cand
                    best_prev = (i - 1, j - 1)

            # ギャップ付き継続
            for di in range(0, min(max_loop + 1, i + 1)):
                for dj in range(0, min(max_loop + 1, j + 1)):
                    if di == 0 and dj == 0:
                        continue
                    if di == 1 and dj == 1:
                        continue
                    if di == 0 or dj == 0:
                        continue
                    if di + dj - 2 > max_loop:
                        continue
                    pi, pj = i - di, j - dj
                    if pi < 0 or pj < 0 or dp[pi][pj] >= INF / 2:
                        continue
                    dr = di - 1
                    dd = dj - 1
                    pen = _bulge_penalty(dd) if dr == 0 else (_bulge_penalty(dr) if dd == 0 else _internal_loop_penalty(dr, dd))
                    cand = dp[pi][pj] + pen + forced_bonus
                    if cand < best:
                        best = cand
                        best_prev = (pi, pj)

            dp[i][j] = best
            prev_ptr[i][j] = best_prev

    # 終端候補を集めてトレースバックし、重複を除いて上位候補を返す
    endpoints: List[Tuple[float, int, int]] = []
    for i in range(nr):
        if cancel_event is not None and cancel_event.is_set():
            raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")
        for j in range(nd):
            if dp[i][j] >= INF / 2:
                continue
            end_au = dg_term_au if _is_au_pair(rna_seq[i], dna_rev[j]) else 0.0
            score = dp[i][j] + dg_init + end_au
            endpoints.append((score, i, j))

    endpoints.sort(key=lambda x: x[0])

    candidates: List[Tuple[float, List[Tuple[int, int]]]] = []
    seen_pair_sets: List[set[Tuple[int, int]]] = []

    for _score, end_i, end_j in endpoints:
        if len(candidates) >= max_candidates:
            break
        chain: List[Tuple[int, int]] = []
        ci, cj = end_i, end_j
        while ci is not None and cj is not None:
            chain.append((ci, cj))
            nxt = prev_ptr[ci][cj]
            if nxt is None:
                break
            ci, cj = nxt
        chain.reverse()

        # 最低 2 塩基対以上（強制ペア指定がある場合は 1 対も許容）
        has_forced = any(to_global_pair(r, d) in forced_inter for r, d in chain)
        if len(chain) < 2 and not has_forced:
            continue

        cur_set = set(chain)
        is_duplicate = any(
            len(cur_set & prev_set) >= max(2, int(0.75 * min(len(cur_set), len(prev_set))))
            for prev_set in seen_pair_sets
        )
        if is_duplicate:
            continue

        real_dg = _score_intermolecular_alignment(rna_seq, dna_rev, chain, dg_stacks, dg_init, dg_term_au)
        seen_pair_sets.append(cur_set)
        candidates.append((real_dg, chain))

    candidates.sort(key=lambda x: x[0])
    return candidates


def fold_dna_rna_hybrid(
    seq1: str,
    seq2: str,
    strand1_na: NucleicAcidType,
    strand2_na: NucleicAcidType,
    temperature_c: float = 26.0,
    constraint: Optional[FoldingConstraint] = None,
    rnastructure_engine=None,
    data_tables_dir: Optional[Path] = None,
    mode: FoldingMode = FoldingMode.MFE,
    cancel_event: Optional[threading.Event] = None,
    on_progress: Optional[Callable[[str], None]] = None,
) -> DimerResult:
    """
    DNA + RNA ヘテロ複合体を Sugimoto (1995) ハイブリッドパラメータと
    各鎖の RNAstructure 分子内折畳み（ハイブリッド対合塩基を SS 制約）を組み合わせて予測する。
    """
    s1_is_rna = strand1_na != NucleicAcidType.DNA
    s2_is_rna = strand2_na != NucleicAcidType.DNA
    if s1_is_rna == s2_is_rna:
        raise ValueError("fold_dna_rna_hybrid は DNA 鎖と RNA 鎖の組み合わせ専用です。")

    norm1 = "".join(seq1.split()).upper().replace("T" if s1_is_rna else "U", "U" if s1_is_rna else "T")
    norm2 = "".join(seq2.split()).upper().replace("T" if s2_is_rna else "U", "U" if s2_is_rna else "T")
    if not norm1 or not norm2:
        raise ValueError("2 本の配列が空でない必要があります。")

    len1 = len(norm1)
    len2 = len(norm2)
    rna_seq = norm1 if s1_is_rna else norm2
    dna_seq_5to3 = norm2 if s1_is_rna else norm1
    # DP 計算用には DNA を T->U 表記・3'->5' 逆順にする
    dna_rev_u = dna_seq_5to3.replace("T", "U")[::-1]

    dt_dir = data_tables_dir
    if dt_dir is None and rnastructure_engine is not None and rnastructure_engine.status is not None:
        dt_dir = rnastructure_engine.status.data_tables_dir

    stacks, init_params = _parse_hybrid_tables(dt_dir)
    dg_stacks, dg_init, dg_term_au = compute_hybrid_stack_dg(stacks, init_params, temperature_c)

    if on_progress is not None:
        on_progress("DNA-RNA ハイブリッド対合を探索中 (Sugimoto 1995)...")

    hybrid_candidates = _find_hybrid_candidates(
        rna_seq=rna_seq,
        dna_rev=dna_rev_u,
        rna_is_strand1=s1_is_rna,
        len1=len1,
        len_dna=len(dna_seq_5to3),
        dg_stacks=dg_stacks,
        dg_init=dg_init,
        dg_term_au=dg_term_au,
        constraint=constraint,
        max_candidates=5,
        cancel_event=cancel_event,
    )

    warnings: List[str] = [
        "DNA-RNA ハイブリッドは Sugimoto (1995) DNA-RNA 熱力学パラメータ (stackdr.dh/stackdr.ds) と"
        "各鎖の RNAstructure 分子内予測を組み合わせて計算しました（確率プロットは非対応です）。"
    ]

    ss_all = set(constraint.single_stranded) if constraint else set()
    ds_all = set(constraint.double_stranded) if constraint else set()
    forbid_all = set(constraint.forbidden_pairs) if constraint else set()
    forced_all = list(constraint.forced_pairs) if constraint else []

    def split_strand_constraint(strand_idx: int, extra_ss: set[int]) -> Optional[FoldingConstraint]:
        offset = 0 if strand_idx == 1 else len1
        s_len = len1 if strand_idx == 1 else len2
        ss_local = sorted({p - offset for p in ss_all if offset < p <= offset + s_len} | extra_ss)
        ds_local = sorted({p - offset for p in ds_all if offset < p <= offset + s_len})
        forced_local = [
            (a - offset, b - offset)
            for a, b in forced_all
            if offset < a <= offset + s_len and offset < b <= offset + s_len
        ]
        forbid_local = [
            (a - offset, b - offset)
            for a, b in forbid_all
            if offset < a <= offset + s_len and offset < b <= offset + s_len
        ]
        c = FoldingConstraint(
            single_stranded=ss_local,
            double_stranded=ds_local,
            forced_pairs=forced_local,
            forbidden_pairs=forbid_local,
        )
        return c if not c.is_empty() else None

    def fold_strand_intra(strand_idx: int, extra_ss: set[int]) -> Tuple[List[Tuple[int, int]], float]:
        seq_str = norm1 if strand_idx == 1 else norm2
        na_type = strand1_na if strand_idx == 1 else strand2_na
        if (
            rnastructure_engine is None
            or not rnastructure_engine.is_available()
            or len(seq_str) < 4
        ):
            return [], 0.0
        local_con = split_strand_constraint(strand_idx, extra_ss)
        # 一本鎖除外後に未対合が 4 塩基未満ならスキップ
        if len(seq_str) - len(extra_ss) < 4 and (local_con is None or not local_con.forced_pairs):
            return [], 0.0
        offset = 0 if strand_idx == 1 else len1
        try:
            f_res = rnastructure_engine.fold_single(
                sequence=seq_str,
                nucleic_acid=na_type,
                mode=FoldingMode.MFE,
                temperature_c=temperature_c,
                constraint=local_con,
                compute_probs=False,
                render_svg=False,
                cancel_event=cancel_event,
            )
            global_pairs = [(bp.i + offset, bp.j + offset) for bp in f_res.pairs]
            return global_pairs, float(f_res.energy_kcal or 0.0)
        except CalculationCancelledError:
            raise
        except Exception:
            return [], 0.0

    # 候補リスト (状態: ハイブリッド候補 + 分子間非結合状態)
    states_to_eval: List[Tuple[float, List[Tuple[int, int]]]] = list(hybrid_candidates)
    has_forced_inter = any(min(a, b) <= len1 < max(a, b) for a, b in forced_all)
    if not has_forced_inter:
        states_to_eval.append((0.0, []))

    evaluated: List[Tuple[float, List[BasePair], List[BasePair], List[BasePair], List[BasePair]]] = []
    len_dna = len(dna_seq_5to3)

    for dg_hyb, chain in states_to_eval:
        if cancel_event is not None and cancel_event.is_set():
            raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")
        inter_raw: List[Tuple[int, int]] = []
        ss_extra_1: set[int] = set()
        ss_extra_2: set[int] = set()

        for r0, d_rev0 in chain:
            d_pos1 = len_dna - d_rev0
            if s1_is_rna:
                p1, p2_local = r0 + 1, d_pos1
            else:
                p1, p2_local = d_pos1, r0 + 1
            inter_raw.append((p1, len1 + p2_local))
            ss_extra_1.add(p1)
            ss_extra_2.add(p2_local)

        intra1_raw, dg_intra1 = fold_strand_intra(1, ss_extra_1)
        intra2_raw, dg_intra2 = fold_strand_intra(2, ss_extra_2)
        total_dg = dg_hyb + dg_intra1 + dg_intra2

        all_pairs = assign_pseudoknot_levels([*inter_raw, *intra1_raw, *intra2_raw])
        inter_bps = [bp for bp in all_pairs if bp.i <= len1 < bp.j]
        intra1_bps = [bp for bp in all_pairs if bp.j <= len1]
        intra2_bps = [bp for bp in all_pairs if bp.i > len1]
        evaluated.append((total_dg, all_pairs, inter_bps, intra1_bps, intra2_bps))

    evaluated.sort(key=lambda x: x[0])
    best_dg, best_all, best_inter, best_intra1, best_intra2 = evaluated[0]

    combined_seq = norm1 + norm2
    subopt_structs: List[CtStructure] = []
    for idx, (tot_dg, pairs_i, _, _, _) in enumerate(evaluated, start=1):
        db_i = pairs_to_dot_bracket(len(combined_seq), pairs_i, strand_break=len1)
        subopt_structs.append(
            CtStructure(
                index=idx,
                sequence=combined_seq,
                energy_kcal=tot_dg,
                pairs=pairs_i,
                dot_bracket=db_i,
                strand_break=len1,
                title=f"Hybrid #{idx}",
            )
        )

    best_db = subopt_structs[0].dot_bracket
    ascii_struct = format_dimer_ascii(norm1, norm2, best_inter, dot_bracket=best_db)

    return DimerResult(
        seq1=norm1,
        seq2=norm2,
        nucleic_acid=NucleicAcidType.RNA,
        temperature_c=temperature_c,
        energy_kcal=best_dg,
        dot_bracket=best_db,
        pairs=best_all,
        intermolecular_pairs=best_inter,
        intramolecular_pairs_1=best_intra1,
        intramolecular_pairs_2=best_intra2,
        strand_break=len1,
        ct_content="",
        svg_layout=None,
        ascii_structure=ascii_struct,
        engine_name="Sugimoto1995+RNAstructure",
        warnings=warnings,
        mode=mode,
        unpaired_probs=[],
        pair_probs={},
        suboptimal_structures=subopt_structs,
        strand1_type=strand1_na.value,
        strand2_type=strand2_na.value,
    )
