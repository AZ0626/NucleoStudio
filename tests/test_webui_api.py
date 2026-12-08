import json
import time
import unittest
from unittest.mock import MagicMock

from core.config import AppConfig, RNAstructureStatus
from core.structure.models import (
    BasePair,
    CtStructure,
    DimerResult,
    FoldingMode,
    FoldResult,
    NucleicAcidType,
)
from core.structure.rnastructure_engine import RNAstructureEngine
from webui.api import NucleoStudioApi


class TestWebUiApi(unittest.TestCase):
    def _wait_job(self, api: NucleoStudioApi, job_id: str, timeout: float = 5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            res = api.poll_job(job_id)
            if res["status"] not in ("running", "cancelling"):
                return res
            time.sleep(0.02)
        self.fail("ジョブがタイムアウトしました")

    def test_app_info_and_primer_check_with_fornac_payload(self):
        api = NucleoStudioApi(
            config=AppConfig(primer_structure_engine="primer3"),
            rnastructure_engine=RNAstructureEngine(
                status=RNAstructureStatus(available=False, message="mock")
            ),
        )
        info = api.get_app_info()
        self.assertIn("version", info)
        self.assertIn("rnastructure", info)
        for key in ("version", "configured_dir", "using_configured_dir", "fallback_warning"):
            self.assertIn(key, info["rnastructure"])

        start = api.start_primer_check(
            {
                "fwd_primer": "GCGCGCGCGCATATATGCGCGCGC",
                "rev_primer": "ATATATGCGCGCGCGCGCATATAT",
                "template": "CCCCGCGCGCGCGCATATATGCGCGCGCAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAATATATGCGCGCGCGCGCATATATGGGG",
                "is_final_pcr": True,
                "structure_engine_mode": "primer3",
            }
        )
        self.assertTrue(start["ok"])
        job = self._wait_job(api, start["job_id"])
        self.assertEqual(job["status"], "done")
        res = job["result"]

        # JSON シリアライズ可能かつ vis_data と fornac 用構造が揃っていること
        dumped = json.dumps(res)
        self.assertIn("template_seq", dumped)
        self.assertGreater(len(res["structures"]), 0)
        self.assertTrue(any("&" in s["dot_bracket"] for s in res["structures"]))

    def test_sequence_utility_and_pcr_sim(self):
        api = NucleoStudioApi(
            config=AppConfig(),
            rnastructure_engine=RNAstructureEngine(
                status=RNAstructureStatus(available=False, message="mock")
            ),
        )
        u1 = api.run_sequence_utility("transcription", "atg [tag] cc")
        self.assertTrue(u1["ok"])
        self.assertEqual(u1["output"], "AUGCC")
        self.assertIn("未検出", u1["info_note"])

        u_t7 = api.run_sequence_utility("transcription", "CCCCCTAATACGACTCACTATAGGGATGTTT", use_promoter=True)
        self.assertTrue(u_t7["ok"])
        self.assertEqual(u_t7["output"], "GGGAUGUUU")
        self.assertEqual(u_t7["promoter_name"], "T7")

        u_t7_raw = api.run_sequence_utility("transcription", "TAATACGACTCACTATAGGG", use_promoter=False)
        self.assertTrue(u_t7_raw["ok"])
        self.assertEqual(u_t7_raw["output"], "UAAUACGACUCACUAUAGGG")
        self.assertIsNone(u_t7_raw["promoter_name"])

        u2 = api.run_sequence_utility("translation", "ATGGCCUGGUGA")
        self.assertTrue(u2["ok"])
        self.assertEqual(u2["output"], "MAW")

        sim = api.run_pcr_simulation(
            "CCCCATGGCTAGCGATCGATCGATAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAATTAACCGGTTAACCGGTTAAGGGG",
            "",
            [{"fwd": "ATGGCTAGCGATCGATCGAT", "rev": "TTAACCGGTTAACCGGTTAA"}],
        )
        self.assertTrue(sim["ok"])
        self.assertFalse(sim["failed"])
        self.assertGreater(sim["final_length"], 50)

    def test_single_constraint_and_roi_queries_mock(self):
        mock_engine = MagicMock(spec=RNAstructureEngine)
        mock_engine.status = RNAstructureStatus(available=True, message="mock")
        mock_engine.is_available.return_value = True

        fold_res = FoldResult(
            sequence="GGGAUGCCCAAACCCGGG",
            nucleic_acid=NucleicAcidType.RNA,
            mode=FoldingMode.PROBKNOT,
            temperature_c=26.0,
            energy_kcal=-3.5,
            dot_bracket="...(((.[..))).]...",
            pairs=[BasePair(4, 13, 0), BasePair(5, 12, 0), BasePair(6, 11, 0), BasePair(8, 15, 1)],
            unpaired_probs=[0.8] * 18,
            pair_probs={(4, 13): 0.9},
            suboptimal_structures=[
                CtStructure(1, "GGGAUGCCCAAACCCGGG", -3.5, [BasePair(4, 13, 0)], "...(((.[..))).]...")
            ],
        )
        mock_engine.fold_single.return_value = fold_res

        api = NucleoStudioApi(config=AppConfig(), rnastructure_engine=mock_engine)

        # U->T / T->U 変換ユーティリティ確認
        dna_conv = api.clean_rna_sequence("aug uuu", to_dna=True)
        self.assertEqual(dna_conv["sequence"], "ATGTTT")
        rna_conv = api.clean_rna_sequence("atg ttt", to_rna=True)
        self.assertEqual(rna_conv["sequence"], "AUGUUU")

        # 任意配列 ROI クエリ + 直接制約適用
        start = api.start_rna_prediction(
            {
                "complex_mode": "single",
                "sequence": "GGGAUGCCCAAACCCGGG",
                "nucleic_acid": "rna",
                "mode": "probknot",
                "temperature_c": 26.0,
                "roi_queries": [{"sequence": "ATG", "name": "開始部位", "color": "#f59e0b"}],
                "ss_spec": "1-3",
            }
        )
        self.assertTrue(start["ok"])
        job = self._wait_job(api, start["job_id"])
        self.assertEqual(job["status"], "done")
        res = job["result"]
        dumped = json.dumps(res)
        self.assertIn("unpaired_probs", dumped)
        self.assertTrue(res["constraints_applied"])
        self.assertEqual(len(res["rois"]), 1)
        self.assertEqual((res["rois"][0]["start"], res["rois"][0]["end"]), (4, 6))
        self.assertEqual(res["result"]["pk_count"], 1)
        self.assertIsNotNone(mock_engine.fold_single.call_args.kwargs["constraint"])

        # ROI クエリ空時は空リスト
        start_off = api.start_rna_prediction(
            {
                "complex_mode": "single",
                "sequence": "GGGAUGCCCAAACCCGGG",
            }
        )
        job_off = self._wait_job(api, start_off["job_id"])
        self.assertEqual(job_off["result"]["rois"], [])

    def test_complex_homo_and_hetero_hybrid_api_mock(self):
        mock_engine = MagicMock(spec=RNAstructureEngine)
        mock_engine.status = RNAstructureStatus(available=True, message="mock")
        mock_engine.is_available.return_value = True

        dimer_res = DimerResult(
            seq1="GGGAAACCC",
            seq2="GGGTTTCCC",
            nucleic_acid=NucleicAcidType.RNA,
            temperature_c=26.0,
            energy_kcal=-12.4,
            dot_bracket="(((((((((&)))))))))",
            pairs=[BasePair(1, 18, 0)],
            intermolecular_pairs=[BasePair(1, 18, 0)],
            intramolecular_pairs_1=[],
            intramolecular_pairs_2=[],
            strand_break=9,
            strand1_type="rna",
            strand2_type="dna",
            mode=FoldingMode.MFE,
        )
        mock_engine.fold_complex.return_value = dimer_res

        api = NucleoStudioApi(config=AppConfig(), rnastructure_engine=mock_engine)

        # ヘテロ (DNA-RNA ハイブリッド)
        start_het = api.start_rna_prediction(
            {
                "complex_mode": "heterodimer",
                "sequence": "GGGAAACCC",
                "sequence2": "GGGTTTCCC",
                "strand1_na": "rna",
                "strand2_na": "dna",
                "mode": "mfe",
                "temperature_c": 26.0,
                "detect_start_codon": False,
            }
        )
        self.assertTrue(start_het["ok"])
        job_het = self._wait_job(api, start_het["job_id"])
        self.assertEqual(job_het["status"], "done")
        self.assertTrue(job_het["result"]["result"]["is_hybrid"])
        self.assertEqual(job_het["result"]["result"]["strand_break"], 9)
        self.assertEqual(mock_engine.fold_complex.call_args.kwargs["strand1_na"], NucleicAcidType.RNA)
        self.assertEqual(mock_engine.fold_complex.call_args.kwargs["strand2_na"], NucleicAcidType.DNA)

        # ホモ二量体は seq1 を seq2 へ複製して呼ぶ
        start_homo = api.start_rna_prediction(
            {
                "complex_mode": "homodimer",
                "sequence": "ACGUACGU",
                "nucleic_acid": "rna",
                "temperature_c": 30.0,
            }
        )
        self.assertTrue(start_homo["ok"])
        job_homo = self._wait_job(api, start_homo["job_id"])
        self.assertEqual(job_homo["status"], "done")
        self.assertEqual(mock_engine.fold_complex.call_args.kwargs["seq1"], "ACGUACGU")
        self.assertEqual(mock_engine.fold_complex.call_args.kwargs["seq2"], "ACGUACGU")

    def test_long_sequence_auto_max_distance_mfe_opt_and_cancel_job(self):
        mock_engine = MagicMock(spec=RNAstructureEngine)
        mock_engine.status = RNAstructureStatus(available=True, message="mock")
        mock_engine.is_available.return_value = True

        long_seq = "GGGAUCCC" * 55  # 440 nt
        fold_res = FoldResult(
            sequence=long_seq,
            nucleic_acid=NucleicAcidType.RNA,
            mode=FoldingMode.MFE,
            temperature_c=26.0,
            energy_kcal=-40.0,
            dot_bracket="." * len(long_seq),
            pairs=[],
        )
        mock_engine.fold_single.return_value = fold_res

        api = NucleoStudioApi(config=AppConfig(), rnastructure_engine=mock_engine)
        start = api.start_rna_prediction(
            {
                "complex_mode": "single",
                "sequence": long_seq,
                "nucleic_acid": "rna",
                "mode": "mfe",
                "max_distance_mode": "auto",
            }
        )
        job = self._wait_job(api, start["job_id"])
        self.assertEqual(job["status"], "done")
        kw = mock_engine.fold_single.call_args.kwargs
        self.assertEqual(kw["max_distance"], 300)
        self.assertFalse(kw["compute_probs"])
        self.assertTrue(any("-md 300" in w for w in job["result"]["result"]["warnings"]))
        self.assertIn("engine_info", job["result"])
        self.assertIn("using_configured_dir", job["result"]["engine_info"])

        # キャンセルテスト: cancel_event がセットされたら cancelled ステータスになる
        started = __import__("threading").Event()

        def blocking_fold(**kwargs):
            started.set()
            ce = kwargs["cancel_event"]
            ce.wait(timeout=2.0)
            from core.structure.models import CalculationCancelledError
            raise CalculationCancelledError("cancelled")

        mock_engine.fold_single.side_effect = blocking_fold
        start_c = api.start_rna_prediction(
            {"complex_mode": "single", "sequence": "GGGAAACCC"}
        )
        started.wait(timeout=2.0)
        cancel_res = api.cancel_job(start_c["job_id"])
        self.assertTrue(cancel_res["ok"])
        job_c = self._wait_job(api, start_c["job_id"])
        self.assertEqual(job_c["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
