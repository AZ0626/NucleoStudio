# ==============================================================================
# NucleoStudio - core/structure/rnastructure_engine.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from core.config import RNAstructureStatus, detect_rnastructure
from core.structure.ct_parser import (
    compute_roi_accessibility,
    format_constraint_file,
    format_dimer_ascii,
    generate_circular_layout,
    parse_ct,
    parse_draw_svg,
    parse_probability_plot_text,
    parse_probability_plot_text_with_linker,
)
from core.structure.hybrid_folder import fold_dna_rna_hybrid
from core.structure.models import (
    BasePair,
    CalculationCancelledError,
    CtStructure,
    DimerResult,
    FoldingConstraint,
    FoldingMode,
    FoldResult,
    NucleicAcidType,
    RegionOfInterest,
    RiboswitchComparisonResult,
    SvgLayoutData,
)


class RNAstructureEngine:
    """RNAstructure CLI バイナリを subprocess 経由で呼び出す構造予測エンジン"""

    name = "RNAstructure"

    def __init__(
        self,
        status: Optional[RNAstructureStatus] = None,
        configured_dir: str = "",
        timeout_sec: int = 600,
    ):
        self.configured_dir = configured_dir
        self.timeout_sec = timeout_sec
        self.status = status if status is not None else detect_rnastructure(configured_dir)

    def reload(self, configured_dir: str = "") -> RNAstructureStatus:
        """パス設定を更新して RNAstructure の検出状態を更新する"""
        self.configured_dir = configured_dir
        self.status = detect_rnastructure(configured_dir)
        return self.status

    def is_available(self) -> bool:
        return bool(self.status.available and self.status.exe_dir and self.status.data_tables_dir)

    def has_tool(self, tool_name: str) -> bool:
        return tool_name in self.status.found_tools

    @staticmethod
    def _normalize_sequence(seq: str, nucleic_acid: NucleicAcidType) -> str:
        cleaned = "".join(seq.split()).upper()
        if nucleic_acid == NucleicAcidType.DNA:
            return cleaned.replace("U", "T")
        return cleaned.replace("T", "U")

    def _alphabet_args(self, nucleic_acid: NucleicAcidType) -> List[str]:
        if nucleic_acid == NucleicAcidType.DNA:
            return ["--DNA"]
        if nucleic_acid == NucleicAcidType.RNA_INVIVO:
            dt = self.status.data_tables_dir
            if dt is not None and (dt / "dmem.specification.dat").is_file():
                return ["--alphabet", "dmem"]
            return ["--alphabet", "invivo"]
        return []

    def _uses_dmem(self, nucleic_acid: NucleicAcidType) -> bool:
        if nucleic_acid != NucleicAcidType.RNA_INVIVO:
            return False
        dt = self.status.data_tables_dir
        return dt is not None and (dt / "dmem.specification.dat").is_file()

    def _resolve_temp_args(
        self,
        nucleic_acid: NucleicAcidType,
        temperature_c: float,
        warnings: Optional[List[str]] = None,
    ) -> Tuple[List[str], float]:
        """
        温度引数を構築する。DMEM パラメータは .dh ファイルを持たないため 37.0°C 固定として扱う。
        """
        if self._uses_dmem(nucleic_acid):
            dt = self.status.data_tables_dir
            has_dmem_dh = dt is not None and (dt / "dmem.stack.dh").is_file()
            if not has_dmem_dh:
                if abs(temperature_c - 37.0) > 1e-3 and warnings is not None:
                    warnings.append(
                        "DMEM (生理条件) パラメータは 37.0°C 固定のため 37.0°C で計算しました。"
                    )
                return [], 37.0
        kelvin = max(0.1, temperature_c + 273.15)
        return ["-T", f"{kelvin:.2f}"], temperature_c

    _LEGACY_TERM_AU_RE = re.compile(
        r"# terminal AU penalty\s*\r?\n# -->\s*\r?\n\s*([-+]?\d+(?:\.\d+)?)\s*\r?\n"
        r"\s*# terminal AU penalty applies to GU pairs[^\r\n]*\r?\n# -->\s*\r?\n[^\r\n]*\r?\n\s*",
        re.IGNORECASE,
    )

    @classmethod
    def _patch_dna_helix_ends_dh(cls, dg_text: str, au_dh_val: str) -> str:
        """dna.helix_ends.dg をベースに AT/TA 終端ブロックへ au_dh_val を反映した .dh を生成する"""
        lines = dg_text.replace("\r\n", "\n").splitlines()
        out_lines: List[str] = []
        in_at_block = False
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped in ("AX", "TX") and i + 1 < len(lines) and lines[i + 1].strip() in ("TY", "AY"):
                in_at_block = True
            elif stripped in ("CX", "GX") or (stripped == "TX" and i + 1 < len(lines) and lines[i + 1].strip() == "GY"):
                in_at_block = False
            elif in_at_block and stripped and stripped[0] in ("A", "C", "G", "T") and "\t0.0" in line:
                line = line.replace("0.0", au_dh_val)
            out_lines.append(line)
        return "\n".join(out_lines) + "\n"

    def _resolve_effective_datapath(
        self,
        work_dir: Path,
        nucleic_acid: NucleicAcidType,
        temperature_c: float,
    ) -> Tuple[Optional[Path], bool]:
        """
        RNAstructure 6.5 公式配布の data_tables に存在する DNA .dh 不整合
        (dna.helix_ends.dh 欠落、および dna.miscloop.dh 内の旧 terminal AU penalty 残存)
        を検出し、必要時に一時ディレクトリへ自動パッチ済み DATAPATH を構築する。
        """
        dt = self.status.data_tables_dir
        if dt is None:
            return None, False

        if nucleic_acid == NucleicAcidType.DNA and abs(temperature_c - 37.0) > 1e-3:
            dh_file = dt / "dna.helix_ends.dh"
            dg_file = dt / "dna.helix_ends.dg"
            misc_dh_file = dt / "dna.miscloop.dh"

            missing_dh = not dh_file.is_file() and dg_file.is_file()
            misc_text = (
                misc_dh_file.read_text(encoding="utf-8", errors="replace")
                if misc_dh_file.is_file()
                else ""
            )
            has_legacy_misc = bool(self._LEGACY_TERM_AU_RE.search(misc_text))

            if missing_dh or has_legacy_misc:
                patched_dir = work_dir / "patched_data_tables"
                patched_dir.mkdir(parents=True, exist_ok=True)
                for item in dt.iterdir():
                    if item.is_file():
                        dest = patched_dir / item.name
                        if not dest.exists():
                            shutil.copy2(item, dest)

                au_dh_val = "3.2"
                if has_legacy_misc:
                    m = self._LEGACY_TERM_AU_RE.search(misc_text)
                    if m:
                        au_dh_val = m.group(1)
                    patched_misc = self._LEGACY_TERM_AU_RE.sub("", misc_text).replace("\r\n", "\n")
                    (patched_dir / "dna.miscloop.dh").write_bytes(patched_misc.encode("utf-8"))

                if missing_dh:
                    dg_text = dg_file.read_text(encoding="utf-8", errors="replace")
                    dh_text = self._patch_dna_helix_ends_dh(dg_text, au_dh_val)
                    (patched_dir / "dna.helix_ends.dh").write_bytes(dh_text.encode("utf-8"))

                return patched_dir, True

        return dt, False

    @staticmethod
    def _write_fasta(path: Path, header: str, seq: str) -> None:
        path.write_text(f">{header}\n{seq}\n", encoding="utf-8")

    @staticmethod
    def _terminate_process(proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
            proc.communicate()
        except Exception:
            pass

    def _run_cli(
        self,
        tool_name: str,
        args: List[str],
        cwd: Path,
        datapath_override: Optional[Path] = None,
        cancel_event: Optional[threading.Event] = None,
        timeout_sec: Optional[int] = None,
    ) -> subprocess.CompletedProcess:
        if not self.is_available():
            raise RuntimeError(self.status.message or "RNAstructure が利用できません。")

        if cancel_event is not None and cancel_event.is_set():
            raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")

        tool_path = self.status.found_tools.get(tool_name)
        if tool_path is None:
            raise RuntimeError(f"RNAstructure のツール '{tool_name}' が見つかりません。")

        env = os.environ.copy()
        effective_dt = datapath_override if datapath_override is not None else self.status.data_tables_dir
        if effective_dt is not None:
            env["DATAPATH"] = str(effective_dt)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        cmd = [str(tool_path), *args]
        eff_timeout = timeout_sec if timeout_sec is not None else self.timeout_sec

        proc = subprocess.Popen(
            cmd,
            cwd=str(cwd),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            creationflags=creationflags,
        )
        deadline = time.monotonic() + max(1, eff_timeout)
        stdout_text = ""
        stderr_text = ""

        while True:
            if cancel_event is not None and cancel_event.is_set():
                self._terminate_process(proc)
                raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")
            try:
                stdout_text, stderr_text = proc.communicate(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() >= deadline:
                    self._terminate_process(proc)
                    raise RuntimeError(
                        f"{tool_name} の計算が {eff_timeout} 秒でタイムアウトしました。"
                        "配列が長い場合は「最大対合距離」を 150〜300 nt に制限するか、MFE (Fold) モードをお試しください。"
                    )

        if cancel_event is not None and cancel_event.is_set():
            raise CalculationCancelledError("ユーザーにより処理がキャンセルされました。")

        if proc.returncode != 0:
            detail = (stderr_text or stdout_text or "").strip()
            raise RuntimeError(f"{tool_name} の実行に失敗しました (code={proc.returncode}): {detail}")

        return subprocess.CompletedProcess(cmd, proc.returncode, stdout_text, stderr_text)

    def _render_svg_internal(
        self,
        work_dir: Path,
        ct_path: Path,
        sequence: str,
        pairs: List[BasePair],
        pfs_path: Optional[Path] = None,
        unpaired_probs: Optional[List[float]] = None,
        strand_break: Optional[int] = None,
        structure_index: int = 1,
        warnings: Optional[List[str]] = None,
        datapath_override: Optional[Path] = None,
    ) -> SvgLayoutData:
        if self.has_tool("draw"):
            svg_path = work_dir / f"struct_{structure_index}.svg"
            draw_args = [str(ct_path), str(svg_path), "--svg", "-n", str(structure_index)]
            if pfs_path is not None and pfs_path.is_file():
                draw_args.extend(["-p", str(pfs_path)])
            try:
                self._run_cli("draw", draw_args, cwd=work_dir, datapath_override=datapath_override)
                if svg_path.is_file():
                    svg_text = svg_path.read_text(encoding="utf-8", errors="replace")
                    return parse_draw_svg(
                        svg_text,
                        sequence=sequence,
                        pairs=pairs,
                        unpaired_probs=unpaired_probs,
                        strand_break=strand_break,
                    )
            except CalculationCancelledError:
                raise
            except Exception as exc:
                if warnings is not None:
                    warnings.append(f"draw による SVG 生成をスキップしました: {exc}")

        return generate_circular_layout(
            sequence=sequence,
            pairs=pairs,
            unpaired_probs=unpaired_probs,
            strand_break=strand_break,
        )

    def render_ct_svg(
        self,
        ct_content: str,
        sequence: str,
        pairs: List[BasePair],
        unpaired_probs: Optional[List[float]] = None,
        strand_break: Optional[int] = None,
        structure_index: int = 1,
    ) -> SvgLayoutData:
        """既存の CT 文字列から指定インデックスの 2D レイアウト SVG を生成する"""
        if not self.is_available() or not self.has_tool("draw") or not ct_content.strip():
            return generate_circular_layout(
                sequence=sequence,
                pairs=pairs,
                unpaired_probs=unpaired_probs,
                strand_break=strand_break,
            )

        with tempfile.TemporaryDirectory(prefix="ns_draw_") as tmp:
            work_dir = Path(tmp)
            ct_path = work_dir / "input.ct"
            ct_path.write_text(ct_content, encoding="utf-8")
            return self._render_svg_internal(
                work_dir=work_dir,
                ct_path=ct_path,
                sequence=sequence,
                pairs=pairs,
                unpaired_probs=unpaired_probs,
                strand_break=strand_break,
                structure_index=structure_index,
            )

    def fold_single(
        self,
        sequence: str,
        nucleic_acid: NucleicAcidType = NucleicAcidType.RNA,
        mode: FoldingMode = FoldingMode.PROBKNOT,
        temperature_c: float = 25.0,
        constraint: Optional[FoldingConstraint] = None,
        compute_probs: bool = True,
        render_svg: bool = True,
        max_distance: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> FoldResult:
        """単鎖の二次構造を予測する（RNA / RNA DMEM / DNA、シュードノット対応）"""
        if not self.is_available():
            raise RuntimeError(self.status.message or "RNAstructure が利用できません。")

        norm_seq = self._normalize_sequence(sequence, nucleic_acid)
        if not norm_seq:
            raise ValueError("空の配列は予測できません。")

        warnings: List[str] = []
        active_na = nucleic_acid
        effective_mode = mode

        # モードごとのツール存在・DNA 制約フォールバック
        if effective_mode == FoldingMode.SHAPEKNOTS:
            if active_na == NucleicAcidType.DNA or not self.has_tool("ShapeKnots"):
                reason = "DNA 配列" if active_na == NucleicAcidType.DNA else "ShapeKnots 未検出"
                warnings.append(f"{reason}のため ProbKnot にフォールバックしました。")
                effective_mode = FoldingMode.PROBKNOT
            else:
                if active_na == NucleicAcidType.RNA_INVIVO:
                    active_na = NucleicAcidType.RNA
                    warnings.append("ShapeKnots は標準 RNA パラメータ専用のため、標準 RNA で計算しました。")
                if abs(temperature_c - 37.0) > 1e-3:
                    warnings.append("ShapeKnots は仕様上 37.0°C 固定のため、37.0°C で計算しました。")
                    temperature_c = 37.0
        elif effective_mode == FoldingMode.MEA and not self.has_tool("MaxExpect"):
            warnings.append("MaxExpect 未検出のため Fold (MFE) にフォールバックしました。")
            effective_mode = FoldingMode.MFE
        elif effective_mode == FoldingMode.ALLSUB and not self.has_tool("AllSub"):
            warnings.append("AllSub 未検出のため Fold (MFE) にフォールバックしました。")
            effective_mode = FoldingMode.MFE

        with tempfile.TemporaryDirectory(prefix="ns_fold_") as tmp:
            work_dir = Path(tmp)
            seq_path = work_dir / "input.fa"
            ct_path = work_dir / "output.ct"
            pfs_path = work_dir / "partition.pfs"
            prob_txt_path = work_dir / "probs.txt"
            con_path: Optional[Path] = None

            self._write_fasta(seq_path, "seq1", norm_seq)
            if constraint is not None and not constraint.is_empty():
                con_path = work_dir / "constraints.con"
                con_path.write_text(format_constraint_file(constraint), encoding="utf-8")

            alpha_args = self._alphabet_args(active_na)
            temp_args, effective_temp_c = self._resolve_temp_args(active_na, temperature_c, warnings)
            effective_dt, _ = self._resolve_effective_datapath(work_dir, active_na, effective_temp_c)

            md_args: List[str] = ["-md", str(int(max_distance))] if max_distance and max_distance > 0 else []

            def run_with_invivo_fallback(tool_name: str, base_args: List[str]) -> None:
                nonlocal active_na, alpha_args, temp_args, effective_temp_c
                try:
                    self._run_cli(
                        tool_name,
                        [*base_args, *temp_args, *alpha_args],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                except CalculationCancelledError:
                    raise
                except RuntimeError:
                    if active_na == NucleicAcidType.RNA_INVIVO:
                        warnings.append(
                            "選択された生理条件パラメータに非対応のバージョンのため、標準 RNA パラメータで再計算しました。"
                        )
                        active_na = NucleicAcidType.RNA
                        alpha_args = []
                        kelvin = max(0.1, temperature_c + 273.15)
                        temp_args = ["-T", f"{kelvin:.2f}"]
                        effective_temp_c = temperature_c
                        self._run_cli(
                            tool_name,
                            [*base_args, *temp_args],
                            cwd=work_dir,
                            datapath_override=effective_dt,
                            cancel_event=cancel_event,
                        )
                    else:
                        raise

            def notify(msg: str) -> None:
                if on_progress is not None:
                    on_progress(msg)

            need_partition = compute_probs or effective_mode in (
                FoldingMode.PROBKNOT,
                FoldingMode.MEA,
            )
            pair_probs: Dict[Tuple[int, int], float] = {}
            unpaired_probs: List[float] = []

            if need_partition:
                notify("分配関数 (partition) を計算中...")
                part_args = [str(seq_path), str(pfs_path), *md_args]
                if con_path is not None:
                    part_args.extend(["-c", str(con_path)])
                run_with_invivo_fallback("partition", part_args)

                notify("塩基対確率 (ProbabilityPlot) を抽出中...")
                self._run_cli(
                    "ProbabilityPlot",
                    [str(pfs_path), str(prob_txt_path), "--text"],
                    cwd=work_dir,
                    datapath_override=effective_dt,
                    cancel_event=cancel_event,
                )
                if prob_txt_path.is_file():
                    pair_probs, unpaired_probs = parse_probability_plot_text(
                        prob_txt_path.read_text(encoding="utf-8", errors="replace"),
                        len(norm_seq),
                    )

            if effective_mode == FoldingMode.PROBKNOT:
                notify("ProbKnot で構造 (シュードノット含む) を抽出中...")
                self._run_cli(
                    "ProbKnot",
                    [str(pfs_path), str(ct_path)],
                    cwd=work_dir,
                    datapath_override=effective_dt,
                    cancel_event=cancel_event,
                )
            elif effective_mode == FoldingMode.SHAPEKNOTS:
                notify("ShapeKnots で構造予測中 (37.0°C・標準 RNA)...")
                sk_args = [str(seq_path), str(ct_path)]
                if con_path is not None:
                    sk_args.extend(["-c", str(con_path)])
                self._run_cli(
                    "ShapeKnots",
                    sk_args,
                    cwd=work_dir,
                    datapath_override=effective_dt,
                    cancel_event=cancel_event,
                )
            elif effective_mode == FoldingMode.MEA:
                notify("MaxExpect (MEA) で構造を抽出中...")
                self._run_cli(
                    "MaxExpect",
                    [str(pfs_path), str(ct_path)],
                    cwd=work_dir,
                    datapath_override=effective_dt,
                    cancel_event=cancel_event,
                )
            elif effective_mode == FoldingMode.ALLSUB:
                notify("AllSub で準最適構造群を計算中...")
                sub_args = [str(seq_path), str(ct_path)]
                if con_path is not None:
                    sub_args.extend(["-c", str(con_path)])
                run_with_invivo_fallback("AllSub", sub_args)
            else:
                notify("Fold (MFE) で最安定構造を計算中...")
                fold_args = [str(seq_path), str(ct_path), *md_args]
                if con_path is not None:
                    fold_args.extend(["-c", str(con_path)])
                run_with_invivo_fallback("Fold", fold_args)

            ct_content = ct_path.read_text(encoding="utf-8", errors="replace") if ct_path.is_file() else ""
            structures: List[CtStructure] = parse_ct(ct_content, pair_probs=pair_probs)
            if not structures:
                raise RuntimeError("RNAstructure の出力 (.ct) から構造をパースできませんでした。")

            primary = structures[0]
            svg_layout: Optional[SvgLayoutData] = None
            if render_svg:
                svg_layout = self._render_svg_internal(
                    work_dir=work_dir,
                    ct_path=ct_path,
                    sequence=norm_seq,
                    pairs=primary.pairs,
                    pfs_path=pfs_path if pfs_path.is_file() else None,
                    unpaired_probs=unpaired_probs,
                    strand_break=primary.strand_break,
                    structure_index=1,
                    warnings=warnings,
                    datapath_override=effective_dt,
                )

            return FoldResult(
                sequence=norm_seq,
                nucleic_acid=active_na,
                mode=effective_mode,
                temperature_c=effective_temp_c,
                energy_kcal=primary.energy_kcal,
                dot_bracket=primary.dot_bracket,
                pairs=primary.pairs,
                unpaired_probs=unpaired_probs,
                pair_probs=pair_probs,
                ct_content=ct_content,
                svg_layout=svg_layout,
                suboptimal_structures=structures,
                engine_name=self.name,
                warnings=warnings,
            )

    def fold_dimer(
        self,
        seq1: str,
        seq2: str,
        nucleic_acid: NucleicAcidType = NucleicAcidType.DNA,
        temperature_c: float = 55.0,
        render_svg: bool = True,
        cancel_event: Optional[threading.Event] = None,
    ) -> DimerResult:
        """2 鎖の複合体（ホモ/ヘテロダイマー）を bifold で予測する"""
        if not self.is_available():
            raise RuntimeError(self.status.message or "RNAstructure が利用できません。")

        s1 = self._normalize_sequence(seq1, nucleic_acid)
        s2 = self._normalize_sequence(seq2, nucleic_acid)
        if not s1 or not s2:
            raise ValueError("2 本の配列が空でない必要があります。")

        warnings: List[str] = []
        active_na = nucleic_acid

        with tempfile.TemporaryDirectory(prefix="ns_dimer_") as tmp:
            work_dir = Path(tmp)
            fa1 = work_dir / "strand1.fa"
            fa2 = work_dir / "strand2.fa"
            ct_path = work_dir / "dimer.ct"

            self._write_fasta(fa1, "strand1", s1)
            self._write_fasta(fa2, "strand2", s2)

            temp_args, effective_temp_c = self._resolve_temp_args(active_na, temperature_c, warnings)
            alpha_args = self._alphabet_args(active_na)
            effective_dt, _ = self._resolve_effective_datapath(work_dir, active_na, effective_temp_c)

            base_args = [str(fa1), str(fa2), str(ct_path)]
            try:
                self._run_cli(
                    "bifold",
                    [*base_args, *temp_args, *alpha_args],
                    cwd=work_dir,
                    datapath_override=effective_dt,
                    cancel_event=cancel_event,
                )
            except CalculationCancelledError:
                raise
            except RuntimeError:
                if active_na == NucleicAcidType.RNA_INVIVO:
                    warnings.append("生理条件パラメータ非対応のため標準 RNA パラメータで計算しました。")
                    active_na = NucleicAcidType.RNA
                    kelvin = max(0.1, temperature_c + 273.15)
                    effective_temp_c = temperature_c
                    self._run_cli(
                        "bifold",
                        [*base_args, "-T", f"{kelvin:.2f}"],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                else:
                    raise

            ct_content = ct_path.read_text(encoding="utf-8", errors="replace") if ct_path.is_file() else ""
            structures = parse_ct(ct_content)
            if not structures:
                raise RuntimeError("bifold の出力 (.ct) から構造をパースできませんでした。")

            primary = structures[0]
            strand_break = primary.strand_break if primary.strand_break is not None else len(s1)

            intermolecular: List[BasePair] = []
            intra1: List[BasePair] = []
            intra2: List[BasePair] = []
            for bp in primary.pairs:
                if bp.i <= strand_break and bp.j > strand_break:
                    intermolecular.append(bp)
                elif bp.j <= strand_break:
                    intra1.append(bp)
                else:
                    intra2.append(bp)

            svg_layout: Optional[SvgLayoutData] = None
            if render_svg:
                svg_layout = self._render_svg_internal(
                    work_dir=work_dir,
                    ct_path=ct_path,
                    sequence=s1 + s2,
                    pairs=primary.pairs,
                    strand_break=strand_break,
                    structure_index=1,
                    warnings=warnings,
                    datapath_override=effective_dt,
                )

            ascii_struct = format_dimer_ascii(
                s1,
                s2,
                intermolecular,
                dot_bracket=primary.dot_bracket,
            )

            return DimerResult(
                seq1=s1,
                seq2=s2,
                nucleic_acid=active_na,
                temperature_c=effective_temp_c,
                energy_kcal=primary.energy_kcal,
                dot_bracket=primary.dot_bracket,
                pairs=primary.pairs,
                intermolecular_pairs=intermolecular,
                intramolecular_pairs_1=intra1,
                intramolecular_pairs_2=intra2,
                strand_break=strand_break,
                ct_content=ct_content,
                svg_layout=svg_layout,
                ascii_structure=ascii_struct,
                engine_name=self.name,
                warnings=warnings,
                mode=FoldingMode.MFE,
                suboptimal_structures=structures,
                strand1_type=active_na.value,
                strand2_type=active_na.value,
            )

    @staticmethod
    def _shift_constraint_for_linker(
        constraint: FoldingConstraint,
        len1: int,
        linker_len: int = 3,
    ) -> FoldingConstraint:
        """2鎖連結 ('III') 向けに鎖2側 (> len1) の塩基番号を +linker_len シフトする"""

        def shift(pos: int) -> int:
            return pos + linker_len if pos > len1 else pos

        return FoldingConstraint(
            single_stranded=[shift(p) for p in constraint.single_stranded],
            double_stranded=[shift(p) for p in constraint.double_stranded],
            forced_pairs=[(shift(a), shift(b)) for a, b in constraint.forced_pairs],
            forbidden_pairs=[(shift(a), shift(b)) for a, b in constraint.forbidden_pairs],
        )

    def fold_complex(
        self,
        seq1: str,
        seq2: str,
        strand1_na: NucleicAcidType = NucleicAcidType.RNA,
        strand2_na: NucleicAcidType = NucleicAcidType.RNA,
        mode: FoldingMode = FoldingMode.PROBKNOT,
        temperature_c: float = 26.0,
        constraint: Optional[FoldingConstraint] = None,
        compute_probs: bool = True,
        render_svg: bool = False,
        max_distance: Optional[int] = None,
        cancel_event: Optional[threading.Event] = None,
        on_progress: Optional[Callable[[str], None]] = None,
    ) -> DimerResult:
        """
        2鎖複合体予測を統合的に実行する:
        - DNA + RNA 混在: Sugimoto (1995) ハイブリッド予測 + 各鎖分子内折畳み
        - RNA-RNA / DNA-DNA (制約なし): bipartition / bifold によるモード別予測
        - RNA-RNA / DNA-DNA (制約あり): 'III' リンカー + '-c constraints.con' による予測
        """
        if not self.is_available():
            raise RuntimeError(self.status.message or "RNAstructure が利用できません。")

        # DNA + RNA ヘテロハイブリッド判定
        if (strand1_na == NucleicAcidType.DNA) != (strand2_na == NucleicAcidType.DNA):
            return fold_dna_rna_hybrid(
                seq1=seq1,
                seq2=seq2,
                strand1_na=strand1_na,
                strand2_na=strand2_na,
                temperature_c=temperature_c,
                constraint=constraint,
                rnastructure_engine=self,
                data_tables_dir=self.status.data_tables_dir,
                mode=mode,
                cancel_event=cancel_event,
                on_progress=on_progress,
            )

        if strand1_na == NucleicAcidType.DNA:
            active_na = NucleicAcidType.DNA
        elif NucleicAcidType.RNA_INVIVO in (strand1_na, strand2_na):
            active_na = NucleicAcidType.RNA_INVIVO
        else:
            active_na = NucleicAcidType.RNA

        s1 = self._normalize_sequence(seq1, active_na)
        s2 = self._normalize_sequence(seq2, active_na)
        if not s1 or not s2:
            raise ValueError("2 本の配列が空でない必要があります。")

        warnings: List[str] = []
        effective_mode = mode
        has_constraint = constraint is not None and not constraint.is_empty()

        if effective_mode == FoldingMode.SHAPEKNOTS:
            warnings.append("ShapeKnots は 2 鎖複合体に非対応のため ProbKnot にフォールバックしました。")
            effective_mode = FoldingMode.PROBKNOT

        if not has_constraint:
            if effective_mode in (FoldingMode.PROBKNOT, FoldingMode.MEA) and not self.has_tool("bipartition"):
                warnings.append("bipartition 未検出のため bifold (MFE) にフォールバックしました。")
                effective_mode = FoldingMode.MFE
            elif effective_mode == FoldingMode.MEA and not self.has_tool("MaxExpect"):
                warnings.append("MaxExpect 未検出のため ProbKnot にフォールバックしました。")
                effective_mode = FoldingMode.PROBKNOT
        else:
            if effective_mode == FoldingMode.MEA and not self.has_tool("MaxExpect"):
                warnings.append("MaxExpect 未検出のため Fold (MFE) にフォールバックしました。")
                effective_mode = FoldingMode.MFE
            elif effective_mode == FoldingMode.ALLSUB and not self.has_tool("AllSub"):
                warnings.append("AllSub 未検出のため Fold (MFE) にフォールバックしました。")
                effective_mode = FoldingMode.MFE

        with tempfile.TemporaryDirectory(prefix="ns_complex_") as tmp:
            work_dir = Path(tmp)
            ct_path = work_dir / "complex.ct"
            pfs_path = work_dir / "complex.pfs"
            prob_txt_path = work_dir / "complex_probs.txt"

            alpha_args = self._alphabet_args(active_na)
            temp_args, effective_temp_c = self._resolve_temp_args(active_na, temperature_c, warnings)
            effective_dt, _ = self._resolve_effective_datapath(work_dir, active_na, effective_temp_c)

            md_args: List[str] = ["-md", str(int(max_distance))] if max_distance and max_distance > 0 else []

            def run_with_invivo_fallback(tool_name: str, base_args: List[str]) -> None:
                nonlocal active_na, alpha_args, temp_args, effective_temp_c
                try:
                    self._run_cli(
                        tool_name,
                        [*base_args, *temp_args, *alpha_args],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                except CalculationCancelledError:
                    raise
                except RuntimeError:
                    if active_na == NucleicAcidType.RNA_INVIVO:
                        warnings.append(
                            "選択された生理条件パラメータに非対応のバージョンのため、標準 RNA パラメータで再計算しました。"
                        )
                        active_na = NucleicAcidType.RNA
                        alpha_args = []
                        kelvin = max(0.1, temperature_c + 273.15)
                        temp_args = ["-T", f"{kelvin:.2f}"]
                        effective_temp_c = temperature_c
                        self._run_cli(
                            tool_name,
                            [*base_args, *temp_args],
                            cwd=work_dir,
                            datapath_override=effective_dt,
                            cancel_event=cancel_event,
                        )
                    else:
                        raise

            def notify(msg: str) -> None:
                if on_progress is not None:
                    on_progress(msg)

            pair_probs: Dict[Tuple[int, int], float] = {}
            unpaired_probs: List[float] = []

            if has_constraint and constraint is not None:
                warnings.append(
                    "2鎖複合体へ構造制約を適用するため、分子間リンカー (III) 結合モードで計算しました。"
                )
                linked_fa = work_dir / "linked.fa"
                con_path = work_dir / "constraints.con"
                self._write_fasta(linked_fa, "complex", f"{s1}III{s2}")
                shifted_con = self._shift_constraint_for_linker(constraint, len(s1), linker_len=3)
                con_path.write_text(format_constraint_file(shifted_con), encoding="utf-8")

                need_partition = compute_probs or effective_mode in (FoldingMode.PROBKNOT, FoldingMode.MEA)
                if need_partition:
                    notify("制約付き 2鎖分配関数 (partition) を計算中...")
                    run_with_invivo_fallback(
                        "partition",
                        [str(linked_fa), str(pfs_path), "-c", str(con_path), *md_args],
                    )
                    notify("塩基対確率 (ProbabilityPlot) を抽出中...")
                    self._run_cli(
                        "ProbabilityPlot",
                        [str(pfs_path), str(prob_txt_path), "--text"],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                    if prob_txt_path.is_file():
                        pair_probs, unpaired_probs = parse_probability_plot_text_with_linker(
                            prob_txt_path.read_text(encoding="utf-8", errors="replace"),
                            len(s1),
                            len(s2),
                            linker_len=3,
                        )

                if effective_mode == FoldingMode.PROBKNOT:
                    notify("ProbKnot で構造を抽出中...")
                    self._run_cli(
                        "ProbKnot",
                        [str(pfs_path), str(ct_path)],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                elif effective_mode == FoldingMode.MEA:
                    notify("MaxExpect (MEA) で構造を抽出中...")
                    self._run_cli(
                        "MaxExpect",
                        [str(pfs_path), str(ct_path)],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                elif effective_mode == FoldingMode.ALLSUB:
                    notify("AllSub で準最適構造群を計算中...")
                    run_with_invivo_fallback(
                        "AllSub",
                        [str(linked_fa), str(ct_path), "-c", str(con_path)],
                    )
                else:
                    notify("Fold (MFE) で構造を計算中...")
                    run_with_invivo_fallback(
                        "Fold",
                        [str(linked_fa), str(ct_path), "-c", str(con_path), *md_args],
                    )
            else:
                fa1 = work_dir / "strand1.fa"
                fa2 = work_dir / "strand2.fa"
                self._write_fasta(fa1, "strand1", s1)
                self._write_fasta(fa2, "strand2", s2)

                need_bipartition = self.has_tool("bipartition") and (
                    compute_probs or effective_mode in (FoldingMode.PROBKNOT, FoldingMode.MEA)
                )
                if need_bipartition:
                    try:
                        notify("2鎖分配関数 (bipartition) を計算中...")
                        run_with_invivo_fallback("bipartition", [str(fa1), str(fa2), str(pfs_path)])
                        notify("塩基対確率 (ProbabilityPlot) を抽出中...")
                        self._run_cli(
                            "ProbabilityPlot",
                            [str(pfs_path), str(prob_txt_path), "--text"],
                            cwd=work_dir,
                            datapath_override=effective_dt,
                            cancel_event=cancel_event,
                        )
                        if prob_txt_path.is_file():
                            pair_probs, unpaired_probs = parse_probability_plot_text_with_linker(
                                prob_txt_path.read_text(encoding="utf-8", errors="replace"),
                                len(s1),
                                len(s2),
                                linker_len=3,
                            )
                    except CalculationCancelledError:
                        raise
                    except RuntimeError as exc:
                        if effective_mode in (FoldingMode.PROBKNOT, FoldingMode.MEA):
                            raise
                        warnings.append(f"塩基対確率 (bipartition) の計算をスキップしました: {exc}")

                if effective_mode == FoldingMode.PROBKNOT:
                    notify("ProbKnot で構造を抽出中...")
                    self._run_cli(
                        "ProbKnot",
                        [str(pfs_path), str(ct_path)],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                elif effective_mode == FoldingMode.MEA:
                    notify("MaxExpect (MEA) で構造を抽出中...")
                    self._run_cli(
                        "MaxExpect",
                        [str(pfs_path), str(ct_path)],
                        cwd=work_dir,
                        datapath_override=effective_dt,
                        cancel_event=cancel_event,
                    )
                else:
                    notify("bifold で 2鎖構造を計算中...")
                    run_with_invivo_fallback("bifold", [str(fa1), str(fa2), str(ct_path)])

            ct_content = ct_path.read_text(encoding="utf-8", errors="replace") if ct_path.is_file() else ""
            structures = parse_ct(ct_content, pair_probs=pair_probs)
            if not structures:
                raise RuntimeError("複合体予測の出力 (.ct) から構造をパースできませんでした。")

            primary = structures[0]
            strand_break = primary.strand_break if primary.strand_break is not None else len(s1)

            intermolecular: List[BasePair] = []
            intra1: List[BasePair] = []
            intra2: List[BasePair] = []
            for bp in primary.pairs:
                if bp.i <= strand_break and bp.j > strand_break:
                    intermolecular.append(bp)
                elif bp.j <= strand_break:
                    intra1.append(bp)
                else:
                    intra2.append(bp)

            svg_layout: Optional[SvgLayoutData] = None
            if render_svg:
                svg_layout = self._render_svg_internal(
                    work_dir=work_dir,
                    ct_path=ct_path,
                    sequence=s1 + s2,
                    pairs=primary.pairs,
                    pfs_path=pfs_path if pfs_path.is_file() else None,
                    unpaired_probs=unpaired_probs,
                    strand_break=strand_break,
                    structure_index=1,
                    warnings=warnings,
                    datapath_override=effective_dt,
                )

            ascii_struct = format_dimer_ascii(
                s1,
                s2,
                intermolecular,
                dot_bracket=primary.dot_bracket,
            )

            return DimerResult(
                seq1=s1,
                seq2=s2,
                nucleic_acid=active_na,
                temperature_c=effective_temp_c,
                energy_kcal=primary.energy_kcal,
                dot_bracket=primary.dot_bracket,
                pairs=primary.pairs,
                intermolecular_pairs=intermolecular,
                intramolecular_pairs_1=intra1,
                intramolecular_pairs_2=intra2,
                strand_break=strand_break,
                ct_content=ct_content,
                svg_layout=svg_layout,
                ascii_structure=ascii_struct,
                engine_name=self.name,
                warnings=warnings,
                mode=effective_mode,
                unpaired_probs=unpaired_probs,
                pair_probs=pair_probs,
                suboptimal_structures=structures,
                strand1_type=strand1_na.value,
                strand2_type=strand2_na.value,
            )

    def analyze_riboswitch(
        self,
        sequence: str,
        rois: List[RegionOfInterest],
        constraint: Optional[FoldingConstraint] = None,
        nucleic_acid: NucleicAcidType = NucleicAcidType.RNA,
        mode: FoldingMode = FoldingMode.PROBKNOT,
        temperature_c: float = 25.0,
    ) -> RiboswitchComparisonResult:
        """リボスイッチの無制約 (OFF/基底) と制約あり (ON/リガンド結合模擬) を並列比較する"""
        unconstrained = self.fold_single(
            sequence=sequence,
            nucleic_acid=nucleic_acid,
            mode=mode,
            temperature_c=temperature_c,
            constraint=None,
            compute_probs=True,
            render_svg=True,
        )
        if constraint is not None and not constraint.is_empty():
            constrained = self.fold_single(
                sequence=sequence,
                nucleic_acid=nucleic_acid,
                mode=mode,
                temperature_c=temperature_c,
                constraint=constraint,
                compute_probs=True,
                render_svg=True,
            )
        else:
            constrained = unconstrained

        roi_uncon = compute_roi_accessibility(rois, unconstrained.pairs, unconstrained.unpaired_probs)
        roi_con = compute_roi_accessibility(rois, constrained.pairs, constrained.unpaired_probs)

        delta_dg: Optional[float] = None
        if unconstrained.energy_kcal is not None and constrained.energy_kcal is not None:
            delta_dg = constrained.energy_kcal - unconstrained.energy_kcal

        return RiboswitchComparisonResult(
            unconstrained=unconstrained,
            constrained=constrained,
            roi_unconstrained=roi_uncon,
            roi_constrained=roi_con,
            delta_dg_kcal=delta_dg,
        )
