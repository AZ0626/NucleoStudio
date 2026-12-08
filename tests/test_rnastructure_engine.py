import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core.config import RNAstructureStatus, _parse_version_output, detect_rnastructure
from core.structure.models import (
    CalculationCancelledError,
    FoldingConstraint,
    FoldingMode,
    NucleicAcidType,
    RegionOfInterest,
)
from core.structure.rnastructure_engine import RNAstructureEngine


def _make_popen_side_effect(fake_run):
    """既存の fake_run(cmd, cwd=..., env=...) を Popen モックへ適合させるヘルパ"""

    def _popen(cmd, cwd=None, env=None, **_kwargs):
        class _FakePopen:
            def __init__(self):
                self._res = fake_run(cmd, cwd=cwd, env=env)
                self.returncode = getattr(self._res, "returncode", 0)

            def communicate(self, timeout=None):
                return getattr(self._res, "stdout", ""), getattr(self._res, "stderr", "")

            def poll(self):
                return self.returncode

            def terminate(self):
                pass

            def kill(self):
                pass

            def wait(self, timeout=None):
                return self.returncode

        return _FakePopen()

    return _popen


def _make_fake_status(
    tmp_dir: Path,
    include_dna_dh: bool = True,
    include_dmem: bool = False,
    legacy_miscloop: bool = False,
) -> RNAstructureStatus:
    exe_dir = tmp_dir / "exe"
    dt_dir = tmp_dir / "data_tables"
    exe_dir.mkdir(parents=True, exist_ok=True)
    dt_dir.mkdir(parents=True, exist_ok=True)
    (dt_dir / "dna.helix_ends.dg").write_text(
        "# mock dg\n\t\t   AX\n\t\t   TY\n\tA\tC\tG\tT\nA\t0.0\t0.0\t0.0\t0.0\n",
        encoding="utf-8",
    )
    if include_dna_dh:
        (dt_dir / "dna.helix_ends.dh").write_text("# mock dh\n", encoding="utf-8")
    if legacy_miscloop:
        (dt_dir / "dna.miscloop.dh").write_text(
            "# multiloop strain\n# -->\n0.0\n\n"
            "# terminal AU penalty\n# -->\n 3.2\n \n"
            "# terminal AU penalty applies to GU pairs (true=yes/false=no)\n# -->\nfalse\n\n"
            "# bonus for GGG hairpin\n# -->\n0.0\n",
            encoding="utf-8",
        )
    if include_dmem:
        (dt_dir / "dmem.specification.dat").write_text("# mock dmem\n", encoding="utf-8")

    tools = {}
    for name in ("Fold", "bifold", "bipartition", "partition", "ProbKnot", "ProbabilityPlot", "draw", "ShapeKnots", "AllSub", "MaxExpect"):
        p = exe_dir / f"{name}.exe"
        p.write_text("", encoding="utf-8")
        tools[name] = p
    return RNAstructureStatus(
        available=True,
        exe_dir=exe_dir,
        data_tables_dir=dt_dir,
        found_tools=tools,
        missing_tools=[],
        message="mock",
    )


