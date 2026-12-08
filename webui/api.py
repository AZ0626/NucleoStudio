# ==============================================================================
# NucleoStudio - webui/api.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - pywebview: BSD-3-Clause License
# ==============================================================================

from __future__ import annotations

import ctypes
import dataclasses
import re
import sys
import threading
import time
import uuid
import webbrowser
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from core import __version__
from core.config import (
    CORE_TOOLS,
    OPTIONAL_TOOLS,
    AppConfig,
    RNAstructureStatus,
    detect_rnastructure,
    load_config,
    save_config,
)
from core.models import SecondaryStructure, ValidationResult, VisualizationData
from core.pcr_designer import design_pcr_steps
from core.pcr_simulator import simulate_multi_stage_pcr
from core.sequence_utils import (
    clean_sequence,
    get_complement,
    transcribe_dna,
    transcription,
    translate_sequence,
)
from core.structure import (
    CalculationCancelledError,
    DimerResult,
    FoldingConstraint,
    FoldingMode,
    FoldResult,
    NucleicAcidType,
    RNAstructureEngine,
    RegionOfInterest,
    RiboswitchComparisonResult,
    RoiAccessibility,
    compute_roi_accessibility,
    detect_start_codons,
    detect_wge_rois,
    find_motif_rois,
    find_sequence_rois,
    parse_constraint_inputs,
)
from core.validator import PrimerValidator
from core.updater import (
    RELEASES_PAGE_URL,
    check_for_updates as fetch_latest_release_info,
    download_installer,
    launch_installer,
)

_NA_MAP: Dict[str, NucleicAcidType] = {
    "rna": NucleicAcidType.RNA,
    "rna_invivo": NucleicAcidType.RNA_INVIVO,
    "dna": NucleicAcidType.DNA,
}

_MODE_MAP: Dict[str, FoldingMode] = {
    "probknot": FoldingMode.PROBKNOT,
    "shapeknots": FoldingMode.SHAPEKNOTS,
    "mfe": FoldingMode.MFE,
    "mea": FoldingMode.MEA,
    "allsub": FoldingMode.ALLSUB,
}


def _status_to_dict(st: RNAstructureStatus) -> Dict[str, Any]:
    return {
        "available": st.available,
        "exe_dir": str(st.exe_dir) if st.exe_dir else "",
        "data_tables_dir": str(st.data_tables_dir) if st.data_tables_dir else "",
        "found_tools": sorted(st.found_tools.keys()),
        "missing_tools": list(st.missing_tools),
        "core_tools": list(CORE_TOOLS),
        "optional_tools": list(OPTIONAL_TOOLS),
        "message": st.message,
        "version": st.version,
        "configured_dir": st.configured_dir,
        "using_configured_dir": st.using_configured_dir,
        "fallback_warning": st.fallback_warning,
    }


def _serialize_secondary_structure(st: SecondaryStructure) -> Dict[str, Any]:
    return {
        "category_name": st.category_name,
        "primer": st.primer,
        "message": st.message,
        "structure": st.structure,
        "is_valid": st.is_valid,
        "engine": st.engine,
        "dot_bracket": st.dot_bracket,
        "seq1": st.seq1,
        "seq2": st.seq2,
        "strand_break": st.strand_break,
        "pairs_count": len(st.pairs),
    }


