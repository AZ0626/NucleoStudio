import unittest

from core.structure.ct_parser import (
    assign_pseudoknot_levels,
    compute_roi_accessibility,
    detect_start_codons,
    detect_wge_rois,
    find_motif_rois,
    find_sequence_rois,
    format_constraint_file,
    generate_circular_layout,
    pairs_to_dot_bracket,
    parse_constraint_inputs,
    parse_ct,
    parse_draw_svg,
    parse_primer3_ascii,
    parse_probability_plot_text,
    parse_probability_plot_text_with_linker,
)
from primer3 import thermoanalysis
from core.structure.models import FoldingConstraint, RegionOfInterest


class TestCtParserAndUtilities(unittest.TestCase):
    def test_parse_ct_with_energy_and_without_energy(self):
        ct_with_energy = """\
    6  ENERGY = -4.2   seq1
    1 G       0    2    6    1
    2 G       1    3    5    2
    3 A       2    4    0    3
    4 A       3    5    0    4
    5 C       4    6    2    5
    6 C       5    0    1    6
"""
        structs = parse_ct(ct_with_energy)
        self.assertEqual(len(structs), 1)
        self.assertAlmostEqual(structs[0].energy_kcal, -4.2)
        self.assertEqual(structs[0].sequence, "GGAACC")
        self.assertEqual(structs[0].dot_bracket, "((..))")

        # ProbKnot 等 ENERGY なしの CT ヘッダ
        ct_no_energy = """\
    6  seq_probknot
    1 G       0    2    4    1
    2 C       1    3    5    2
    3 A       2    4    0    3
    4 C       3    5    1    4
    5 G       4    6    2    5
    6 U       5    0    0    6
"""
        structs2 = parse_ct(ct_no_energy)
        self.assertEqual(len(structs2), 1)
        self.assertIsNone(structs2[0].energy_kcal)
        # (1,4) と (2,5) は交差（シュードノット）
        levels = {bp.level for bp in structs2[0].pairs}
        self.assertEqual(levels, {0, 1})
        self.assertIn("[", structs2[0].dot_bracket)
        self.assertIn("(", structs2[0].dot_bracket)

    def test_parse_bifold_ct_with_iii_and_three_i_linkers(self):
        # 1行の III リンカー
        ct_iii = """\
    7  ENERGY = -6.1   dimer
    1 A       0    2    7    1
    2 C       1    3    6    2
    3 G       2    4    0    3
    4 III     3    5    0    4
    5 C       4    6    0    5
    6 G       5    7    2    6
    7 U       6    0    1    7
"""
        structs = parse_ct(ct_iii)
        self.assertEqual(len(structs), 1)
        st = structs[0]
        self.assertEqual(st.sequence, "ACGCGU")
        self.assertEqual(st.strand_break, 3)
        self.assertEqual([(p.i, p.j) for p in st.pairs], [(1, 6), (2, 5)])
        self.assertEqual(st.dot_bracket, "((.&.))")

        # 3行の I リンカー
        ct_three_i = """\
    9  ENERGY = -3.0   dimer2
    1 A       0    2    9    1
    2 G       1    3    8    2
    3 C       2    4    0    3
    4 I       3    5    0    4
    5 I       4    6    0    5
    6 I       5    7    0    6
    7 G       6    8    0    7
    8 C       7    9    2    8
    9 U       8    0    1    9
"""
        structs2 = parse_ct(ct_three_i)
        self.assertEqual(len(structs2), 1)
        st2 = structs2[0]
        self.assertEqual(st2.sequence, "AGCGCU")
        self.assertEqual(st2.strand_break, 3)
        self.assertEqual([(p.i, p.j) for p in st2.pairs], [(1, 6), (2, 5)])
        self.assertEqual(st2.dot_bracket, "((.&.))")

    def test_pseudoknot_stem_priority_and_dot_bracket(self):
        # 長いステム (1,12),(2,11),(3,10) が () になり、交差する短いステム (5,15) が [] になる
        pairs = assign_pseudoknot_levels([(1, 12), (2, 11), (3, 10), (5, 15)])
        by_pair = {(p.i, p.j): p.level for p in pairs}
        self.assertEqual(by_pair[(1, 12)], 0)
        self.assertEqual(by_pair[(2, 11)], 0)
        self.assertEqual(by_pair[(3, 10)], 0)
        self.assertEqual(by_pair[(5, 15)], 1)
        db = pairs_to_dot_bracket(16, pairs)
        self.assertEqual(db, "(((.[....)))..].")

    def test_probability_plot_text_parsing(self):
        prob_txt = """\
4
i\tj\t-log10(Probability)
1\t4\t0.0
2\t3\t1.0
"""
        pair_probs, unpaired = parse_probability_plot_text(prob_txt, 4)
        self.assertAlmostEqual(pair_probs[(1, 4)], 1.0, places=5)
        self.assertAlmostEqual(pair_probs[(2, 3)], 0.1, places=5)
        self.assertAlmostEqual(unpaired[0], 0.0, places=5)
        self.assertAlmostEqual(unpaired[1], 0.9, places=5)
        self.assertAlmostEqual(unpaired[2], 0.9, places=5)
        self.assertAlmostEqual(unpaired[3], 0.0, places=5)

    def test_constraint_formatting_and_input_parsing(self):
        con = parse_constraint_inputs(
            ss_spec="2-4, 8",
            ds_spec="1",
            forced_pairs_spec="1:10, 5-6",
            forbidden_pairs_spec="3:9",
            seq_len=12,
        )
        self.assertEqual(con.single_stranded, [2, 3, 4, 8])
        self.assertEqual(con.double_stranded, [1])
        self.assertEqual(con.forced_pairs, [(1, 10), (5, 6)])
        self.assertEqual(con.forbidden_pairs, [(3, 9)])

        text = format_constraint_file(con)
        self.assertIn("DS:\n1\n-1", text)
        self.assertIn("SS:\n2\n3\n4\n8\n-1", text)
        self.assertIn("Pairs:\n1 10\n5 6\n-1 -1", text)
        self.assertIn("Forbids:\n3 9\n-1 -1", text)

        with self.assertRaises(ValueError):
            parse_constraint_inputs(ss_spec="1-20", seq_len=10)

    def test_svg_parse_and_fallback_layout(self):
        pairs = assign_pseudoknot_levels([(1, 4)])
        sample_svg = """\
<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">
  <text x="20" y="30" fill="#ff0000">G</text>
  <text x="40" y="30" fill="#000000">A</text>
  <text x="60" y="30" fill="#000000">U</text>
  <text x="80" y="30" fill="#ff0000">C</text>
</svg>
"""
        layout = parse_draw_svg(sample_svg, "GAUC", pairs)
        self.assertFalse(layout.is_fallback)
        self.assertEqual(len(layout.nucleotides), 4)
        self.assertEqual([n.base for n in layout.nucleotides], ["G", "A", "U", "C"])

        # 塩基数が不一致なら円周フォールバック
        fallback = parse_draw_svg("<svg><text x='10' y='10'>A</text></svg>", "GAUC", pairs)
        self.assertTrue(fallback.is_fallback)
        self.assertEqual(len(fallback.nucleotides), 4)

        circ = generate_circular_layout("GAUCGA", pairs, strand_break=3)
        self.assertTrue(circ.is_fallback)
        self.assertEqual(len(circ.nucleotides), 6)

    def test_wge_roi_detection_and_accessibility(self):
        seq = "GGGGAAGAAGAACUUCAAUGGCU"
        rois = detect_wge_rois(seq)
        names = [r.name for r in rois]
        self.assertTrue(any("GAA" in n for n in names))
        self.assertTrue(any("AUG" in n for n in names))

        caa_rois = find_motif_rois(seq, "CAA", "IGR開始(CAA)")
        self.assertEqual(len(caa_rois), 1)
        self.assertEqual((caa_rois[0].start, caa_rois[0].end), (16, 18))

        probs = [0.8] * len(seq)
        probs[15] = 0.2
        probs[16] = 0.4
        probs[17] = 0.6
        pairs = assign_pseudoknot_levels([(1, 10), (2, 9), (5, 16)])
        acc = compute_roi_accessibility(caa_rois, pairs, probs)
        self.assertEqual(len(acc), 1)
        self.assertAlmostEqual(acc[0].mean_unpaired_prob, 0.4, places=5)
        self.assertEqual(acc[0].pseudoknot_bases, 1)

    def test_parse_primer3_ascii_hairpin_and_dimers(self):
        ta = thermoanalysis.ThermoAnalysis()

        hp = ta.calc_hairpin("AAAAAGCGCTTAAAGCGCGGGG", output_structure=True)
        s1, s2, pairs, db, sb = parse_primer3_ascii(hp.ascii_structure, is_dimer=False)
        self.assertEqual(s1, "AAAAAGCGCTTAAAGCGCGGGG")
        self.assertEqual(s2, "")
        self.assertIsNone(sb)
        self.assertEqual(len(pairs), 5)
        self.assertEqual(db.count("("), 5)
        self.assertEqual(db.count(")"), 5)

        hd = ta.calc_homodimer("ATGCATGCATGCATGC", output_structure=True)
        s1, s2, pairs, db, sb = parse_primer3_ascii(hd.ascii_structure, is_dimer=True)
        self.assertEqual(s1, "ATGCATGCATGCATGC")
        self.assertEqual(s2, "ATGCATGCATGCATGC")
        self.assertEqual(sb, 16)
        self.assertEqual(len(pairs), 14)
        self.assertIn("&", db)

        ht = ta.calc_heterodimer("AAAAGCGCAATCGCTTTT", "CCCCGCGATTGCGCGGGG", output_structure=True)
        s1, s2, pairs, db, sb = parse_primer3_ascii(ht.ascii_structure, is_dimer=True)
        self.assertEqual(s1, "AAAAGCGCAATCGCTTTT")
        self.assertEqual(s2, "CCCCGCGATTGCGCGGGG")
        self.assertEqual(sb, 18)
        self.assertEqual(len(pairs), 10)
        self.assertTrue(all(p.i <= 18 < p.j for p in pairs))

        # 構造なしの場合
        empty_res = parse_primer3_ascii("", is_dimer=False)
        self.assertEqual(empty_res, ("", "", [], "", None))

    def test_probability_plot_with_linker_and_detect_start_codons(self):
        # 鎖1長=3, リンカー3文字(4,5,6), 鎖2長=3 -> 生座標1..9
        prob_txt = """\
9
i\tj\t-log10(Probability)
1\t9\t0.0
2\t5\t0.0
3\t7\t1.0
"""
        pairs, unpaired = parse_probability_plot_text_with_linker(prob_txt, len1=3, len2=3, linker_len=3)
        self.assertEqual(len(unpaired), 6)
        self.assertIn((1, 6), pairs)
        self.assertIn((3, 4), pairs)
        # リンカー (pos 5) との偽対合は除外されていること
        self.assertEqual(len(pairs), 2)
        self.assertAlmostEqual(unpaired[0], 0.0, places=5)
        self.assertAlmostEqual(unpaired[5], 0.0, places=5)

        rois = detect_start_codons("CCATGGG", "AAAUGTT")
        self.assertEqual(len(rois), 2)
        self.assertEqual((rois[0].start, rois[0].end), (3, 5))
        self.assertEqual((rois[1].start, rois[1].end), (10, 12))
        self.assertIn("鎖1", rois[0].name)
        self.assertIn("鎖2", rois[1].name)

    def test_find_sequence_rois_arbitrary_queries_with_tu_and_two_strands(self):
        queries = [
            {"sequence": "ATG", "name": "開始モチーフ", "color": "#f59e0b"},
            {"sequence": "GAAGAA", "name": "GAA配列", "color": "#0ea5e9"},
        ]
        found = find_sequence_rois("GGGAUGAAGGG", "GAAGAACCCAUG", queries=queries)
        self.assertEqual(len(found), 3)
        self.assertEqual((found[0].start, found[0].end), (4, 6))
        self.assertEqual(found[0].name, "開始モチーフ #1 (鎖1)")
        self.assertEqual((found[1].start, found[1].end), (21, 23))
        self.assertEqual(found[1].name, "開始モチーフ #2 (鎖2)")
        self.assertEqual((found[2].start, found[2].end), (12, 17))
        self.assertEqual(found[2].name, "GAA配列 (鎖2)")


if __name__ == "__main__":
    unittest.main()
