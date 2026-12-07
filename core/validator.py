# ==============================================================================
# NucleoStudio - core/validator.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.dna_utils import DnaUtils
from core.models import SecondaryStructure, ValidationResult, VisualizationData
from core.structure.models import CalculationCancelledError
from core.structure.rnastructure_engine import RNAstructureEngine
from core.thermodynamics import ThermodynamicsChecker


class PrimerValidator:
    """プライマー設計の妥当性を評価"""

    def __init__(
        self,
        fwd_primer: str,
        rev_primer: str,
        template: str,
        is_final_pcr: bool,
        mv_conc: float = 50.0,
        dv_conc: float = 1.0,
        dntp_conc: float = 0.2,
        dna_conc: float = 200.0,
        structure_engine_mode: str = "auto",
        structure_temp_c: float = 55.0,
        rnastructure_engine: Optional[RNAstructureEngine] = None,
    ):
        self.fwd_primer = "".join(fwd_primer.split()).upper()
        self.rev_primer = "".join(rev_primer.split()).upper()
        self.template = "".join(template.split()).upper()
        self.is_final_pcr = is_final_pcr
        self.vis_data = VisualizationData(
            template_seq=self.template,
            fwd_primer=self.fwd_primer,
            rev_primer=self.rev_primer,
        )
        self.thermo_checker = ThermodynamicsChecker(
            mv_conc=mv_conc,
            dv_conc=dv_conc,
            dntp_conc=dntp_conc,
            dna_conc=dna_conc,
            engine_mode=structure_engine_mode,
            structure_temp_c=structure_temp_c,
            rnastructure_engine=rnastructure_engine,
        )

    def _check_length(self, primer_seq: str) -> List[ValidationResult]:
        """プライマーの長さのチェック"""
        length = len(primer_seq)
        max_len = 30 if self.is_final_pcr else 100
        min_len = 18

        if length < min_len or length > max_len:
            return [
                ValidationResult(
                    False, f"{length}mer (基準: {min_len}-{max_len}mer)", "プライマー長"
                )
            ]
        else:
            return [
                ValidationResult(
                    True, f"{length}mer (基準: {min_len}-{max_len}mer)", "プライマー長"
                )
            ]

    def _find_hybrid_region(
        self, primer_seq: str, is_reverse_primer: bool
    ) -> Tuple[str, Tuple[int, int], str]:
        """プライマーのハイブリ領域を特定（プライマーの3'末端側から一致する配列を探す）"""

        # プライマーの3'末端側から一致する配列を探す
        for i in range(len(primer_seq), 0, -1):
            # プライマーの3'末端側の部分配列を取得
            query_seq = primer_seq[-i:]
            search_seq = (
                DnaUtils.get_reverse_complement(query_seq)
                if is_reverse_primer
                else query_seq
            )
            pos = self.template.find(search_seq)

            # 鋳型DNA内に search_seq が存在するか確認
            if pos != -1:
                overhang = primer_seq[:-i]
                hybrid_range = (pos, pos + len(search_seq))
                return (
                    query_seq,
                    hybrid_range,
                    overhang,
                )  # ハイブリ位置とその配列、および付加配列を返す

        return "", (-1, -1), primer_seq  # 一致する配列が見つからなかった場合

    def _check_hybrid_properties(self, hybrid_seq: str) -> List[ValidationResult]:
        """Validater01: ハイブリ領域の長さとGC含量をチェック"""
        results = []
        length = len(hybrid_seq)

        # 1-1. 長さチェック
        if length >= 18:
            results.append(
                ValidationResult(True, f"{length}mer (基準: 18mer以上)", "ハイブリ領域")
            )
        else:
            results.append(
                ValidationResult(
                    False, f"{length}mer (基準: 18mer以上)", "ハイブリ領域"
                )
            )

        # 1-2. GC含量チェック
        if length > 0:
            gc_count = hybrid_seq.count("G") + hybrid_seq.count("C")
            gc_content = (gc_count / length) * 100
            msg = f"{gc_content:.1f}% (基準: 40-60%)"
            if 40 <= gc_content <= 60:
                results.append(ValidationResult(True, msg, "GC含量"))
            else:
                results.append(ValidationResult(False, msg, "GC含量"))
        else:
            results.append(
                ValidationResult(False, "ハイブリ領域が特定できません", "GC含量")
            )

        # 1-3.Tmのチェック
        results.extend(self._check_tm(hybrid_seq))

        return results

    def _check_3prime_end(self, primer_seq: str) -> List[ValidationResult]:
        """Validater02: 3'末端のGC配列をチェック"""
        results = []

        # 2-1. G/C連続
        if re.search(r"[GC]{3,}$", primer_seq):
            results.append(
                ValidationResult(
                    False, "末端にG/Cが3塩基以上連続しています", "3'末端GC"
                )
            )
        else:
            results.append(
                ValidationResult(True, "G/C連続なし (基準: 3塩基未満)", "3'末端GC")
            )

        # 2-2. A/T連続
        if re.search(r"[AT]{2,}$", primer_seq):
            results.append(
                ValidationResult(
                    False, "末端にA/Tが2塩基以上連続しています", "3'末端AT"
                )
            )
        else:
            results.append(
                ValidationResult(True, "A/T連続なし (基準: 2塩基未満)", "3'末端AT")
            )

        return results

    def _check_tm(self, primer_seq: str) -> List[ValidationResult]:
        """Validater03: Tmをチェック"""
        results = []

        # 3-1. Tmチェック
        tm = self.thermo_checker.calc_tm(primer_seq)
        if tm >= 55:
            results.append(ValidationResult(True, f"{tm:.1f}°C (基準: 55°C以上)", "Tm"))
        else:
            results.append(
                ValidationResult(False, f"{tm:.1f}°C (基準: 55°C以上)", "Tm")
            )

        return results

    def _check_tm_diff(
        self, fwd_hybrid: str, rev_hybrid: str
    ) -> List[ValidationResult]:
        """Validater04: Tm差をチェック"""
        results = []

        # 4-1. Tm差チェック
        # より正確なTm計算モデルを使用
        tm_diff = abs(
            self.thermo_checker.calc_tm(fwd_hybrid)
            - self.thermo_checker.calc_tm(rev_hybrid)
        )
        if tm_diff >= 5:
            results.append(
                ValidationResult(False, f"{tm_diff:.1f}°C (基準: 5°C以内)", "Tm差")
            )
        else:
            results.append(
                ValidationResult(True, f"{tm_diff:.1f}°C (基準: 5°C以内)", "Tm差")
            )

        return results

    ### 特異性チェック用 Utilities ###
    def _find_all_matches(self, query: str, target: str) -> List[Tuple[int, int]]:
        """target 文字列内のすべての query 一致位置(start, end)を返す"""
        matches = []
        pos = target.find(query)
        while pos != -1:  # 一致する限りループ
            matches.append((pos, pos + len(query)))  # 一致位置をリストに追加
            pos = target.find(query, pos + 1)  # pos+1 から再検索
        return matches

    def _is_in_range(self, range1: Tuple[int, int], range2: Tuple[int, int]) -> bool:
        """一方の範囲に、もう一方の範囲が完全に含まれているか？"""
        if not range2 or range2[0] == -1:
            return False
        return max(range1[0], range2[0]) < min(range1[1], range2[1])

    def _dedupe_ns_new(self, ns_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """重複排除（同じ場所、同じオフセットなら長い方を残す）"""
        unique_map = {}
        for item in ns_list:
            key = (item["start"], item["end"], item["offset"], item["seq"])
            unique_map[key] = item
        return list(unique_map.values())

    @staticmethod
    def _filter_contained_hits(hits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """重複・包含されるヒットを整理する"""
        unique_hits = []
        for i, hit_a in enumerate(hits):
            is_contained = False
            for j, hit_b in enumerate(hits):
                if i == j:
                    continue
                if (
                    hit_b["match_range"][0] <= hit_a["match_range"][0]
                    and hit_a["match_range"][1] <= hit_b["match_range"][1]
                ):
                    len_a = hit_a["match_range"][1] - hit_a["match_range"][0]
                    len_b = hit_b["match_range"][1] - hit_b["match_range"][0]
                    if len_b > len_a:
                        is_contained = True
                        break
                    elif len_b == len_a:
                        if j < i:
                            is_contained = True
                            break
            if not is_contained:
                unique_hits.append(hit_a)
        return unique_hits

    def _get_ns_field_names(
        self, is_reverse_primer: bool, is_amplicon: bool
    ) -> Tuple[str, str]:
        """is_reverse_primer と is_amplicon の組み合わせから vis_data のフィールド名を返す"""
        primer_prefix = "rev" if is_reverse_primer else "fwd"
        amplicon_infix = "_amplicon" if is_amplicon else ""
        sense_attr = f"{primer_prefix}_ns{amplicon_infix}_sense"
        anti_attr = f"{primer_prefix}_ns{amplicon_infix}_anti"
        return sense_attr, anti_attr

    @staticmethod
    def _format_ns_issues(hits: List[Dict[str, Any]], strand: str) -> List[str]:
        """非特異的結合のヒットリストから表示用メッセージを生成する"""
        issues = []
        for h in hits:
            desc = f"3'末端-{h['offset']}" if h["offset"] > 0 else "3'末端"
            issues.append(
                f"{desc}の{h['length']}mer（'{h['seq']}'）が {strand}鎖に結合"
            )
        return issues

    ###################################

    def _check_specificity(
        self,
        ref_seq: str,
        primer_seq: str,
        hybrid_range: Tuple[int, int],
        is_reverse_primer: bool,
        is_amplicon: bool,
    ) -> List[ValidationResult]:
        """
        Validater05: 特異性をチェック
            鋳型DNA全体(& PCR産物)に対して、プライマーの3'末端（-2塩基まで）を含む
            6mer 以上の配列が結合しないか確認

        Args:
            ref_seq: 鋳型DNA or PCR産物配列
            primer_seq: プライマー配列
            hybrid_range: ハイブリ領域（この範囲の内、完全に同じ位置のヒットは除外）
            is_reverse_primer: リバースプライマーかどうか
            is_amplicon: PCR産物かどうか

        Returns:
            List[ValidationResult]: 特異性チェック結果
        """
        primer_len = len(primer_seq)
        category = "特異性(PCR産物)" if is_amplicon else "特異性(鋳型DNA)"
        if is_amplicon and not ref_seq:
            return []

        # 非特異的結合を記録するリスト（Visualize 用）
        sense_attr, anti_attr = self._get_ns_field_names(is_reverse_primer, is_amplicon)
        target_list_sense = getattr(self.vis_data, sense_attr)
        target_list_anti = getattr(self.vis_data, anti_attr)

        # 3'末端のオフセット（-2塩基まで）ループ
        for offset in range(3):
            end_pos = primer_len - offset
            if end_pos < 6:
                continue

            for length in range(end_pos, 5, -1):
                start_pos = end_pos - length
                subseq = primer_seq[
                    start_pos:end_pos
                ]  # プライマーの3'末端側(- offset)から部分配列を取得

                # Check 1: Sense鎖に対する結合（= ref_seq上に subseq の逆相補鎖が存在するか）
                search_sense = DnaUtils.get_reverse_complement(subseq)
                pos_sense = ref_seq.find(search_sense)
                while pos_sense != -1:
                    match_range = (pos_sense, pos_sense + len(search_sense))

                    is_hybrid_range = False
                    # rev-primer の sense鎖への結合のみ、ハイブリ領域の同じ場所を指している可能性がある
                    if is_reverse_primer and hybrid_range != (-1, -1):
                        # ハイブリ領域に含まれ、かつ3'末端の位置（offset考慮）が一致するか
                        if (
                            hybrid_range[0] <= match_range[0]
                            and match_range[1] <= hybrid_range[1]
                        ):
                            if match_range[0] == hybrid_range[0] + offset:
                                is_hybrid_range = True

                    if not is_hybrid_range:
                        match_info = {
                            "seq": subseq,
                            "start": start_pos,
                            "end": end_pos,
                            "length": length,
                            "offset": offset,
                            "match_range": match_range,
                        }
                        target_list_sense.append(match_info)

                    pos_sense = ref_seq.find(search_sense, pos_sense + 1)

                # Check 2: Anti-sense鎖に対する結合（= ref_seq上に subseq がそのまま存在するか）
                pos_anti = ref_seq.find(subseq)
                while pos_anti != -1:
                    match_range = (pos_anti, pos_anti + len(subseq))

                    is_intended = False
                    # fwd-primer の Anti-sense鎖への結合のみ、ハイブリ領域の同じ場所を指している可能性がある
                    if not is_reverse_primer and hybrid_range != (-1, -1):
                        # ハイブリ領域に含まれ、かつ3'末端の位置（offset考慮）が一致するか
                        if (
                            hybrid_range[0] <= match_range[0]
                            and match_range[1] <= hybrid_range[1]
                        ):
                            if match_range[1] == hybrid_range[1] - offset:
                                is_intended = True

                    if not is_intended:
                        match_info = {
                            "seq": subseq,
                            "start": start_pos,
                            "end": end_pos,
                            "length": length,
                            "offset": offset,
                            "match_range": match_range,
                        }
                        target_list_anti.append(match_info)

                    pos_anti = ref_seq.find(subseq, pos_anti + 1)

        # 重複・包含されるヒットを整理し、vis_data に格納
        filtered_sense = self._filter_contained_hits(target_list_sense)
        filtered_anti = self._filter_contained_hits(target_list_anti)
        setattr(self.vis_data, sense_attr, filtered_sense)
        setattr(self.vis_data, anti_attr, filtered_anti)

        # 表示用メッセージを生成
        filtered_issues = []
        filtered_issues.extend(self._format_ns_issues(filtered_sense, "Sense"))
        filtered_issues.extend(self._format_ns_issues(filtered_anti, "Anti-sense"))

        if filtered_issues:
            issue_counts = {}
            for issue in filtered_issues:
                issue_counts[issue] = issue_counts.get(issue, 0) + 1

            unique_issues = sorted(
                [f"{issue} ({count}箇所)" for issue, count in issue_counts.items()]
            )

            # 多すぎる場合は省略
            if len(unique_issues) > 5:
                display_issues = unique_issues[:5] + [
                    f"...他 {len(unique_issues) - 5} 件"
                ]
            else:
                display_issues = unique_issues

            message = "以下の非特異的結合が見つかりました"
            return [ValidationResult(False, message, category, display_issues)]
        else:
            return [ValidationResult(True, "非特異結合なし", category)]

    def execute(
        self,
        on_progress: Optional[Callable[[str], None]] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> Tuple[List[ValidationResult], List[ValidationResult]]:
        """メイン実行メソッド"""

        def check_cancel() -> None:
            if cancel_event is not None and cancel_event.is_set():
                raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")

        def notify(msg: str) -> None:
            check_cancel()
            if on_progress is not None:
                on_progress(msg)

        notify("ハイブリ領域とPCR産物を解析中...")

        # 1. ハイブリ領域の特定
        fwd_hybrid, fwd_hybrid_range, fwd_overhang = self._find_hybrid_region(
            self.fwd_primer, False
        )
        rev_hybrid, rev_hybrid_range, rev_overhang = self._find_hybrid_region(
            self.rev_primer, True
        )

        # 可視化用にハイブリ領域のみをセット
        self.vis_data.fwd_hybrid = fwd_hybrid
        self.vis_data.rev_hybrid = rev_hybrid

        pcr_amp = ""
        amp_fwd_hybrid_range = (-1, -1)
        amp_rev_hybrid_range = (-1, -1)

        # PCR産物の特定
        if (
            fwd_hybrid_range[0] != -1
            and rev_hybrid_range[0] != -1
            and fwd_hybrid_range[1] <= rev_hybrid_range[0]
        ):
            # 鋳型DNAのハイブリ領域間
            template_region = self.template[fwd_hybrid_range[0] : rev_hybrid_range[1]]
            # PCR産物(Sense鎖) = fwdオーバーハング + 鋳型ハイブリ領域間 + revオーバーハング(逆鎖)
            pcr_amp = (
                fwd_overhang
                + template_region
                + DnaUtils.get_reverse_complement(rev_overhang)
            )

            # PCR産物内でのハイブリ領域を計算
            amp_fwd_hybrid_range = (0, len(self.fwd_primer))
            amp_rev_hybrid_range = (len(pcr_amp) - len(self.rev_primer), len(pcr_amp))

        self.vis_data.amplicon_seq = pcr_amp
        # HTML用の構造データを格納するリスト
        secondary_structures: List[SecondaryStructure] = []

        # 2. 各 primer の検証
        def validate_primer(
            primer, hybrid, hybrid_range, hybrid_amplicon_range, amplicon_seq, is_rev
        ):  # 検証のための Helper関数
            res = []
            # 長さの検証
            res.extend(self._check_length(primer))
            # ハイブリ領域の検証
            res.extend(self._check_hybrid_properties(hybrid))
            # 3'末端の検証
            res.extend(self._check_3prime_end(primer))
            # 鋳型DNAの非特異的結合の検証
            res.extend(
                self._check_specificity(
                    self.template, primer, hybrid_range, is_rev, False
                )
            )
            # PCR産物の非特異的結合の検証
            if amplicon_seq:
                res.extend(
                    self._check_specificity(
                        amplicon_seq, primer, hybrid_amplicon_range, is_rev, True
                    )
                )

            # 二次構造の検証 (Hairpin, Homodimer)
            prefix = "3' Primer (Reverse)" if is_rev else "5' Primer (Forward)"

            check_cancel()
            hp_res, hp_struct = self.thermo_checker.check_hairpin(primer, cancel_event=cancel_event)
            for st in hp_struct:
                st.primer = prefix
            res.extend(hp_res)
            secondary_structures.extend(hp_struct)

            check_cancel()
            hd_res, hd_struct = self.thermo_checker.check_homodimer(primer, cancel_event=cancel_event)
            for st in hd_struct:
                st.primer = prefix
            res.extend(hd_res)
            secondary_structures.extend(hd_struct)

            return res

        notify("5' Primer (Forward) の特異性・二次構造を解析中...")
        fwd_results = validate_primer(
            self.fwd_primer,
            fwd_hybrid,
            fwd_hybrid_range,
            amp_fwd_hybrid_range,
            pcr_amp,
            False,
        )
        notify("3' Primer (Reverse) の特異性・二次構造を解析中...")
        rev_results = validate_primer(
            self.rev_primer,
            rev_hybrid,
            rev_hybrid_range,
            amp_rev_hybrid_range,
            pcr_amp,
            True,
        )

        # Add hetero-dimer check between fwd and rev primers
        notify("Fwd-Rev ヘテロ二量体とTm差を解析中...")
        hetero_dimer_res, hetero_struct = self.thermo_checker.check_heterodimer(
            self.fwd_primer, self.rev_primer, cancel_event=cancel_event
        )
        for st in hetero_struct:
            st.primer = "Fwd-Rev"
        rev_results.extend(hetero_dimer_res)
        secondary_structures.extend(hetero_struct)

        # Add tm diff
        res_tm_diff = self._check_tm_diff(fwd_hybrid, rev_hybrid)
        fwd_results.extend(res_tm_diff)

        # 構造警告を可視化データに保存
        self.vis_data.thermo_warnings = secondary_structures

        return fwd_results, rev_results

    def get_visualization_data(self) -> VisualizationData:
        """可視化用のデータを返す"""
        return self.vis_data