def _serialize_structure_result(res: Any) -> Dict[str, Any]:
    is_dimer = isinstance(res, DimerResult)
    seq1 = res.seq1 if is_dimer else res.sequence
    seq2 = res.seq2 if is_dimer else ""
    combined_seq = seq1 + seq2
    strand_break = res.strand_break if is_dimer else None
    s1_type = (res.strand1_type or res.nucleic_acid.value) if is_dimer else res.nucleic_acid.value
    s2_type = (res.strand2_type or res.nucleic_acid.value) if is_dimer else ""
    is_hybrid = is_dimer and ((s1_type == "dna") != (s2_type == "dna"))

    return {
        "sequence": combined_seq,
        "seq1": seq1,
        "seq2": seq2,
        "strand_break": strand_break,
        "strand1_type": s1_type,
        "strand2_type": s2_type,
        "is_hybrid": is_hybrid,
        "nucleic_acid": res.nucleic_acid.value,
        "mode": res.mode.value,
        "temperature_c": res.temperature_c,
        "energy_kcal": res.energy_kcal,
        "dot_bracket": res.dot_bracket,
        "pairs": [
            {"i": bp.i, "j": bp.j, "level": bp.level, "probability": bp.probability}
            for bp in res.pairs
        ],
        "intermolecular_count": len(res.intermolecular_pairs) if is_dimer else 0,
        "intramolecular_1_count": len(res.intramolecular_pairs_1) if is_dimer else len(res.pairs),
        "intramolecular_2_count": len(res.intramolecular_pairs_2) if is_dimer else 0,
        "pk_count": sum(1 for bp in res.pairs if bp.level >= 1),
        "unpaired_probs": list(res.unpaired_probs),
        "pair_probs": [
            {"i": i, "j": j, "p": p}
            for (i, j), p in res.pair_probs.items()
            if p >= 0.005
        ],
        "suboptimal_structures": [
            {
                "index": st.index,
                "sequence": st.sequence,
                "energy_kcal": st.energy_kcal,
                "dot_bracket": st.dot_bracket,
                "strand_break": st.strand_break,
                "pairs_count": len(st.pairs),
                "pk_count": sum(1 for bp in st.pairs if bp.level >= 1),
            }
            for st in res.suboptimal_structures
        ],
        "ascii_structure": res.ascii_structure if is_dimer else "",
        "engine_name": res.engine_name,
        "warnings": list(res.warnings),
    }


def _serialize_roi_acc(acc: RoiAccessibility) -> Dict[str, Any]:
    return {
        "name": acc.roi.name,
        "start": acc.roi.start,
        "end": acc.roi.end,
        "color": acc.roi.color,
        "mean_unpaired_prob": acc.mean_unpaired_prob,
        "mean_paired_prob": acc.mean_paired_prob,
        "pseudoknot_bases": acc.pseudoknot_bases,
        "paired_bases_in_structure": acc.paired_bases_in_structure,
    }


def _win_read_clipboard() -> str:
    """Win32 API でクリップボードの Unicode テキストを取得する"""
    if sys.platform != "win32":
        return ""
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr) or ""
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _win_write_clipboard(text: str) -> bool:
    """Win32 API でクリップボードへ Unicode テキストを書き込む"""
    if sys.platform != "win32":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    data = (text or "").encode("utf-16-le") + b"\x00\x00"
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hglobal = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hglobal:
            return False
        ptr = kernel32.GlobalLock(hglobal)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, data, len(data))
        finally:
            kernel32.GlobalUnlock(hglobal)
        return bool(user32.SetClipboardData(CF_UNICODETEXT, hglobal))
    finally:
        user32.CloseClipboard()