class TestRNAstructureEngine(unittest.TestCase):
    def test_fold_single_probknot_mock(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td))
            engine = RNAstructureEngine(status=status)
            seq = "GGAACC"
            invoked_cmds = []

            def fake_run(cmd, cwd=None, env=None, **_kwargs):
                invoked_cmds.append((Path(cmd[0]).stem, list(cmd[1:]), env.get("DATAPATH")))
                tool = Path(cmd[0]).stem
                if tool == "ProbabilityPlot":
                    Path(cmd[2]).write_text("6\ni\tj\t-log10(Probability)\n1\t6\t0.0\n", encoding="utf-8")
                elif tool == "ProbKnot":
                    Path(cmd[2]).write_text(
                        "6\tpk\n"
                        "1 G 0 2 4 1\n"
                        "2 G 1 3 5 2\n"
                        "3 A 2 4 0 3\n"
                        "4 A 3 5 1 4\n"
                        "5 C 4 6 2 5\n"
                        "6 C 5 0 0 6\n",
                        encoding="utf-8",
                    )
                elif tool == "draw":
                    Path(cmd[2]).write_text(
                        '<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200">'
                        + "".join(f'<text x="{10+i*20}" y="50">{b}</text>' for i, b in enumerate(seq))
                        + "</svg>",
                        encoding="utf-8",
                    )

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Res()

            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                res = engine.fold_single(
                    sequence="GGAACC",
                    nucleic_acid=NucleicAcidType.RNA,
                    mode=FoldingMode.PROBKNOT,
                    temperature_c=25.0,
                )

            self.assertEqual(res.sequence, "GGAACC")
            self.assertIn("[", res.dot_bracket)
            self.assertAlmostEqual(res.unpaired_probs[0], 0.0, places=5)
            self.assertIsNotNone(res.svg_layout)
            self.assertFalse(res.svg_layout.is_fallback)
            tool_names = [c[0] for c in invoked_cmds]
            self.assertEqual(tool_names, ["partition", "ProbabilityPlot", "ProbKnot", "draw"])
            self.assertIn("298.15", invoked_cmds[0][1])
            self.assertEqual(invoked_cmds[0][2], str(status.data_tables_dir))

    def test_dna_missing_helix_ends_dh_auto_patched_in_temp_datapath(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td), include_dna_dh=False, legacy_miscloop=True)
            engine = RNAstructureEngine(status=status)
            observed_datapaths = []

            def fake_run(cmd, cwd=None, env=None, **_kwargs):
                dp = Path(env["DATAPATH"])
                dh_text = (dp / "dna.helix_ends.dh").read_text(encoding="utf-8") if (dp / "dna.helix_ends.dh").is_file() else ""
                misc_text = (dp / "dna.miscloop.dh").read_text(encoding="utf-8") if (dp / "dna.miscloop.dh").is_file() else ""
                observed_datapaths.append((Path(cmd[0]).stem, dp, dh_text, misc_text))
                tool = Path(cmd[0]).stem
                if tool == "Fold":
                    Path(cmd[2]).write_text(
                        "6  ENERGY = -4.0  dna\n"
                        "1 G 0 2 6 1\n"
                        "2 G 1 3 5 2\n"
                        "3 A 2 4 0 3\n"
                        "4 A 3 5 0 4\n"
                        "5 C 4 6 2 5\n"
                        "6 C 5 0 1 6\n",
                        encoding="utf-8",
                    )
                elif tool == "bifold":
                    Path(cmd[3]).write_text(
                        "7  ENERGY = -6.0  dimer\n"
                        "1 A 0 2 7 1\n"
                        "2 C 1 3 6 2\n"
                        "3 G 2 4 0 3\n"
                        "4 III 3 5 0 4\n"
                        "5 C 4 6 0 5\n"
                        "6 G 5 7 2 6\n"
                        "7 T 6 0 1 7\n",
                        encoding="utf-8",
                    )

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Res()

            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                fold_res = engine.fold_single(
                    sequence="GGAACC",
                    nucleic_acid=NucleicAcidType.DNA,
                    mode=FoldingMode.MFE,
                    temperature_c=55.0,
                    compute_probs=False,
                    render_svg=False,
                )
                dimer_res = engine.fold_dimer(
                    seq1="ACG",
                    seq2="CGT",
                    nucleic_acid=NucleicAcidType.DNA,
                    temperature_c=55.0,
                    render_svg=False,
                )

            self.assertAlmostEqual(fold_res.energy_kcal, -4.0)
            self.assertAlmostEqual(dimer_res.energy_kcal, -6.0)
            self.assertEqual(len(observed_datapaths), 2)
            for _tool, dp, dh_text, misc_text in observed_datapaths:
                self.assertNotEqual(dp, status.data_tables_dir)
                self.assertIn("3.2", dh_text)
                self.assertNotIn("false", misc_text)
                self.assertNotIn("terminal AU penalty", misc_text)

    def test_fold_dimer_dna_mock(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td))
            engine = RNAstructureEngine(status=status)

            def fake_run(cmd, **_kwargs):
                tool = Path(cmd[0]).stem
                if tool == "bifold":
                    self.assertIn("--DNA", cmd)
                    self.assertIn("328.15", cmd)
                    Path(cmd[3]).write_text(
                        "7  ENERGY = -7.5  dimer\n"
                        "1 A 0 2 7 1\n"
                        "2 C 1 3 6 2\n"
                        "3 G 2 4 0 3\n"
                        "4 III 3 5 0 4\n"
                        "5 C 4 6 0 5\n"
                        "6 G 5 7 2 6\n"
                        "7 T 6 0 1 7\n",
                        encoding="utf-8",
                    )

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Res()

            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                dimer = engine.fold_dimer(
                    seq1="ACG",
                    seq2="CGT",
                    nucleic_acid=NucleicAcidType.DNA,
                    temperature_c=55.0,
                    render_svg=True,
                )

            self.assertAlmostEqual(dimer.energy_kcal, -7.5)
            self.assertEqual(dimer.strand_break, 3)
            self.assertEqual(len(dimer.intermolecular_pairs), 2)
            self.assertEqual(dimer.dot_bracket, "((.&.))")
            self.assertIn("5' ACG 3'", dimer.ascii_structure)

    def test_analyze_riboswitch_dmem_and_invivo_fallback_mock(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td), include_dmem=True)
            engine = RNAstructureEngine(status=status)
            recorded = []

            def fake_run(cmd, **_kwargs):
                recorded.append(list(cmd))
                tool = Path(cmd[0]).stem

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                if tool == "ProbabilityPlot":
                    Path(cmd[2]).write_text("6\ni\tj\t-log10(Probability)\n1\t6\t0.0\n", encoding="utf-8")
                elif tool == "Fold":
                    Path(cmd[2]).write_text(
                        "6  ENERGY = -3.1  fold\n"
                        "1 G 0 2 6 1\n"
                        "2 A 1 3 0 2\n"
                        "3 A 2 4 0 3\n"
                        "4 U 3 5 0 4\n"
                        "5 U 4 6 0 5\n"
                        "6 C 5 0 1 6\n",
                        encoding="utf-8",
                    )
                return Res()

            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                res = engine.analyze_riboswitch(
                    sequence="GAAUUC",
                    rois=[RegionOfInterest("5' GAA", 1, 3)],
                    nucleic_acid=NucleicAcidType.RNA_INVIVO,
                    mode=FoldingMode.MFE,
                    temperature_c=25.0,
                )

            self.assertIn("dmem", recorded[0])
            self.assertNotIn("-T", recorded[0])
            self.assertEqual(res.unconstrained.temperature_c, 37.0)
            self.assertTrue(any("37.0°C 固定" in w for w in res.unconstrained.warnings))

    def test_fold_complex_with_constraints_shifts_linker_mock(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td))
            engine = RNAstructureEngine(status=status)
            con_contents = []
            fa_contents = []

            def fake_run(cmd, **_kwargs):
                tool = Path(cmd[0]).stem
                for idx, arg in enumerate(cmd):
                    if arg == "-c" and idx + 1 < len(cmd):
                        con_contents.append(Path(cmd[idx + 1]).read_text(encoding="utf-8"))
                if tool == "partition":
                    fa_contents.append(Path(cmd[1]).read_text(encoding="utf-8"))
                elif tool == "ProbabilityPlot":
                    Path(cmd[2]).write_text(
                        "9\ni\tj\t-log10(Probability)\n1\t9\t0.0\n2\t8\t0.0\n",
                        encoding="utf-8",
                    )
                elif tool == "ProbKnot":
                    Path(cmd[2]).write_text(
                        "9  complex\n"
                        "1 A 0 2 9 1\n"
                        "2 C 1 3 8 2\n"
                        "3 G 2 4 0 3\n"
                        "4 I 3 5 0 4\n"
                        "5 I 4 6 0 5\n"
                        "6 I 5 7 0 6\n"
                        "7 C 6 8 0 7\n"
                        "8 G 7 9 2 8\n"
                        "9 U 8 0 1 9\n",
                        encoding="utf-8",
                    )

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Res()

            con = FoldingConstraint(single_stranded=[3, 4], forced_pairs=[(1, 6)])
            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                res = engine.fold_complex(
                    seq1="ACG",
                    seq2="CGU",
                    strand1_na=NucleicAcidType.RNA,
                    strand2_na=NucleicAcidType.RNA,
                    mode=FoldingMode.PROBKNOT,
                    temperature_c=26.0,
                    constraint=con,
                    render_svg=False,
                )

            self.assertEqual(len(fa_contents), 1)
            self.assertIn("ACGIIICGU", fa_contents[0])
            self.assertGreaterEqual(len(con_contents), 1)
            # pos 4 (鎖2先頭) は +3 シフトされて 7、ペア (1,6) -> (1,9)
            self.assertIn("3\n7\n", con_contents[0])
            self.assertIn("1 9\n", con_contents[0])
            self.assertEqual(res.dot_bracket, "((.&.))")
            self.assertEqual(len(res.intermolecular_pairs), 2)
            self.assertEqual(len(res.unpaired_probs), 6)

    def test_smp_tool_preferred_over_single_thread(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            exe_dir = root / "exe"
            dt_dir = root / "data_tables"
            exe_dir.mkdir()
            dt_dir.mkdir()
            for name in ("Fold", "bifold", "partition", "ProbKnot", "ProbabilityPlot"):
                (exe_dir / f"{name}.exe").write_text("", encoding="utf-8")
            (exe_dir / "partition-smp.exe").write_text("", encoding="utf-8")
            (exe_dir / "Fold-smp.exe").write_text("", encoding="utf-8")

            st = detect_rnastructure(str(exe_dir))
            self.assertTrue(st.available)
            self.assertEqual(st.found_tools["partition"].name, "partition-smp.exe")
            self.assertEqual(st.found_tools["Fold"].name, "Fold-smp.exe")
            self.assertEqual(st.found_tools["ProbabilityPlot"].name, "ProbabilityPlot.exe")

    def test_run_cli_cancellation_terminates_process(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td))
            engine = RNAstructureEngine(status=status)
            cancel_event = threading.Event()
            terminated = {"flag": False}

            class _SlowPopen:
                returncode = None

                def communicate(self, timeout=None):
                    if terminated["flag"]:
                        return "", ""
                    cancel_event.set()
                    raise subprocess.TimeoutExpired(cmd="partition", timeout=timeout)

                def poll(self):
                    return 0 if terminated["flag"] else None

                def terminate(self):
                    terminated["flag"] = True

                def kill(self):
                    terminated["flag"] = True

                def wait(self, timeout=None):
                    return 0

            with patch("core.structure.rnastructure_engine.subprocess.Popen", return_value=_SlowPopen()):
                with self.assertRaises(CalculationCancelledError):
                    engine._run_cli("partition", ["a", "b"], cwd=Path(td), cancel_event=cancel_event)

            self.assertTrue(terminated["flag"])

    def test_max_distance_passed_to_partition_and_fold(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td))
            engine = RNAstructureEngine(status=status)
            recorded = []

            def fake_run(cmd, **_kwargs):
                recorded.append(list(cmd))
                tool = Path(cmd[0]).stem
                if tool == "Fold":
                    Path(cmd[2]).write_text(
                        "4  ENERGY = -2.0  s\n"
                        "1 G 0 2 4 1\n"
                        "2 G 1 3 0 2\n"
                        "3 C 2 4 0 3\n"
                        "4 C 3 0 1 4\n",
                        encoding="utf-8",
                    )

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Res()

            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                engine.fold_single(
                    sequence="GGCC",
                    nucleic_acid=NucleicAcidType.RNA,
                    mode=FoldingMode.MFE,
                    compute_probs=False,
                    render_svg=False,
                    max_distance=300,
                )

            self.assertIn("-md", recorded[0])
            md_idx = recorded[0].index("-md")
            self.assertEqual(recorded[0][md_idx + 1], "300")

    def test_detect_rnastructure_pyinstaller_internal_dir(self):
        with tempfile.TemporaryDirectory() as td:
            dist_dir = Path(td)
            internal_rna = dist_dir / "_internal" / "bin" / "rnastructure"
            exe_dir = internal_rna / "exe"
            dt_dir = internal_rna / "data_tables"
            exe_dir.mkdir(parents=True)
            dt_dir.mkdir(parents=True)
            for name in ("Fold", "bifold", "partition", "ProbKnot", "ProbabilityPlot"):
                (exe_dir / f"{name}.exe").write_text("", encoding="utf-8")

            with patch("core.config.app_base_dir", return_value=dist_dir), patch.dict(
                "os.environ", {"RNASTRUCTURE_PATH": "", "DATAPATH": ""}, clear=False
            ):
                st = detect_rnastructure("")

            self.assertTrue(st.available)
            self.assertEqual(st.exe_dir, exe_dir)
            self.assertEqual(st.data_tables_dir, dt_dir)

    def test_shapeknots_omits_temperature_and_alphabet_flags_mock(self):
        with tempfile.TemporaryDirectory() as td:
            status = _make_fake_status(Path(td), include_dmem=True)
            engine = RNAstructureEngine(status=status)
            recorded = []

            def fake_run(cmd, **_kwargs):
                recorded.append((Path(cmd[0]).stem, list(cmd[1:])))
                tool = Path(cmd[0]).stem
                if tool == "ShapeKnots":
                    Path(cmd[2]).write_text(
                        "6  ENERGY = -3.4  sk\n"
                        "1 G 0 2 6 1\n"
                        "2 G 1 3 5 2\n"
                        "3 A 2 4 0 3\n"
                        "4 A 3 5 0 4\n"
                        "5 C 4 6 2 5\n"
                        "6 C 5 0 1 6\n",
                        encoding="utf-8",
                    )

                class Res:
                    returncode = 0
                    stdout = ""
                    stderr = ""

                return Res()

            with patch("core.structure.rnastructure_engine.subprocess.Popen", side_effect=_make_popen_side_effect(fake_run)):
                res = engine.fold_single(
                    sequence="GGAACC",
                    nucleic_acid=NucleicAcidType.RNA_INVIVO,
                    mode=FoldingMode.SHAPEKNOTS,
                    temperature_c=26.0,
                    compute_probs=False,
                    render_svg=False,
                )

            self.assertEqual(len(recorded), 1)
            tool_name, args = recorded[0]
            self.assertEqual(tool_name, "ShapeKnots")
            self.assertNotIn("-T", args)
            self.assertNotIn("--alphabet", args)
            self.assertEqual(res.temperature_c, 37.0)
            self.assertEqual(res.nucleic_acid, NucleicAcidType.RNA)
            self.assertAlmostEqual(res.energy_kcal, -3.4)

    @unittest.skipUnless(
        detect_rnastructure().available,
        "実環境の RNAstructure が未導入のため結合テストをスキップします",
    )
    def test_parse_version_output_and_configured_dir_detection(self):
        self.assertEqual(
            _parse_version_output("Fold: Version 6.6 (April 2, 2026).\nCopyright Mathews Lab\n"),
            "6.6",
        )
        self.assertEqual(_parse_version_output("no version here"), "")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1階層深い展開フォルダ構成 (custom_root/RNAstructure6.6/exe) と自動検出用 base/bin/rnastructure
            custom_root = root / "custom"
            _make_fake_status(custom_root / "RNAstructure6.6")
            fallback_root = root / "app_base"
            _make_fake_status(fallback_root / "bin" / "rnastructure")

            with patch("core.config.app_base_dir", return_value=fallback_root):
                st_ok = detect_rnastructure(str(custom_root))
                self.assertTrue(st_ok.available)
                self.assertTrue(st_ok.using_configured_dir)
                self.assertEqual(st_ok.fallback_warning, "")
                self.assertEqual(st_ok.configured_dir, str(custom_root))
                self.assertEqual(st_ok.exe_dir, custom_root / "RNAstructure6.6" / "exe")

                missing_dir = root / "does_not_exist"
                st_fb = detect_rnastructure(str(missing_dir))
                self.assertTrue(st_fb.available)
                self.assertFalse(st_fb.using_configured_dir)
                self.assertEqual(st_fb.configured_dir, str(missing_dir))
                self.assertIn("指定フォルダが存在しません", st_fb.fallback_warning)
                self.assertEqual(st_fb.exe_dir, fallback_root / "bin" / "rnastructure" / "exe")

    def test_live_rnastructure_smoke(self):
        engine = RNAstructureEngine()
        try:
            res_rna = engine.fold_single(
                "GGGCUUCGGUCCC",
                nucleic_acid=NucleicAcidType.RNA,
                mode=FoldingMode.PROBKNOT,
                temperature_c=25.0,
            )
            self.assertEqual(len(res_rna.dot_bracket), len("GGGCUUCGGUCCC"))
            self.assertIsNotNone(res_rna.svg_layout)
            self.assertFalse(res_rna.svg_layout.is_fallback)

            res_dna = engine.fold_single(
                "GGGGAAAAACCCC" * 6,
                nucleic_acid=NucleicAcidType.DNA,
                mode=FoldingMode.MFE,
                temperature_c=55.0,
            )
            self.assertEqual(len(res_dna.dot_bracket), 78)
            self.assertIsNotNone(res_dna.energy_kcal)
            self.assertLess(res_dna.energy_kcal, 0.0)

            res_dimer = engine.fold_dimer(
                seq1="GGGGAAAAACCCC" * 6,
                seq2="CCCCAAAAAGGGG" * 6,
                nucleic_acid=NucleicAcidType.DNA,
                temperature_c=55.0,
            )
            self.assertIsNotNone(res_dimer.energy_kcal)
            self.assertLess(res_dimer.energy_kcal, 0.0)
            self.assertEqual(res_dimer.strand_break, 78)

            # fold_complex: DNA-RNA ハイブリッドおよび ProbKnot ホモ二量体
            res_rna_complex = engine.fold_complex(
                seq1="GGGAAACCCAAA",
                seq2="UUUGGGUUUCCC",
                strand1_na=NucleicAcidType.RNA,
                strand2_na=NucleicAcidType.RNA,
                mode=FoldingMode.PROBKNOT,
                temperature_c=26.0,
            )
            self.assertEqual(res_rna_complex.strand_break, 12)
            self.assertIn("&", res_rna_complex.dot_bracket)

            res_hybrid = engine.fold_complex(
                seq1="GGGAAACCCAAA",
                seq2="TTTGGGTTTCCC",
                strand1_na=NucleicAcidType.RNA,
                strand2_na=NucleicAcidType.DNA,
                mode=FoldingMode.MFE,
                temperature_c=37.0,
            )
            self.assertEqual(res_hybrid.strand1_type, "rna")
            self.assertEqual(res_hybrid.strand2_type, "dna")
            self.assertLess(res_hybrid.energy_kcal, 0.0)
            self.assertGreater(len(res_hybrid.intermolecular_pairs), 0)

            res_sk = engine.fold_single(
                "GGGCUUCGGUCCC",
                nucleic_acid=NucleicAcidType.RNA,
                mode=FoldingMode.SHAPEKNOTS,
                temperature_c=26.0,
                compute_probs=False,
            )
            self.assertEqual(res_sk.mode, FoldingMode.SHAPEKNOTS)
            self.assertEqual(res_sk.temperature_c, 37.0)
            self.assertIsNotNone(res_sk.energy_kcal)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 623:
                self.skipTest(f"サンドボックス環境制約 (WinError 623) のためスキップ: {exc}")
            raise


if __name__ == "__main__":
    unittest.main()
