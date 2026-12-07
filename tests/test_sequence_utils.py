import unittest

from core.sequence_utils import PROMOTER_DEFINITIONS, transcribe_dna, transcription


class TestSequenceUtilsPromoter(unittest.TestCase):
    def test_t7_promoter_transcribes_from_plus_one(self):
        seq = "ccc" + PROMOTER_DEFINITIONS["T7"] + "GGGAAATTT[comment]"
        res = transcribe_dna(seq, use_promoter=True)
        self.assertTrue(res.promoter_used)
        self.assertEqual(res.promoter_name, "T7")
        self.assertEqual(res.promoter_start, 4)
        self.assertEqual(res.promoter_end, 20)
        self.assertEqual(res.tss_position, 21)
        self.assertEqual(res.rna_sequence, "GGGAAAUUU")
        self.assertIn("T7プロモーター検出", res.note)

    def test_sp6_and_t3_promoters(self):
        sp6_seq = PROMOTER_DEFINITIONS["SP6"] + "GATGAC"
        res_sp6 = transcribe_dna(sp6_seq, use_promoter=True)
        self.assertEqual(res_sp6.promoter_name, "SP6")
        self.assertEqual(res_sp6.rna_sequence, "GAUGAC")

        t3_seq = "AAA" + PROMOTER_DEFINITIONS["T3"] + "GGATC"
        res_t3 = transcribe_dna(t3_seq, use_promoter=True)
        self.assertEqual(res_t3.promoter_name, "T3")
        self.assertEqual(res_t3.rna_sequence, "GGAUC")

    def test_promoter_fallback_and_disabled_mode(self):
        seq = "ATGCCATGA"
        res_fallback = transcribe_dna(seq, use_promoter=True)
        self.assertFalse(res_fallback.promoter_used)
        self.assertIsNone(res_fallback.promoter_name)
        self.assertEqual(res_fallback.rna_sequence, "AUGCCAUGA")
        self.assertIn("未検出", res_fallback.note)

        t7_only = PROMOTER_DEFINITIONS["T7"]
        res_off = transcribe_dna(t7_only + "GGG", use_promoter=False)
        self.assertFalse(res_off.promoter_used)
        self.assertEqual(res_off.rna_sequence, "UAAUACGACUCACUAUAGGG")
        self.assertEqual(transcription(seq), "AUGCCAUGA")

    def test_promoter_with_empty_downstream_region(self):
        res = transcribe_dna(PROMOTER_DEFINITIONS["T7"], use_promoter=True)
        self.assertTrue(res.promoter_used)
        self.assertEqual(res.rna_sequence, "")
        self.assertIn("ありません", res.note)


if __name__ == "__main__":
    unittest.main()
