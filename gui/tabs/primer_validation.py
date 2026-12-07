# ==============================================================================
# NucleoStudio - gui/tabs/primer_validation.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import os
import queue
import re
import threading
import time
import webbrowser
from datetime import datetime
from tkinter import Menu, messagebox
from typing import List, Optional, Tuple

import ttkbootstrap as ttk
from ttkbootstrap.widgets.scrolled import ScrolledText

from core import PrimerValidator
from core.config import AppConfig, load_config, save_config
from core.models import SecondaryStructure, ValidationResult, VisualizationData
from core.sequence_utils import clean_sequence
from core.structure import (
    BasePair,
    RNAstructureEngine,
    assign_pseudoknot_levels,
    parse_draw_svg,
)
from gui.widgets import ArcDiagramCanvas, Structure2DCanvas
from report import HtmlReportGenerator

ENGINE_LABELS = {
    "auto": "自動 (≤60bp: Primer3 / >60bp: RNAstructure)",
    "rnastructure": "すべて RNAstructure を使用",
    "primer3": "Primer3 のみ (>60bp はスキップ)",
}
LABEL_TO_ENGINE = {v: k for k, v in ENGINE_LABELS.items()}

_IGNORED_DIRTY_KEYSYMS = {
    "Return",
    "KP_Enter",
    "Tab",
    "Shift_L",
    "Shift_R",
    "Control_L",
    "Control_R",
    "Alt_L",
    "Alt_R",
    "Left",
    "Right",
    "Up",
    "Down",
    "Home",
    "End",
    "Prior",
    "Next",
    "Escape",
    "Caps_Lock",
    "Num_Lock",
}


