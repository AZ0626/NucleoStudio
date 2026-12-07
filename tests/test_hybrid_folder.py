import unittest
from pathlib import Path
from unittest.mock import MagicMock

from core.config import RNAstructureStatus
from core.structure.hybrid_folder import (
    _BUILTIN_HYBRID_STACKS,
    _BUILTIN_INIT_DH,
    _BUILTIN_INIT_DS,
    _BUILTIN_TERM_AU_DH,
    _BUILTIN_TERM_AU_DS,
    _parse_hybrid_tables,
    compute_hybrid_stack_dg,
    fold_dna_rna_hybrid,
)
from core.structure.models import FoldingConstraint, FoldingMode, NucleicAcidType
from core.structure.rnastructure_engine import RNAstructureEngine


class TestHybridFolder(unittest.TestCase):
    def test_sugimoto_1995_37c_values_and_asymmetry(self):
        dt_dir = Path(__file__).resolve().parent.parent / "bin" / "rnastructure" / "data_tables"
        if dt_dir.is_dir() and (dt_dir / "stackdr.dh").is_file():
            stacks, init_p = _parse_hybrid_tables(dt_dir)
        else:
            stacks = _BUILTIN_HYBRID_STACKS
            init_p = (_BUILTIN_INIT_DH, _BUILTIN_INIT_DS, _BUILTIN_TERM_AU_DH, _BUILTIN_TERM_AU_DS)

        dg_stacks, dg_init, _ = compute_hybrid_stack_dg(stacks, init_p, 37.0)
        self.assertAlmostEqual(dg_init, 3.11, delta=0.05)
        # rAA/dTT vs rUU/dAA (Sugimoto 1995: rA/dT 系がより安定)
        self.assertAlmostEqual(dg_stacks[("A", "U", "A", "U")], -1.0, delta=0.08)
        self.assertAlmostEqual(dg_stacks[("U", "A", "U", "A")], -0.2, delta=0.08)
        self.assertLess(dg_stacks[("A", "U", "A", "U")], dg_stacks[("U", "A", "U", "A")])
        # rGG/dCC vs rCC/dGG
        self.assertAlmostEqual(dg_stacks[("G", "C", "G", "C")], -2.9, delta=0.08)
        self.assertAlmostEqual(dg_stacks[("C", "G", "C", "G")], -2.1, delta=0.08)

    def test_fold_dna_rna_hybrid_complementary_and_swapped_orientation(self):
        mock_engine = MagicMock(spec=RNAstructureEngine)
        mock_engine.status = RNAstructureStatus(available=False, message="mock")
        mock_engine.is_available.return_value = False

        # RNA 5'-GGGAAACCC-3' と DNA 5'-GGGTTTCCC-3'（完全相補逆平行）
        res1 = fold_dna_rna_hybrid(
            seq1="GGGAAACCC",
            seq2="GGGTTTCCC",
            strand1_na=NucleicAcidType.RNA,
            strand2_na=NucleicAcidType.DNA,
            temperature_c=26.0,
            rnastructure_engine=mock_engine,
        )
        self.assertEqual(res1.strand_break, 9)
        self.assertEqual(res1.strand1_type, "rna")
        self.assertEqual(res1.strand2_type, "dna")
        self.assertEqual(len(res1.intermolecular_pairs), 9)
        self.assertLess(res1.energy_kcal, -10.0)
        self.assertIn("&", res1.dot_bracket)

        # 鎖1=DNA, 鎖2=RNA に入れ替えても同じく9塩基対・等しい安定性
        res2 = fold_dna_rna_hybrid(
            seq1="GGGTTTCCC",
            seq2="GGGAAACCC",
            strand1_na=NucleicAcidType.DNA,
            strand2_na=NucleicAcidType.RNA,
            temperature_c=26.0,
            rnastructure_engine=mock_engine,
        )
        self.assertEqual(len(res2.intermolecular_pairs), 9)
        self.assertAlmostEqual(res1.energy_kcal, res2.energy_kcal, delta=0.05)

    def test_fold_dna_rna_hybrid_respects_forbidden_constraint(self):
        mock_engine = MagicMock(spec=RNAstructureEngine)
        mock_engine.status = RNAstructureStatus(available=False, message="mock")
        mock_engine.is_available.return_value = False

        # 5番目の rA(5) と DNA dT(5) -> global (5, 9+5=14) を禁止または一本鎖強制
        con = FoldingConstraint(single_stranded=[4, 5, 6])
        res = fold_dna_rna_hybrid(
            seq1="GGGAAACCC",
            seq2="GGGTTTCCC",
            strand1_na=NucleicAcidType.RNA,
            strand2_na=NucleicAcidType.DNA,
            temperature_c=26.0,
            constraint=con,
            rnastructure_engine=mock_engine,
        )
        paired_positions = {bp.i for bp in res.pairs} | {bp.j for bp in res.pairs}
        self.assertFalse({4, 5, 6} & paired_positions)


if __name__ == "__main__":
    unittest.main()