class NucleoStudioApi:
    """pywebview js_api として公開するバックエンドブリッジ"""

    def __init__(
        self,
        config: Optional[AppConfig] = None,
        rnastructure_engine: Optional[RNAstructureEngine] = None,
    ):
        self.config: AppConfig = config if config is not None else load_config()
        self.rnastructure_engine: RNAstructureEngine = (
            rnastructure_engine
            if rnastructure_engine is not None
            else RNAstructureEngine(configured_dir=self.config.rnastructure_exe_dir)
        )
        self._window = None
        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._jobs_lock = threading.Lock()
        self._last_vis_data: Optional[VisualizationData] = None

    def attach_window(self, window) -> None:
        self._window = window

    # ------------------------------------------------------------------
    # アプリ情報・設定系 API
    # ------------------------------------------------------------------
    def get_app_info(self) -> Dict[str, Any]:
        return {
            "version": __version__,
            "config": dataclasses.asdict(self.config),
            "rnastructure": _status_to_dict(self.rnastructure_engine.status),
        }

    def browse_rnastructure_dir(self) -> Dict[str, Any]:
        if self._window is None:
            return {"ok": False, "path": "", "error": "ウィンドウが初期化されていません。"}
        try:
            import webview

            dialog_type = (
                webview.FileDialog.FOLDER
                if hasattr(webview, "FileDialog")
                else webview.FOLDER_DIALOG
            )
            chosen = self._window.create_file_dialog(dialog_type)
            if chosen and len(chosen) > 0:
                return {"ok": True, "path": str(chosen[0])}
            return {"ok": False, "path": ""}
        except Exception as exc:
            return {"ok": False, "path": "", "error": str(exc)}

    def update_rnastructure_dir(self, exe_dir: str) -> Dict[str, Any]:
        self.config.rnastructure_exe_dir = (exe_dir or "").strip()
        save_config(self.config)
        st = self.rnastructure_engine.reload(self.config.rnastructure_exe_dir)
        return {
            "ok": True,
            "config": dataclasses.asdict(self.config),
            "rnastructure": _status_to_dict(st),
        }

    def check_rnastructure_preview(self, exe_dir: str) -> Dict[str, Any]:
        st = detect_rnastructure((exe_dir or "").strip())
        return {"ok": True, "rnastructure": _status_to_dict(st)}

    def save_primer_settings(self, engine_mode: str, temp_c: float) -> Dict[str, Any]:
        if engine_mode not in ("auto", "rnastructure", "primer3"):
            engine_mode = "auto"
        try:
            temp_val = float(temp_c)
        except (TypeError, ValueError):
            return {"ok": False, "error": "評価温度には数値を入力してください。"}

        self.config.primer_structure_engine = engine_mode
        self.config.primer_structure_temp_c = temp_val
        save_config(self.config)
        return {"ok": True, "config": dataclasses.asdict(self.config)}

    # ------------------------------------------------------------------
    # アップデート確認・ダウンロード API (GitHub Releases)
    # ------------------------------------------------------------------
    def check_for_updates(self) -> Dict[str, Any]:
        try:
            info = fetch_latest_release_info(__version__)
            return {
                "ok": True,
                **dataclasses.asdict(info),
                "is_frozen": bool(getattr(sys, "frozen", False)),
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": str(exc),
                "current_version": __version__,
                "latest_version": __version__,
                "update_available": False,
                "release_url": RELEASES_PAGE_URL,
                "is_frozen": bool(getattr(sys, "frozen", False)),
            }

    def open_external_url(self, url: str) -> Dict[str, Any]:
        target = (url or "").strip()
        if not target.lower().startswith(("https://", "http://")):
            return {"ok": False, "error": "許可されていない URL スキームです。"}
        try:
            webbrowser.open(target)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def read_clipboard_text(self) -> Dict[str, Any]:
        try:
            return {"ok": True, "text": _win_read_clipboard()}
        except Exception as exc:
            return {"ok": False, "text": "", "error": str(exc)}

    def write_clipboard_text(self, text: str) -> Dict[str, Any]:
        try:
            ok = _win_write_clipboard(str(text or ""))
            return {"ok": ok}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def start_update_download(
        self,
        installer_url: str,
        installer_name: str = "NucleoStudio-Setup.exe",
        silent: bool = True,
    ) -> Dict[str, Any]:
        if not installer_url or not str(installer_url).lower().startswith("https://"):
            return {"ok": False, "error": "有効な HTTPS インストーラー URL がありません。"}

        job_id = self._create_job("インストーラーのダウンロードを準備中...")
        cancel_event = self._get_cancel_event(job_id)

        def on_progress(downloaded: int, total: int) -> None:
            dl_mb = downloaded / (1024 * 1024)
            if total > 0:
                tot_mb = total / (1024 * 1024)
                pct = min(100, int(downloaded * 100 / total))
                self._set_job_progress(
                    job_id,
                    f"ダウンロード中... {dl_mb:.1f} / {tot_mb:.1f} MB ({pct}%)",
                )
            else:
                self._set_job_progress(job_id, f"ダウンロード中... {dl_mb:.1f} MB")

        def worker():
            try:
                dest_path = download_installer(
                    url=installer_url,
                    filename=installer_name,
                    on_progress=on_progress,
                    cancel_event=cancel_event,
                )
                self._set_job_progress(job_id, "インストーラーを起動しています...")
                launch_installer(dest_path, silent=bool(silent))

                should_close = bool(
                    self._window is not None and getattr(sys, "frozen", False)
                )
                self._finish_job(
                    job_id,
                    {
                        "installer_path": str(dest_path),
                        "will_close": should_close,
                    },
                )
                if should_close and self._window is not None:
                    threading.Timer(0.6, self._window.destroy).start()
            except CalculationCancelledError:
                self._mark_job_cancelled(job_id)
            except Exception as exc:
                self._fail_job(job_id, str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "job_id": job_id}

    def save_text_file(
        self,
        default_name: str,
        content: str,
        file_type_label: str = "SVG ファイル",
        ext: str = "*.svg",
    ) -> Dict[str, Any]:
        if self._window is None:
            return {"ok": False, "error": "ウィンドウが初期化されていません。"}
        try:
            import webview

            dialog_type = (
                webview.FileDialog.SAVE
                if hasattr(webview, "FileDialog")
                else webview.SAVE_DIALOG
            )
            result = self._window.create_file_dialog(
                dialog_type,
                save_filename=default_name,
                file_types=(f"{file_type_label} ({ext})",),
            )
            if not result:
                return {"ok": False, "cancelled": True}
            target_path = result[0] if isinstance(result, (list, tuple)) else result
            Path(target_path).write_text(content or "", encoding="utf-8")
            return {"ok": True, "path": str(target_path)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # ジョブ管理ヘルパー
    # ------------------------------------------------------------------
    def _create_job(self, initial_progress: str) -> str:
        job_id = uuid.uuid4().hex[:12]
        with self._jobs_lock:
            if len(self._jobs) > 25:
                finished = [
                    k
                    for k, v in self._jobs.items()
                    if v.get("status") in ("done", "error", "cancelled")
                ]
                for k in finished[:10]:
                    self._jobs.pop(k, None)
            self._jobs[job_id] = {
                "status": "running",
                "progress": initial_progress,
                "started_at": time.perf_counter(),
                "elapsed_sec": 0.0,
                "result": None,
                "error": None,
                "cancel_event": threading.Event(),
            }
        return job_id

    def _get_cancel_event(self, job_id: str) -> Optional[threading.Event]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            return job["cancel_event"] if job else None

    def _set_job_progress(self, job_id: str, msg: str) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job and job["status"] == "running":
                job["progress"] = msg

    def _mark_job_cancelled(self, job_id: str) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job:
                job["status"] = "cancelled"
                job["elapsed_sec"] = time.perf_counter() - job["started_at"]
                job["progress"] = "キャンセルされました"

    def _finish_job(self, job_id: str, result: Dict[str, Any]) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job:
                if job["cancel_event"].is_set():
                    job["status"] = "cancelled"
                    job["elapsed_sec"] = time.perf_counter() - job["started_at"]
                    return
                job["status"] = "done"
                job["elapsed_sec"] = time.perf_counter() - job["started_at"]
                job["result"] = result

    def _fail_job(self, job_id: str, error: str) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job:
                if job["cancel_event"].is_set():
                    job["status"] = "cancelled"
                    job["elapsed_sec"] = time.perf_counter() - job["started_at"]
                    return
                job["status"] = "error"
                job["elapsed_sec"] = time.perf_counter() - job["started_at"]
                job["error"] = error

    def cancel_job(self, job_id: str) -> Dict[str, Any]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return {"ok": False, "error": "指定されたジョブが見つかりません。"}
            if job["status"] not in ("running", "cancelling"):
                return {"ok": False, "status": job["status"]}
            job["cancel_event"].set()
            job["status"] = "cancelling"
            job["progress"] = "キャンセル処理中..."
            return {"ok": True}

    def poll_job(self, job_id: str) -> Dict[str, Any]:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if not job:
                return {"status": "error", "error": "指定されたジョブが見つかりません。"}
            active = job["status"] in ("running", "cancelling")
            elapsed = (
                time.perf_counter() - job["started_at"]
                if active
                else job["elapsed_sec"]
            )
            return {
                "status": job["status"],
                "progress": job["progress"],
                "elapsed_sec": elapsed,
                "result": job["result"],
                "error": job["error"],
            }

    # ------------------------------------------------------------------
    # タブ 1: プライマー検証 API
    # ------------------------------------------------------------------
    def start_primer_check(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        raw_fwd = str(payload.get("fwd_primer", ""))
        raw_rev = str(payload.get("rev_primer", ""))
        raw_tmpl = str(payload.get("template", ""))

        fwd, _ = clean_sequence(raw_fwd)
        rev, _ = clean_sequence(raw_rev)
        tmpl, _ = clean_sequence(raw_tmpl)

        if not all([fwd, rev, tmpl]):
            return {"ok": False, "error": "鋳型DNA・5' Primer・3' Primer のすべてを入力してください。"}
        if not re.fullmatch(r"[ATGC]+", fwd + rev + tmpl):
            return {"ok": False, "error": "塩基配列には A, T, G, C のみを使用してください。"}

        try:
            is_final = bool(payload.get("is_final_pcr", False))
            dna_conc = float(payload.get("dna_conc", 200.0))
            mv_conc = float(payload.get("mv_conc", 50.0))
            dv_conc = float(payload.get("dv_conc", 2.0))
            dntp_conc = float(payload.get("dntp_conc", 0.4))
            engine_mode = str(payload.get("structure_engine_mode", self.config.primer_structure_engine))
            temp_c = float(payload.get("structure_temp_c", self.config.primer_structure_temp_c))
        except (TypeError, ValueError):
            return {"ok": False, "error": "パラメータには数値を入力してください。"}

        job_id = self._create_job("初期化しています...")
        cancel_event = self._get_cancel_event(job_id)

        def worker():
            try:
                t0 = time.perf_counter()
                validator = PrimerValidator(
                    fwd_primer=fwd,
                    rev_primer=rev,
                    template=tmpl,
                    is_final_pcr=is_final,
                    mv_conc=mv_conc,
                    dv_conc=dv_conc,
                    dntp_conc=dntp_conc,
                    dna_conc=dna_conc,
                    structure_engine_mode=engine_mode,
                    structure_temp_c=temp_c,
                    rnastructure_engine=self.rnastructure_engine,
                )
                fwd_res, rev_res = validator.execute(
                    on_progress=lambda msg: self._set_job_progress(job_id, msg),
                    cancel_event=cancel_event,
                )
                vis_data = validator.get_visualization_data()
                self._last_vis_data = vis_data
                elapsed = time.perf_counter() - t0
                ng_count = sum(1 for r in (fwd_res + rev_res) if not r.is_valid)

                vis_dict = dataclasses.asdict(vis_data)
                vis_dict.pop("thermo_warnings", None)

                self._finish_job(
                    job_id,
                    {
                        "cleaned": {"fwd": fwd, "rev": rev, "template": tmpl},
                        "fwd_results": [dataclasses.asdict(r) for r in fwd_res],
                        "rev_results": [dataclasses.asdict(r) for r in rev_res],
                        "vis_data": vis_dict,
                        "structures": [
                            _serialize_secondary_structure(s)
                            for s in vis_data.thermo_warnings
                        ],
                        "ng_count": ng_count,
                        "elapsed_sec": elapsed,
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                    },
                )
            except CalculationCancelledError:
                self._mark_job_cancelled(job_id)
            except Exception as exc:
                self._fail_job(job_id, str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {"ok": True, "job_id": job_id, "cleaned": {"fwd": fwd, "rev": rev, "template": tmpl}}

    # ------------------------------------------------------------------
    # タブ 2: 配列ユーティリティ API
    # ------------------------------------------------------------------
    def run_sequence_utility(
        self, action: str, raw_text: str, use_promoter: bool = True
    ) -> Dict[str, Any]:
        if not raw_text or not raw_text.strip():
            return {"ok": False, "error": "配列を入力してください。"}

        cleaned, non_standard = clean_sequence(raw_text)
        info_note = ""
        promoter_name: Optional[str] = None
        try:
            if action == "cleanup":
                out = cleaned
                label = f"長さ: {len(out)} bp"
            elif action == "transcription":
                tr = transcribe_dna(raw_text, use_promoter=bool(use_promoter))
                out = tr.rna_sequence
                label = f"長さ: {len(out)} nt (RNA)"
                info_note = tr.note
                promoter_name = tr.promoter_name
            elif action == "complement":
                out = get_complement(raw_text)
                label = f"長さ: {len(out)} bp"
            elif action == "translation":
                out = translate_sequence(raw_text)
                label = f"アミノ酸長: {len(out)} aa"
            else:
                return {"ok": False, "error": f"不明な操作です: {action}"}

            return {
                "ok": True,
                "output": out,
                "length_label": label,
                "info_note": info_note,
                "promoter_name": promoter_name,
                "non_standard": non_standard,
            }
        except ValueError as exc:
            return {
                "ok": False,
                "error": str(exc),
                "non_standard": non_standard,
                "length_label": "翻訳失敗",
                "info_note": "",
                "promoter_name": None,
            }

    # ------------------------------------------------------------------
    # タブ 3: PCR シミュレーション & 自動設計 API
    # ------------------------------------------------------------------
    def run_pcr_simulation(
        self, template: str, target: str, stages: List[Dict[str, str]]
    ) -> Dict[str, Any]:
        if not template or not template.strip():
            return {"ok": False, "error": "初期鋳型DNAを入力してください。"}

        primers_list: List[Tuple[str, str]] = []
        for idx, st in enumerate(stages or [], start=1):
            fwd = str(st.get("fwd", "")).strip()
            rev = str(st.get("rev", "")).strip()
            if not fwd or not rev:
                return {"ok": False, "error": f"Stage {idx} のプライマーが入力されていません。"}
            primers_list.append((fwd, rev))

        if not primers_list:
            return {"ok": False, "error": "少なくとも1つの PCR ステージを入力してください。"}

        results = simulate_multi_stage_pcr(template, primers_list)
        last_product = None
        pcr_failed = False
        for res in results:
            if res["success"]:
                last_product = res["product"]
            else:
                pcr_failed = True
                break

        target_match = None
        target_len = 0
        if not pcr_failed and last_product and target and target.strip():
            target_clean, _ = clean_sequence(target)
            target_len = len(target_clean)
            target_match = last_product.upper() == target_clean.upper()

        return {
            "ok": True,
            "stages": results,
            "failed": pcr_failed,
            "final_product": last_product or "",
            "final_length": len(last_product) if last_product else 0,
            "target_match": target_match,
            "target_length": target_len,
        }

    def run_pcr_designer(
        self,
        template: str,
        target: str,
        max_primer_len: int = 80,
        target_tm: float = 60.0,
    ) -> Dict[str, Any]:
        if not template or not template.strip() or not target or not target.strip():
            return {
                "ok": False,
                "error": "自動設計を行うには「初期鋳型DNA」と「目的の最終PCR産物」の両方を入力してください。",
            }
        try:
            max_len = int(max_primer_len)
            tm = float(target_tm)
        except (TypeError, ValueError):
            return {"ok": False, "error": "パラメータ（最大長・目標Tm）には数値を入力してください。"}

        return design_pcr_steps(
            template, target, max_intermediate_primer_len=max_len, target_tm=tm
        )

    # ------------------------------------------------------------------
    # タブ 4: RNA・リボスイッチ解析 API
    # ------------------------------------------------------------------
    def clean_rna_sequence(
        self, raw_text: str, to_rna: bool = False, to_dna: bool = False
    ) -> Dict[str, Any]:
        cleaned, non_standard = clean_sequence(raw_text or "")
        if to_dna:
            cleaned = cleaned.replace("U", "T")
        elif to_rna:
            cleaned = cleaned.replace("T", "U")
        return {"ok": True, "sequence": cleaned, "non_standard": non_standard}

    def detect_wge_rois(self, sequence: str) -> Dict[str, Any]:
        cleaned, _ = clean_sequence(sequence or "")
        if not cleaned:
            return {"ok": False, "error": "先に塩基配列を入力してください。", "rois": []}
        rois = detect_wge_rois(cleaned)
        return {"ok": True, "rois": [dataclasses.asdict(r) for r in rois]}

    def find_motif_rois(self, sequence: str, motif: str, name: str = "") -> Dict[str, Any]:
        cleaned, _ = clean_sequence(sequence or "")
        mot = (motif or "").strip().upper()
        if not cleaned or not mot:
            return {"ok": False, "error": "配列とモチーフを入力してください。", "rois": []}
        label = name.strip() or f"モチーフ({mot})"
        rois = find_motif_rois(cleaned, mot, name=label)
        return {"ok": True, "rois": [dataclasses.asdict(r) for r in rois[:12]]}

    def start_rna_prediction(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if not self.rnastructure_engine.is_available():
            return {
                "ok": False,
                "needs_setup": True,
                "error": "RNAstructure が見つからないため構造予測を実行できません。右上の「外部ツール設定」から指定してください。",
            }

        complex_mode = str(payload.get("complex_mode", "single"))
        if complex_mode not in ("single", "homodimer", "heterodimer"):
            complex_mode = "single"

        seq1, non_std1 = clean_sequence(str(payload.get("sequence", "")))
        if not seq1:
            return {"ok": False, "error": "塩基配列を入力してください。"}
        if non_std1:
            return {
                "ok": False,
                "error": f"鎖 1 に標準塩基 (A, T, G, C, U) 以外の文字が含まれています: {', '.join(non_std1)}",
            }

        seq2 = ""
        if complex_mode == "heterodimer":
            seq2, non_std2 = clean_sequence(str(payload.get("sequence2", "")))
            if not seq2:
                return {"ok": False, "error": "ヘテロ複合体予測では鎖 2 の塩基配列も入力してください。"}
            if non_std2:
                return {
                    "ok": False,
                    "error": f"鎖 2 に標準塩基 (A, T, G, C, U) 以外の文字が含まれています: {', '.join(non_std2)}",
                }
        elif complex_mode == "homodimer":
            seq2 = seq1

        try:
            temp_c = float(payload.get("temperature_c", self.config.rna_default_temp_c))
        except (TypeError, ValueError):
            return {"ok": False, "error": "反応温度には数値を入力してください。"}

        default_na = _NA_MAP.get(str(payload.get("nucleic_acid", "rna")), NucleicAcidType.RNA)
        if complex_mode == "heterodimer":
            s1_na = _NA_MAP.get(str(payload.get("strand1_na") or payload.get("nucleic_acid", "rna")), default_na)
            s2_na = _NA_MAP.get(str(payload.get("strand2_na") or payload.get("nucleic_acid", "rna")), default_na)
        else:
            s1_na = default_na
            s2_na = default_na

        mode = _MODE_MAP.get(str(payload.get("mode", "probknot")), FoldingMode.PROBKNOT)
        raw_roi_queries = payload.get("roi_queries")
        roi_queries: List[Dict[str, str]] = raw_roi_queries if isinstance(raw_roi_queries, list) else []

        total_len = len(seq1) + len(seq2)
        constraint: Optional[FoldingConstraint] = None
        try:
            parsed_con = parse_constraint_inputs(
                ss_spec=str(payload.get("ss_spec", "")),
                forced_pairs_spec=str(payload.get("pairs_spec", "")),
                forbidden_pairs_spec=str(payload.get("forbid_spec", "")),
                seq_len=total_len,
            )
            if not parsed_con.is_empty():
                constraint = parsed_con
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        max_dist_raw = str(payload.get("max_distance_mode", "auto")).strip().lower()
        max_distance: Optional[int] = None
        extra_warnings: List[str] = []
        if max_dist_raw == "auto":
            if total_len > 400 and (
                complex_mode == "single" or constraint is not None
            ):
                max_distance = 300
                extra_warnings.append(
                    "配列長が 400 nt を超えるため、タイムアウト防止として最大対合距離 (-md 300) を自動適用しました"
                    "（全距離を探索する場合は「最大対合距離: 制限なし」を選択してください）。"
                )
        elif max_dist_raw != "none":
            try:
                parsed_md = int(max_dist_raw)
                if parsed_md > 0:
                    max_distance = parsed_md
            except ValueError:
                pass

        compute_probs = True
        if mode in (FoldingMode.MFE, FoldingMode.ALLSUB, FoldingMode.SHAPEKNOTS) and total_len > 300:
            compute_probs = False
            extra_warnings.append(
                "長鎖 (>300 nt) の高速計算のため、MFE/AllSub/ShapeKnots 実行時の"
                "アンサンブル確率 (partition) 計算を省略しました。"
            )

        mode_label = {
            "single": "単鎖構造を計算中...",
            "homodimer": "ホモ二量体構造を計算中...",
            "heterodimer": "ヘテロ複合体構造を計算中...",
        }[complex_mode]
        job_id = self._create_job(mode_label)
        cancel_event = self._get_cancel_event(job_id)

        def worker():
            try:
                t0 = time.perf_counter()
                if complex_mode == "single":
                    raw_res = self.rnastructure_engine.fold_single(
                        sequence=seq1,
                        nucleic_acid=s1_na,
                        mode=mode,
                        temperature_c=temp_c,
                        constraint=constraint,
                        compute_probs=compute_probs,
                        render_svg=False,
                        max_distance=max_distance,
                        cancel_event=cancel_event,
                        on_progress=lambda msg: self._set_job_progress(job_id, msg),
                    )
                    res_s1, res_s2 = raw_res.sequence, ""
                else:
                    raw_res = self.rnastructure_engine.fold_complex(
                        seq1=seq1,
                        seq2=seq2,
                        strand1_na=s1_na,
                        strand2_na=s2_na,
                        mode=mode,
                        temperature_c=temp_c,
                        constraint=constraint,
                        compute_probs=compute_probs,
                        render_svg=False,
                        max_distance=max_distance,
                        cancel_event=cancel_event,
                        on_progress=lambda msg: self._set_job_progress(job_id, msg),
                    )
                    res_s1, res_s2 = raw_res.seq1, raw_res.seq2

                if extra_warnings:
                    raw_res.warnings.extend(extra_warnings)

                rois_data: List[Dict[str, Any]] = []
                if roi_queries:
                    matched_rois = find_sequence_rois(res_s1, res_s2, roi_queries)
                    roi_acc = compute_roi_accessibility(matched_rois, raw_res.pairs, raw_res.unpaired_probs)
                    rois_data = [_serialize_roi_acc(a) for a in roi_acc]

                elapsed = time.perf_counter() - t0
                eng_status = self.rnastructure_engine.status
                self._finish_job(
                    job_id,
                    {
                        "complex_mode": complex_mode,
                        "result": _serialize_structure_result(raw_res),
                        "rois": rois_data,
                        "constraints_applied": constraint is not None,
                        "engine_info": {
                            "exe_dir": str(eng_status.exe_dir) if eng_status.exe_dir else "",
                            "version": eng_status.version,
                            "using_configured_dir": eng_status.using_configured_dir,
                        },
                        "elapsed_sec": elapsed,
                        "timestamp": datetime.now().strftime("%H:%M:%S"),
                    },
                )
            except CalculationCancelledError:
                self._mark_job_cancelled(job_id)
            except Exception as exc:
                self._fail_job(job_id, str(exc))

        threading.Thread(target=worker, daemon=True).start()
        return {
            "ok": True,
            "job_id": job_id,
            "cleaned_sequence": seq1,
            "cleaned_sequence2": seq2 if complex_mode == "heterodimer" else "",
        }
