# ==============================================================================
# NucleoStudio - core/thermodynamics.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import threading
from typing import List, Optional, Tuple

from core.config import load_config
from core.models import SecondaryStructure, ValidationResult
from core.structure.ct_parser import parse_primer3_ascii
from core.structure.models import CalculationCancelledError, FoldingMode, NucleicAcidType
from core.structure.primer3_engine import Primer3Engine
from core.structure.rnastructure_engine import RNAstructureEngine


class ThermodynamicsChecker:
    """primer3-py および RNAstructure を用いた熱力学的な二次構造・Tm評価クラス"""

    def __init__(
        self,
        mv_conc: float = 50.0,
        dv_conc: float = 2.0,
        dntp_conc: float = 0.4,
        dna_conc: float = 200.0,
        engine_mode: str = "auto",
        structure_temp_c: float = 55.0,
        rnastructure_engine: Optional[RNAstructureEngine] = None,
    ):
        self.thermo_params = {
            "mv_conc": mv_conc,  # 1価陽イオン濃度 (mM) [例: K+, Na+]
            "dv_conc": dv_conc,  # 2価陽イオン濃度 (mM) [例: Mg2+]
            "dntp_conc": dntp_conc,  # dNTP濃度 (mM)
            "dna_conc": dna_conc,  # プライマー濃度 (nM)
        }
        self.primer3_engine = Primer3Engine(**self.thermo_params)
        self.ta_obj = self.primer3_engine.ta_obj  # 後方互換性のため公開属性として維持

        self.engine_mode = engine_mode if engine_mode in ("auto", "rnastructure", "primer3") else "auto"
        self.structure_temp_c = structure_temp_c
        if rnastructure_engine is not None:
            self.rnastructure_engine = rnastructure_engine
        else:
            cfg = load_config()
            self.rnastructure_engine = RNAstructureEngine(configured_dir=cfg.rnastructure_exe_dir)

    def calc_tm(self, seq: str) -> float:
        """高精度なTm計算 (Nearest-Neighbor法) を行う。"""
        return self.primer3_engine.calc_tm(seq)

    def _should_use_rnastructure(self, *seqs: str) -> bool:
        if self.engine_mode == "rnastructure":
            return True
        if self.engine_mode == "primer3":
            return False
        return any(len(s) > Primer3Engine.MAX_SEQ_LENGTH for s in seqs)

    def _missing_rnastructure_message(self, target_label: str) -> str:
        return (
            f"RNAstructure が未検出のため {target_label} の予測をスキップしました "
            "(メニュー「設定 → 外部ツール設定」から RNAstructure を指定してください)"
        )

    def check_hairpin(
        self, seq: str, cancel_event: Optional[threading.Event] = None
    ) -> Tuple[List[ValidationResult], List[SecondaryStructure]]:
        """分子内ヘアピン構造を評価し、強固なループ構造があれば警告を返す。"""
        results: List[ValidationResult] = []
        secondary_structures: List[SecondaryStructure] = []

        if self._should_use_rnastructure(seq):
            if not self.rnastructure_engine.is_available():
                results.append(
                    ValidationResult(
                        True,
                        self._missing_rnastructure_message(f"ヘアピン予測 (長さ: {len(seq)}bp)"),
                        "二次構造予測",
                    )
                )
                return results, secondary_structures

            try:
                fold_res = self.rnastructure_engine.fold_single(
                    sequence=seq,
                    nucleic_acid=NucleicAcidType.DNA,
                    mode=FoldingMode.MFE,
                    temperature_c=self.structure_temp_c,
                    compute_probs=False,
                    render_svg=True,
                    cancel_event=cancel_event,
                )
                dg_kcal = fold_res.energy_kcal if fold_res.energy_kcal is not None else 0.0
                is_valid = dg_kcal >= -2.0
                engine_tag = f"[RNAstructure, {self.structure_temp_c:.1f}°C]"
                if is_valid:
                    msg = f"ΔG = {dg_kcal:.2f} kcal/mol (基準: > -2.0 kcal/mol) {engine_tag}"
                else:
                    msg = f"ΔG = {dg_kcal:.2f} kcal/mol {engine_tag}"

                results.append(ValidationResult(is_valid, msg, "ヘアピン構造"))
                secondary_structures.append(
                    SecondaryStructure(
                        category_name="Hairpin",
                        primer="",
                        message=msg,
                        structure=fold_res.dot_bracket,
                        is_valid=is_valid,
                        engine="RNAstructure",
                        dot_bracket=fold_res.dot_bracket,
                        seq1=fold_res.sequence,
                        pairs=[(bp.i, bp.j) for bp in fold_res.pairs],
                        raw_svg=fold_res.svg_layout.raw_svg if fold_res.svg_layout else "",
                    )
                )
                return results, secondary_structures
            except CalculationCancelledError:
                raise
            except Exception as exc:
                results.append(
                    ValidationResult(
                        True,
                        f"RNAstructure でのヘアピン計算に失敗したためスキップしました: {exc}",
                        "ヘアピン構造",
                    )
                )
                return results, secondary_structures

        try:
            hairpin_res = self.primer3_engine.calc_hairpin(seq)
            dg_kcal = hairpin_res.dg / 1000.0
            struct_str = hairpin_res.ascii_structure if hairpin_res.ascii_structure else ""
            p_seq1, _, parsed_pairs, db, sb = parse_primer3_ascii(struct_str, is_dimer=False)
            is_valid = dg_kcal >= -2.0

            if not is_valid:
                msg = f"ΔG = {dg_kcal:.2f} kcal/mol, Tm = {hairpin_res.tm:.1f}°C"
            else:
                msg = f"ΔG = {dg_kcal:.2f} kcal/mol, Tm = {hairpin_res.tm:.1f}°C (基準: > -2.0 kcal/mol)"

            results.append(ValidationResult(is_valid, msg, "ヘアピン構造"))
            secondary_structures.append(
                SecondaryStructure(
                    "Hairpin",
                    "",
                    msg,
                    struct_str,
                    is_valid=is_valid,
                    engine="primer3",
                    dot_bracket=db,
                    seq1=p_seq1 or seq,
                    pairs=[(bp.i, bp.j) for bp in parsed_pairs],
                    strand_break=sb,
                )
            )
        except RuntimeError as e:
            if "shorter than 60bp" in str(e).lower():
                results.append(
                    ValidationResult(
                        True,
                        f"配列が60bpを超えるため、Primer3によるヘアピン予測をスキップしました (長さ: {len(seq)}bp)",
                        "二次構造予測",
                    )
                )

        return results, secondary_structures

    def check_homodimer(
        self, seq: str, cancel_event: Optional[threading.Event] = None
    ) -> Tuple[List[ValidationResult], List[SecondaryStructure]]:
        """自己二量体 (Self-Dimer) を評価し、強固な二量体形成能があれば警告を返す。"""
        results: List[ValidationResult] = []
        secondary_structures: List[SecondaryStructure] = []

        if self._should_use_rnastructure(seq):
            if not self.rnastructure_engine.is_available():
                return results, secondary_structures

            try:
                dimer_res = self.rnastructure_engine.fold_dimer(
                    seq1=seq,
                    seq2=seq,
                    nucleic_acid=NucleicAcidType.DNA,
                    temperature_c=self.structure_temp_c,
                    render_svg=True,
                    cancel_event=cancel_event,
                )
                dg_kcal = dimer_res.energy_kcal if dimer_res.energy_kcal is not None else 0.0
                is_valid = dg_kcal >= -5.0
                engine_tag = f"[RNAstructure bifold, {self.structure_temp_c:.1f}°C]"
                if is_valid:
                    msg = f"ΔG = {dg_kcal:.2f} kcal/mol (基準: > -5.0 kcal/mol) {engine_tag}"
                else:
                    msg = f"ΔG = {dg_kcal:.2f} kcal/mol {engine_tag}"

                results.append(ValidationResult(is_valid, msg, "Self-Dimer"))
                secondary_structures.append(
                    SecondaryStructure(
                        category_name="Self-Dimer",
                        primer="",
                        message=msg,
                        structure=dimer_res.ascii_structure,
                        is_valid=is_valid,
                        engine="RNAstructure",
                        dot_bracket=dimer_res.dot_bracket,
                        seq1=dimer_res.seq1,
                        seq2=dimer_res.seq2,
                        pairs=[(bp.i, bp.j) for bp in dimer_res.pairs],
                        strand_break=dimer_res.strand_break,
                        raw_svg=dimer_res.svg_layout.raw_svg if dimer_res.svg_layout else "",
                    )
                )
                return results, secondary_structures
            except CalculationCancelledError:
                raise
            except Exception as exc:
                results.append(
                    ValidationResult(
                        True,
                        f"RNAstructure での Self-Dimer 計算に失敗したためスキップしました: {exc}",
                        "Self-Dimer",
                    )
                )
                return results, secondary_structures

        try:
            homodimer_res = self.primer3_engine.calc_homodimer(seq)
            dg_kcal = homodimer_res.dg / 1000.0
            struct_str = homodimer_res.ascii_structure if homodimer_res.ascii_structure else ""
            p_seq1, p_seq2, parsed_pairs, db, sb = parse_primer3_ascii(struct_str, is_dimer=True)
            is_valid = dg_kcal >= -5.0

            if not is_valid:
                msg = f"ΔG = {dg_kcal:.2f} kcal/mol, Tm = {homodimer_res.tm:.1f}°C"
            else:
                msg = f"ΔG = {dg_kcal:.2f} kcal/mol, Tm = {homodimer_res.tm:.1f}°C (基準: > -5.0 kcal/mol)"

            results.append(ValidationResult(is_valid, msg, "Self-Dimer"))
            secondary_structures.append(
                SecondaryStructure(
                    "Self-Dimer",
                    "",
                    msg,
                    struct_str,
                    is_valid=is_valid,
                    engine="primer3",
                    dot_bracket=db,
                    seq1=p_seq1 or seq,
                    seq2=p_seq2 or seq,
                    pairs=[(bp.i, bp.j) for bp in parsed_pairs],
                    strand_break=sb if sb is not None else len(seq),
                )
            )
        except RuntimeError as e:
            if "shorter than 60bp" in str(e).lower():
                pass

        return results, secondary_structures

    def check_heterodimer(
        self, fwd_seq: str, rev_seq: str, cancel_event: Optional[threading.Event] = None
    ) -> Tuple[List[ValidationResult], List[SecondaryStructure]]:
        """Fwd-Rev 間のヘテロ二量体 (Hetero-Dimer) を評価し、強固な結合があれば警告を返す。"""
        results: List[ValidationResult] = []
        secondary_structures: List[SecondaryStructure] = []

        if self._should_use_rnastructure(fwd_seq, rev_seq):
            if not self.rnastructure_engine.is_available():
                results.append(
                    ValidationResult(
                        True,
                        self._missing_rnastructure_message("ヘテロ二量体予測"),
                        "Hetero-Dimer",
                    )
                )
                return results, secondary_structures

            try:
                dimer_res = self.rnastructure_engine.fold_dimer(
                    seq1=fwd_seq,
                    seq2=rev_seq,
                    nucleic_acid=NucleicAcidType.DNA,
                    temperature_c=self.structure_temp_c,
                    render_svg=True,
                    cancel_event=cancel_event,
                )
                dg_kcal = dimer_res.energy_kcal if dimer_res.energy_kcal is not None else 0.0
                is_valid = dg_kcal >= -5.0
                engine_tag = f"[RNAstructure bifold, {self.structure_temp_c:.1f}°C]"
                if is_valid:
                    msg = f"ΔG = {dg_kcal:.2f} kcal/mol (基準: > -5.0 kcal/mol) {engine_tag}"
                else:
                    msg = f"ΔG = {dg_kcal:.2f} kcal/mol {engine_tag}"

                results.append(ValidationResult(is_valid, msg, "Hetero-Dimer"))
                secondary_structures.append(
                    SecondaryStructure(
                        category_name="Hetero-Dimer",
                        primer="",
                        message=msg,
                        structure=dimer_res.ascii_structure,
                        is_valid=is_valid,
                        engine="RNAstructure",
                        dot_bracket=dimer_res.dot_bracket,
                        seq1=dimer_res.seq1,
                        seq2=dimer_res.seq2,
                        pairs=[(bp.i, bp.j) for bp in dimer_res.pairs],
                        strand_break=dimer_res.strand_break,
                        raw_svg=dimer_res.svg_layout.raw_svg if dimer_res.svg_layout else "",
                    )
                )
                return results, secondary_structures
            except CalculationCancelledError:
                raise
            except Exception as exc:
                results.append(
                    ValidationResult(
                        True,
                        f"RNAstructure でのヘテロ二量体計算に失敗したためスキップしました: {exc}",
                        "Hetero-Dimer",
                    )
                )
                return results, secondary_structures

        try:
            hetero_res = self.primer3_engine.calc_heterodimer(fwd_seq, rev_seq)
            dg_kcal = hetero_res.dg / 1000.0
            struct_str = hetero_res.ascii_structure if hetero_res.ascii_structure else ""
            p_seq1, p_seq2, parsed_pairs, db, sb = parse_primer3_ascii(struct_str, is_dimer=True)
            is_valid = dg_kcal >= -5.0

            if not is_valid:
                msg = f"ΔG = {dg_kcal:.2f} kcal/mol, Tm = {hetero_res.tm:.1f}°C"
            else:
                msg = f"ΔG = {dg_kcal:.2f} kcal/mol, Tm = {hetero_res.tm:.1f}°C (基準: > -5.0 kcal/mol)"

            results.append(ValidationResult(is_valid, msg, "Hetero-Dimer"))
            secondary_structures.append(
                SecondaryStructure(
                    "Hetero-Dimer",
                    "",
                    msg,
                    struct_str,
                    is_valid=is_valid,
                    engine="primer3",
                    dot_bracket=db,
                    seq1=p_seq1 or fwd_seq,
                    seq2=p_seq2 or rev_seq,
                    pairs=[(bp.i, bp.j) for bp in parsed_pairs],
                    strand_break=sb if sb is not None else len(fwd_seq),
                )
            )
        except RuntimeError as e:
            if "shorter than 60bp" in str(e).lower():
                results.append(
                    ValidationResult(
                        True,
                        "プライマー配列のいずれかが60bpを超えるため、Primer3によるヘテロ二量体予測をスキップしました。",
                        "Hetero-Dimer",
                    )
                )

        return results, secondary_structures
