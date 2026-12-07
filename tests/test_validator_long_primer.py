import json
import unittest
from unittest.mock import MagicMock

from core.config import AppConfig, RNAstructureStatus
from core.structure.models import (
    BasePair,
    CtStructure,
    FoldingMode,
    FoldResult,
    NucleicAcidType,
    RegionOfInterest,
    RiboswitchComparisonResult,
    RoiAccessibility,
)
from core.structure.rnastructure_engine import RNAstructureEngine
from core.validator import PrimerValidator


class TestValidatorLongPrimerAndCompatibility(unittest.TestCase):
    def test_long_primer_uses_rnastructure_fallback_when_available(self):
        long_fwd = "A" * 20 + "GCGCGCGCGCATATATGCGC" + "C" * 15 + "ATGCTAGCTAGCTAGCATGC"  # 75mer
        long_rev = "T" * 20 + "ATATATATGCGCGCGCATAT" + "G" * 15 + "GCTAGCTAGCTAGCATCGAT"  # 75mer
        template = (
            "GGGG"
            + long_fwd[-20:]
            + ("ATGC" * 30)
            + "ATCGATGCTAGCTAGCTAGC"
            + "TTTT"
        )

        mock_engine = MagicMock(spec=RNAstructureEngine)
        mock_engine.is_available.return_value = True
        mock_engine.fold_single.return_value = FoldResult(
            sequence=long_fwd,
            nucleic_acid=NucleicAcidType.DNA,
            mode=FoldingMode.MFE,
            temperature_c=55.0,
            energy_kcal=-3.4,
            dot_bracket="((...))" + "." * (len(long_fwd) - 7),
            pairs=[BasePair(1, 7, level=0)],
        )
        from core.structure.models import DimerResult

        mock_engine.fold_dimer.return_value = DimerResult(
            seq1=long_fwd,
            seq2=long_rev,
            nucleic_acid=NucleicAcidType.DNA,
            temperature_c=55.0,
            energy_kcal=-6.2,
            dot_bracket="." * len(long_fwd) + "&" + "." * len(long_rev),
            pairs=[BasePair(1, len(long_fwd) + 5, level=0)],
            intermolecular_pairs=[BasePair(1, len(long_fwd) + 5, level=0)],
            intramolecular_pairs_1=[],
            intramolecular_pairs_2=[],
            strand_break=len(long_fwd),
            ascii_structure="5' AAA 3'\n   |||   \n3' TTT 5'",
        )

        validator = PrimerValidator(
            fwd_primer=long_fwd,
            rev_primer=long_rev,
            template=template,
            is_final_pcr=False,
            structure_engine_mode="auto",
            structure_temp_c=55.0,
            rnastructure_engine=mock_engine,
        )
        fwd_res, rev_res = validator.execute()

        hp_msgs = [r for r in fwd_res if r.category == "ヘアピン構造"]
        self_msgs = [r for r in fwd_res if r.category == "Self-Dimer"]
        hetero_msgs = [r for r in rev_res if r.category == "Hetero-Dimer"]

        self.assertEqual(len(hp_msgs), 1)
        self.assertFalse(hp_msgs[0].is_valid)
        self.assertIn("RNAstructure", hp_msgs[0].message)
        self.assertEqual(len(self_msgs), 1)
        self.assertFalse(self_msgs[0].is_valid)
        self.assertEqual(len(hetero_msgs), 1)
        self.assertFalse(hetero_msgs[0].is_valid)

        vis_data = validator.get_visualization_data()
        self.assertEqual(len(vis_data.thermo_warnings), 5)
        self.assertTrue(all(s.dot_bracket for s in vis_data.thermo_warnings))

    def test_long_primer_graceful_skip_when_rnastructure_missing(self):
        long_fwd = "ACGT" * 18  # 72mer
        long_rev = "TGCA" * 18  # 72mer
        template = long_fwd + ("AAAA" * 20) + "TGCATGCATGCATGCATGCA"

        unavailable_engine = RNAstructureEngine(
            status=RNAstructureStatus(available=False, message="not installed")
        )
        validator = PrimerValidator(
            fwd_primer=long_fwd,
            rev_primer=long_rev,
            template=template,
            is_final_pcr=False,
            rnastructure_engine=unavailable_engine,
        )
        fwd_res, _rev_res = validator.execute()
        skip_msgs = [r for r in fwd_res if "RNAstructure が未検出" in r.message]
        self.assertTrue(skip_msgs)
        self.assertTrue(all(r.is_valid for r in skip_msgs))

    def test_short_primer_backward_compatibility_with_primer3(self):
        fwd = "GCGCGCGCGCATATATGCGCGCGC"
        rev = "ATATATGCGCGCGCGCGCATATAT"
        template = "CCCC" + fwd + ("AAAA" * 10) + "ATATATGCGCGCGCGCGCATATAT" + "GGGG"

        unavailable_engine = RNAstructureEngine(
            status=RNAstructureStatus(available=False, message="not installed")
        )
        validator = PrimerValidator(
            fwd_primer=fwd,
            rev_primer=rev,
            template=template,
            is_final_pcr=True,
            rnastructure_engine=unavailable_engine,
        )
        steps = []
        fwd_res, rev_res = validator.execute(on_progress=steps.append)
        self.assertGreaterEqual(len(steps), 4)
        self.assertTrue(any(r.category == "ヘアピン構造" for r in fwd_res))
        self.assertTrue(any(r.category == "Hetero-Dimer" for r in rev_res))

        vis = validator.get_visualization_data()
        hp_structs = [s for s in vis.thermo_warnings if s.category_name == "Hairpin"]
        dimer_structs = [s for s in vis.thermo_warnings if s.category_name in ("Self-Dimer", "Hetero-Dimer")]
        self.assertTrue(any(len(s.pairs) > 0 and "(" in s.dot_bracket for s in hp_structs))
        self.assertTrue(any("&" in s.dot_bracket and s.strand_break is not None for s in dimer_structs))


if __name__ == "__main__":
    unittest.main()