class PrimerValidationTab(ttk.Frame):
    """プライマー検証タブ画面クラス"""

    def __init__(
        self,
        parent,
        config: Optional[AppConfig] = None,
        rnastructure_engine: Optional[RNAstructureEngine] = None,
    ):
        super().__init__(parent, padding=10)
        self.last_vis_data = None  # 最後の検証結果を保持
        self.config = config if config is not None else load_config()
        self.rnastructure_engine = (
            rnastructure_engine
            if rnastructure_engine is not None
            else RNAstructureEngine(configured_dir=self.config.rnastructure_exe_dir)
        )

        self.dna_conc = 200.0
        self.mv_conc = 50.0
        self.dv_conc = 2.0
        self.dntp_conc = 0.4
        self.structure_engine_mode = self.config.primer_structure_engine
        self.structure_temp_c = self.config.primer_structure_temp_c

        self._is_running = False
        self._run_seq_id = 0
        self._msg_queue: queue.Queue = queue.Queue()
        self._init_ui()

    def set_engine(self, config: AppConfig, engine: RNAstructureEngine) -> None:
        self.config = config
        self.rnastructure_engine = engine
        self.structure_engine_mode = config.primer_structure_engine
        self.structure_temp_c = config.primer_structure_temp_c

    def _init_ui(self):
        """ウィジェットの構築と配置"""
        # ---------- 1. 入力エリア ----------
        input_group = ttk.Labelframe(
            self, text="塩基配列入力(5' → 3')", padding=15
        )
        input_group.pack(fill="x", expand=False, pady=(0, 10))
        input_group.columnconfigure(1, weight=1)

        # 鋳型DNA
        ttk.Label(input_group, text="鋳型DNA (Sense鎖)").grid(
            row=0, column=0, sticky="nw", pady=5, padx=(0, 5)
        )
        self.text_template = ScrolledText(
            input_group, height=5, font=("Courier New", 10), autohide=True, padding=0
        )
        self.text_template.grid(row=0, column=1, columnspan=2, sticky="ew", pady=5)
        self._bind_context_menu(self.text_template.text)
        self._bind_dirty_tracking(self.text_template.text)

        # 5' Primer
        ttk.Label(input_group, text="5' Primer (Forward)").grid(
            row=1, column=0, sticky="w", pady=5, padx=(0, 5)
        )
        self.entry_fwd = ttk.Entry(input_group, font=("Courier New", 11))
        self.entry_fwd.grid(row=1, column=1, columnspan=2, sticky="ew", pady=5)
        self._bind_context_menu(self.entry_fwd)
        self._bind_dirty_tracking(self.entry_fwd)
        self.entry_fwd.bind("<Return>", lambda _e: self._on_run_check())

        # 3' Primer
        ttk.Label(input_group, text="3' Primer (Reverse)").grid(
            row=2, column=0, sticky="w", pady=5, padx=(0, 5)
        )
        self.entry_rev = ttk.Entry(input_group, font=("Courier New", 11))
        self.entry_rev.grid(row=2, column=1, columnspan=2, sticky="ew", pady=5)
        self._bind_context_menu(self.entry_rev)
        self._bind_dirty_tracking(self.entry_rev)
        self.entry_rev.bind("<Return>", lambda _e: self._on_run_check())

        self.var_is_final_pcr = ttk.BooleanVar(value=False)
        chk_final = ttk.Checkbutton(
            input_group,
            text="Final PCR用 (上限30mer)",
            variable=self.var_is_final_pcr,
            command=self._mark_inputs_dirty,
            bootstyle="primary",
        )
        chk_final.grid(row=3, column=0, columnspan=2, sticky="w", pady=5)

        # ボタンコンテナ
        btn_container = ttk.Frame(input_group)
        btn_container.grid(row=3, column=2, sticky="e", pady=5)

        btn_clear = ttk.Button(
            btn_container,
            text="入力クリア",
            command=self._on_clear_inputs,
            bootstyle="warning",
        )
        btn_clear.pack(side="left", padx=5)

        btn_details = ttk.Button(
            btn_container,
            text="パラメータ設定",
            command=self._on_show_details,
            bootstyle="info-outline",
        )
        btn_details.pack(side="left", padx=5)

        self.btn_run = ttk.Button(
            btn_container,
            text="チェック実行",
            command=self._on_run_check,
            bootstyle="success",
        )
        self.btn_run.pack(side="right")

        # ---------- 2. 操作・ステータスエリア ----------
        self.control_panel = ttk.Frame(self)
        self.control_panel.pack(fill="x", pady=5)

        status_frame = ttk.Frame(self.control_panel)
        status_frame.pack(side="left", fill="x", expand=True)

        self.progress = ttk.Progressbar(
            status_frame,
            mode="indeterminate",
            length=130,
            bootstyle="info-striped",
        )
        self.progress.pack(side="left", padx=(0, 8))

        self.var_status = ttk.StringVar(value="待機中（配列を入力して「チェック実行」を押してください）")
        self.lbl_status = ttk.Label(
            status_frame,
            textvariable=self.var_status,
            font=("Meiryo UI", 9, "bold"),
            bootstyle="secondary",
        )
        self.lbl_status.pack(side="left", fill="x", expand=True)

        self.btn_viz = ttk.Button(
            self.control_panel,
            text="HTMLレポートを表示",
            command=self._on_visualize,
            bootstyle="info",
            state="disabled",
        )
        self.btn_viz.pack(side="right", padx=5)

        self.btn_gui_viz = ttk.Button(
            self.control_panel,
            text="GUIで二次構造を確認",
            command=self._on_visualize_gui,
            bootstyle="primary-outline",
            state="disabled",
        )
        self.btn_gui_viz.pack(side="right", padx=5)

        # ---------- 3. 結果表示エリア ----------
        self.result_group = ttk.Labelframe(self, text="検証結果", padding=15)
        self.result_group.pack(fill="both", expand=True, pady=(10, 0))
        self.result_group.columnconfigure(0, weight=1)
        self.result_group.rowconfigure(1, weight=1)
        self.result_group.rowconfigure(3, weight=1)

        ttk.Label(
            self.result_group, text="5' Primer (Forward) の結果:", font=("", 11, "bold")
        ).grid(row=0, column=0, sticky="w")
        self.result_fwd = ScrolledText(
            self.result_group, height=12, font=("Meiryo UI", 10), autohide=True
        )
        self.result_fwd.text.configure(state="disabled")
        self.result_fwd.grid(row=1, column=0, sticky="nsew", pady=(5, 10))

        ttk.Label(
            self.result_group, text="3' Primer (Reverse) の結果:", font=("", 11, "bold")
        ).grid(row=2, column=0, sticky="w")
        self.result_rev = ScrolledText(
            self.result_group, height=12, font=("Meiryo UI", 10), autohide=True
        )
        self.result_rev.text.configure(state="disabled")
        self.result_rev.grid(row=3, column=0, sticky="nsew", pady=(5, 0))

    def _bind_context_menu(self, widget):
        """ウィジェットに右クリックメニューをバインドする"""
        menu = Menu(widget, tearoff=0)
        menu.add_command(
            label="切り取り", command=lambda: widget.event_generate("<<Cut>>")
        )
        menu.add_command(
            label="コピー", command=lambda: widget.event_generate("<<Copy>>")
        )
        menu.add_command(
            label="貼り付け", command=lambda: widget.event_generate("<<Paste>>")
        )

        def show_menu(event):
            menu.tk_popup(event.x_root, event.y_root)
            return "break"

        widget.bind("<Button-3>", show_menu)

    def _bind_dirty_tracking(self, widget) -> None:
        """配列入力欄の編集を検知して未チェック表示に切り替える"""

        def on_key_release(event):
            if event.keysym in _IGNORED_DIRTY_KEYSYMS:
                return
            # Ctrl+C 等のコピー操作は変更とみなさない
            if (event.state & 0x4) and event.keysym.lower() in ("c", "a"):
                return
            self._mark_inputs_dirty()

        widget.bind("<KeyRelease>", on_key_release, add="+")
        widget.bind("<<Paste>>", lambda _e: self.after(1, self._mark_inputs_dirty), add="+")
        widget.bind("<<Cut>>", lambda _e: self.after(1, self._mark_inputs_dirty), add="+")

    def _mark_inputs_dirty(self) -> None:
        """前回の検証結果がある状態で入力が変更されたことを表示する"""
        if self._is_running or self.last_vis_data is None:
            return
        self.var_status.set("● 入力が変更されました（未チェック）")
        self.lbl_status.configure(bootstyle="warning")
        self.result_group.configure(text="検証結果 (入力変更あり・未チェック)")

    def _clear_result_widgets(self) -> None:
        for widget in (self.result_fwd, self.result_rev):
            widget.text.configure(state="normal")
            widget.delete("1.0", "end")
            widget.text.configure(state="disabled")

    def _render_running_placeholder(self) -> None:
        for widget in (self.result_fwd, self.result_rev):
            widget.text.configure(state="normal")
            widget.delete("1.0", "end")
            widget.tag_configure("running_msg", foreground="#6c757d", font=("Meiryo UI", 10, "italic"))
            widget.insert("end", "検証を実行しています...\n", "running_msg")
            widget.text.configure(state="disabled")

    def _on_clear_inputs(self):
        """入力フィールドをクリアする"""
        if self._is_running:
            return
        if messagebox.askyesno("確認", "入力内容をすべて消去しますか？", parent=self):
            self.entry_fwd.delete(0, "end")
            self.entry_rev.delete(0, "end")
            self.text_template.delete("1.0", "end")

            self.dna_conc = 200.0
            self.mv_conc = 50.0
            self.dv_conc = 2.0
            self.dntp_conc = 0.4

            self.last_vis_data = None
            self.btn_viz.configure(state="disabled")
            self.btn_gui_viz.configure(state="disabled")
            self._clear_result_widgets()
            self.result_group.configure(text="検証結果")
            self.var_status.set("待機中（配列を入力して「チェック実行」を押してください）")
            self.lbl_status.configure(bootstyle="secondary")

    def _on_show_details(self):
        """詳細設定ダイアログ（別ウィンドウ）を表示する"""
        dialog = ttk.Toplevel(self)
        dialog.title("詳細設定 (PCR熱力学パラメータ・構造予測)")
        dialog.resizable(False, False)
        dialog.transient(self.winfo_toplevel())
        dialog.grab_set()

        parent = self.winfo_toplevel()
        parent_x = parent.winfo_x()
        parent_y = parent.winfo_y()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()

        child_w = 500
        child_h = 340
        x = parent_x + (parent_w - child_w) // 2
        y = parent_y + (parent_h - child_h) // 2
        dialog.geometry(f"{child_w}x{child_h}+{x}+{y}")

        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="プライマー濃度 (nM):").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 10))
        entry_dna = ttk.Entry(frame, width=18)
        entry_dna.insert(0, str(self.dna_conc))
        entry_dna.grid(row=0, column=1, sticky="w", pady=6)

        ttk.Label(frame, text="1価陽イオン濃度 (mM):").grid(row=1, column=0, sticky="w", pady=6, padx=(0, 10))
        entry_mv = ttk.Entry(frame, width=18)
        entry_mv.insert(0, str(self.mv_conc))
        entry_mv.grid(row=1, column=1, sticky="w", pady=6)

        ttk.Label(frame, text="2価陽イオン濃度 (mM):").grid(row=2, column=0, sticky="w", pady=6, padx=(0, 10))
        entry_dv = ttk.Entry(frame, width=18)
        entry_dv.insert(0, str(self.dv_conc))
        entry_dv.grid(row=2, column=1, sticky="w", pady=6)

        ttk.Label(frame, text="dNTP濃度 (mM):").grid(row=3, column=0, sticky="w", pady=6, padx=(0, 10))
        entry_dntp = ttk.Entry(frame, width=18)
        entry_dntp.insert(0, str(self.dntp_conc))
        entry_dntp.grid(row=3, column=1, sticky="w", pady=6)

        ttk.Label(frame, text="二次構造予測エンジン:").grid(row=4, column=0, sticky="w", pady=6, padx=(0, 10))
        var_engine = ttk.StringVar(value=ENGINE_LABELS.get(self.structure_engine_mode, ENGINE_LABELS["auto"]))
        ttk.Combobox(
            frame,
            textvariable=var_engine,
            values=list(ENGINE_LABELS.values()),
            state="readonly",
            width=36,
        ).grid(row=4, column=1, sticky="ew", pady=6)

        ttk.Label(frame, text="RNAstructure 評価温度 (°C):").grid(row=5, column=0, sticky="w", pady=6, padx=(0, 10))
        entry_temp = ttk.Entry(frame, width=18)
        entry_temp.insert(0, str(self.structure_temp_c))
        entry_temp.grid(row=5, column=1, sticky="w", pady=6)

        def apply_values():
            try:
                self.dna_conc = float(entry_dna.get())
                self.mv_conc = float(entry_mv.get())
                self.dv_conc = float(entry_dv.get())
                self.dntp_conc = float(entry_dntp.get())
                self.structure_temp_c = float(entry_temp.get())
                self.structure_engine_mode = LABEL_TO_ENGINE.get(var_engine.get(), "auto")

                self.config.primer_structure_engine = self.structure_engine_mode
                self.config.primer_structure_temp_c = self.structure_temp_c
                save_config(self.config)
                self._mark_inputs_dirty()
                dialog.destroy()
            except ValueError:
                messagebox.showerror("入力エラー", "パラメータには数値を入力してください。", parent=dialog)

        btn_apply = ttk.Button(frame, text="設定を適用", command=apply_values, bootstyle="success")
        btn_apply.grid(row=6, column=0, columnspan=2, pady=14)

    def _get_inputs(self) -> Tuple[str, str, str]:
        """入力フィールドから値を取得し、整形して返す"""
        fwd, _ = clean_sequence(self.entry_fwd.get())
        rev, _ = clean_sequence(self.entry_rev.get())
        tmpl, _ = clean_sequence(self.text_template.get("1.0", "end-1c"))

        self.entry_fwd.delete(0, "end")
        self.entry_fwd.insert(0, fwd)
        self.entry_rev.delete(0, "end")
        self.entry_rev.insert(0, rev)
        self.text_template.delete("1.0", "end")
        self.text_template.insert("1.0", tmpl)
        return fwd, rev, tmpl

    def _validate_inputs(self, fwd: str, rev: str, tmpl: str) -> bool:
        """入力値の基本的な形式チェック"""
        if not all([fwd, rev, tmpl]):
            messagebox.showerror(
                "入力エラー", "すべてのフィールドを入力してください。", parent=self
            )
            return False

        if not re.fullmatch(r"[ATGCatgc]+", fwd + rev + tmpl):
            messagebox.showerror(
                "入力エラー",
                "塩基配列には A, T, G, C のみを使用してください。",
                parent=self,
            )
            return False
        return True

    def _on_run_check(self):
        """実行ボタン押下時のイベントハンドラ（非同期実行＋進捗表示）"""
        if self._is_running:
            return

        fwd, rev, tmpl = self._get_inputs()
        if not self._validate_inputs(fwd, rev, tmpl):
            return

        self._is_running = True
        self._run_seq_id += 1
        seq_id = self._run_seq_id

        self.btn_run.configure(state="disabled", text="検証中...")
        self.btn_viz.configure(state="disabled")
        self.btn_gui_viz.configure(state="disabled")
        self.result_group.configure(text="検証結果 (実行中...)")
        self._render_running_placeholder()
        self.var_status.set("検証中... 初期化しています")
        self.lbl_status.configure(bootstyle="info")
        self.progress.start(12)
        self.update_idletasks()

        is_final = self.var_is_final_pcr.get()
        mv_conc = self.mv_conc
        dv_conc = self.dv_conc
        dntp_conc = self.dntp_conc
        dna_conc = self.dna_conc
        engine_mode = self.structure_engine_mode
        temp_c = self.structure_temp_c
        rnastructure_engine = self.rnastructure_engine
        started_at = time.perf_counter()

        def worker():
            try:
                validator = PrimerValidator(
                    fwd,
                    rev,
                    tmpl,
                    is_final,
                    mv_conc=mv_conc,
                    dv_conc=dv_conc,
                    dntp_conc=dntp_conc,
                    dna_conc=dna_conc,
                    structure_engine_mode=engine_mode,
                    structure_temp_c=temp_c,
                    rnastructure_engine=rnastructure_engine,
                )
                results_fwd, results_rev = validator.execute(
                    on_progress=lambda msg: self._msg_queue.put(("progress", seq_id, msg))
                )
                vis_data = validator.get_visualization_data()
                elapsed = time.perf_counter() - started_at
                self._msg_queue.put(("success", seq_id, results_fwd, results_rev, vis_data, elapsed))
            except Exception as exc:
                self._msg_queue.put(("error", seq_id, str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self.after(25, self._poll_worker_queue)

    def _poll_worker_queue(self) -> None:
        """ワーカースレッドからの進捗・完了通知をメインスレッドで安全に処理する"""
        while True:
            try:
                item = self._msg_queue.get_nowait()
            except queue.Empty:
                break

            kind = item[0]
            if kind == "progress":
                _, sid, msg = item
                self._on_progress_update(sid, msg)
            elif kind == "success":
                _, sid, results_fwd, results_rev, vis_data, elapsed = item
                self._on_check_success(sid, results_fwd, results_rev, vis_data, elapsed)
            elif kind == "error":
                _, sid, err_msg = item
                self._on_check_error(sid, err_msg)

        if self._is_running:
            self.after(25, self._poll_worker_queue)

    def _on_progress_update(self, seq_id: int, msg: str) -> None:
        if not self._is_running or seq_id != self._run_seq_id:
            return
        self.var_status.set(f"検証中... {msg}")

    def _on_check_success(
        self,
        seq_id: int,
        results_fwd: List[ValidationResult],
        results_rev: List[ValidationResult],
        vis_data: VisualizationData,
        elapsed_sec: float,
    ) -> None:
        if seq_id != self._run_seq_id:
            return
        self._is_running = False
        self.progress.stop()
        self.btn_run.configure(state="normal", text="チェック実行")

        self.last_vis_data = vis_data
        self.btn_viz.configure(state="normal")
        self.btn_gui_viz.configure(state="normal")

        self._render_results(self.result_fwd, results_fwd)
        self._render_results(self.result_rev, results_rev)

        now_str = datetime.now().strftime("%H:%M:%S")
        ng_count = sum(1 for r in (results_fwd + results_rev) if not r.is_valid)
        self.result_group.configure(text=f"検証結果 (最終実行: {now_str})")
        if ng_count == 0:
            self.var_status.set(f"✔ 完了 ({now_str} / {elapsed_sec:.2f}秒) — 全項目 OK")
            self.lbl_status.configure(bootstyle="success")
        else:
            self.var_status.set(f"⚠ 完了 ({now_str} / {elapsed_sec:.2f}秒) — NG {ng_count}件")
            self.lbl_status.configure(bootstyle="danger")

    def _on_check_error(self, seq_id: int, err_msg: str) -> None:
        if seq_id != self._run_seq_id:
            return
        self._is_running = False
        self.progress.stop()
        self.btn_run.configure(state="normal", text="チェック実行")
        self.result_group.configure(text="検証結果 (エラー)")
        self.var_status.set("✖ エラーにより検証が中断されました")
        self.lbl_status.configure(bootstyle="danger")
        self._clear_result_widgets()
        messagebox.showerror("検証エラー", f"プライマー検証中にエラーが発生しました:\n{err_msg}", parent=self)

    def _on_visualize(self):
        """HTML レポート表示ボタン押下時"""
        if not self.last_vis_data:
            return

        try:
            path = "result.html"
            HtmlReportGenerator.generate(self.last_vis_data, path)
            webbrowser.open("file://" + os.path.realpath(path))
        except Exception as e:
            messagebox.showerror(
                "エラー", f"レポート生成に失敗しました: {e}", parent=self
            )

    def _on_visualize_gui(self):
        """Python GUI 内で二次構造をインタラクティブ表示する"""
        if not self.last_vis_data:
            return
        structs: List[SecondaryStructure] = self.last_vis_data.thermo_warnings
        if not structs:
            messagebox.showinfo("構造情報なし", "表示できる二次構造予測データがありません。", parent=self)
            return

        win = ttk.Toplevel(self)
        win.title("プライマー二次構造・ダイマー ビューア")
        win.geometry("900x680")
        win.transient(self.winfo_toplevel())

        top_bar = ttk.Frame(win, padding=10)
        top_bar.pack(fill="x")

        ttk.Label(top_bar, text="表示対象:", font=("Meiryo UI", 10, "bold")).pack(side="left", padx=(0, 6))
        labels = [
            f"{i + 1}. [{'OK' if s.is_valid else 'NG'}] {s.primer} - {s.category_name} ({s.engine})"
            for i, s in enumerate(structs)
        ]
        var_sel = ttk.StringVar(value=labels[0])
        combo = ttk.Combobox(top_bar, textvariable=var_sel, values=labels, state="readonly", width=58)
        combo.pack(side="left", fill="x", expand=True)

        var_msg = ttk.StringVar(value="")
        ttk.Label(win, textvariable=var_msg, padding=(10, 2), font=("Meiryo UI", 10)).pack(anchor="w")

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=10, pady=(4, 10))

        c2d = Structure2DCanvas(nb, compact=True)
        carc = ArcDiagramCanvas(nb)
        txt_frame = ttk.Frame(nb, padding=8)
        txt_box = ScrolledText(txt_frame, font=("Consolas", 11), autohide=True)
        txt_box.pack(fill="both", expand=True)

        nb.add(c2d, text="2D 構造")
        nb.add(carc, text="Arc 図")
        nb.add(txt_frame, text="構造テキスト / Dot-Bracket")

        def render_selected(_evt=None):
            idx = combo.current()
            if idx < 0 or idx >= len(structs):
                return
            st = structs[idx]
            var_msg.set(f"{st.primer} / {st.category_name}: {st.message}")

            seq_full = (st.seq1 or "") + (st.seq2 or "")
            base_pairs: List[BasePair] = assign_pseudoknot_levels(st.pairs) if st.pairs else []
            layout = (
                parse_draw_svg(st.raw_svg, seq_full, base_pairs, strand_break=st.strand_break)
                if st.raw_svg and seq_full
                else None
            )
            if seq_full:
                c2d.set_data(seq_full, base_pairs, layout=layout, strand_break=st.strand_break)
                carc.set_data(seq_full, base_pairs, strand_break=st.strand_break)
            else:
                c2d.clear()

            txt_box.text.configure(state="normal")
            txt_box.delete("1.0", "end")
            body_parts = [f"評価: {st.message}", f"エンジン: {st.engine}"]
            if st.dot_bracket:
                body_parts.append(f"\nDot-Bracket:\n{st.dot_bracket}")
            if st.structure:
                body_parts.append(f"\n構造表示:\n{st.structure}")
            elif st.is_valid and not st.pairs:
                body_parts.append("\n（有意な安定構造は検出されませんでした）")
            txt_box.insert("1.0", "\n".join(body_parts))
            txt_box.text.configure(state="disabled")

        combo.bind("<<ComboboxSelected>>", render_selected)
        render_selected()

    def _render_results(
        self, text_widget: ScrolledText, results: List[ValidationResult]
    ):
        """結果リストをテキストウィジェットに表示する"""
        text_widget.text.configure(state="normal")
        text_widget.delete("1.0", "end")

        text_widget.tag_configure(
            "pass_mark", foreground="#28a745", font=("Consolas", 10, "bold")
        )
        text_widget.tag_configure(
            "fail_mark", foreground="#dc3545", font=("Consolas", 10, "bold")
        )

        for res in results:
            mark = "[ OK ]" if res.is_valid else "[ NG ]"
            tag = "pass_mark" if res.is_valid else "fail_mark"

            text_widget.insert("end", f"{mark} ", tag)
            text_widget.insert("end", f"[{res.category}] {res.message}\n")

            if res.detail:
                for d in res.detail:
                    text_widget.insert("end", f"            ・{d}\n")

        text_widget.text.configure(state="disabled")
