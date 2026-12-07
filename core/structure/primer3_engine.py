# ==============================================================================
# NucleoStudio - core/structure/primer3_engine.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

from primer3 import thermoanalysis


class Primer3Engine:
    """primer3-py を用いた DNA プライマー Tm・≤60bp 二次構造計算ラッパー"""

    name = "primer3"
    MAX_SEQ_LENGTH = 60

    def __init__(
        self,
        mv_conc: float = 50.0,
        dv_conc: float = 2.0,
        dntp_conc: float = 0.4,
        dna_conc: float = 200.0,
    ):
        self.ta_obj = thermoanalysis.ThermoAnalysis()
        self.set_thermo_args(
            mv_conc=mv_conc,
            dv_conc=dv_conc,
            dntp_conc=dntp_conc,
            dna_conc=dna_conc,
        )

    def set_thermo_args(
        self,
        mv_conc: float = 50.0,
        dv_conc: float = 2.0,
        dntp_conc: float = 0.4,
        dna_conc: float = 200.0,
    ) -> None:
        self.ta_obj.set_thermo_args(
            mv_conc=mv_conc,
            dv_conc=dv_conc,
            dntp_conc=dntp_conc,
            dna_conc=dna_conc,
        )

    def calc_tm(self, seq: str) -> float:
        if not seq:
            return 0.0
        return float(self.ta_obj.calc_tm(seq))

    def calc_hairpin(self, seq: str):
        return self.ta_obj.calc_hairpin(seq, output_structure=True)

    def calc_homodimer(self, seq: str):
        return self.ta_obj.calc_homodimer(seq, output_structure=True)

    def calc_heterodimer(self, fwd_seq: str, rev_seq: str):
        return self.ta_obj.calc_heterodimer(fwd_seq, rev_seq, output_structure=True)
