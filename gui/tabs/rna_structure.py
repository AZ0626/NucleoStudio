# ==============================================================================
# NucleoStudio - gui/tabs/rna_structure.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from datetime import datetime
from tkinter import Menu, messagebox
from typing import Callable, Dict, List, Optional

import ttkbootstrap as ttk
from ttkbootstrap.widgets.scrolled import ScrolledText

from core.config import AppConfig, load_config
from core.sequence_utils import clean_sequence, transcription
from core.structure import (
    FoldingConstraint,
    FoldingMode,
    FoldResult,
    NucleicAcidType,
    RNAstructureEngine,
    RegionOfInterest,
    RiboswitchComparisonResult,
    compute_roi_accessibility,
    detect_wge_rois,
    find_motif_rois,
    generate_circular_layout,
    parse_constraint_inputs,
)
from gui.widgets import (
    AccessibilityCanvas,
    ArcDiagramCanvas,
    DotPlotCanvas,
    Structure2DCanvas,
)

ROI_PALETTE = ("#0ea5e9", "#f59e0b", "#10b981", "#a855f7", "#ef4444", "#14b8a6")

NA_LABEL_MAP: Dict[str, NucleicAcidType] = {
    "RNA (標準 Turner)": NucleicAcidType.RNA,
    "RNA (DMEM 生理条件・37°C)": NucleicAcidType.RNA_INVIVO,
    "DNA (--DNA)": NucleicAcidType.DNA,
}

MODE_LABEL_MAP: Dict[str, FoldingMode] = {
    "シュードノット (ProbKnot)": FoldingMode.PROBKNOT,
    "高精度シュードノット (ShapeKnots)": FoldingMode.SHAPEKNOTS,
    "MFE (Fold)": FoldingMode.MFE,
    "MEA (MaxExpect)": FoldingMode.MEA,
    "準最適構造 (AllSub)": FoldingMode.ALLSUB,
}


class RnaStructureTab(ttk.Frame):
    """小麦胚芽抽出液 (WGE) 無細胞系対応・RNA/リボスイッチ構造予測タブ"""

    def __init__(
        self,
        parent,
        config: Optional[AppConfig] = None,
        rnastructure_engine: Optional[RNAstructureEngine] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
    ):
        super().__init__(parent, padding=8)
        self.config = config if config is not None else load_config()
        self.engine = (
            rnastructure_engine
            if rnastructure_engine is not None
            else RNAstructureEngine(configured_dir=self.config.rnastructure_exe_dir)
        )
        self.on_open_settings = on_open_settings

        self.rois: List[RegionOfInterest] = []
        self._last_fold: Optional[FoldResult] = None
        self._last_comparison: Optional[RiboswitchComparisonResult] = None
        self._is_running = False
        self._run_started_at = 0.0
        self._msg_queue: queue.Queue = queue.Queue()

        self._init_ui()
        self.refresh_engine_status()

    def set_engine(self, config: AppConfig, engine: RNAstructureEngine) -> None:
        self.config = config
        self.engine = engine
        self.refresh_engine_status()

    def refresh_engine_status(self) -> None:
        if self.engine.is_available():
            tools = ", ".join(sorted(self.engine.status.found_tools.keys()))
            self.var_engine_badge.set(f"RNAstructure 接続済み ({tools})")
            self.lbl_engine_badge.configure(bootstyle="success")
        else:
            self.var_engine_badge.set("RNAstructure 未設定 (設定メニューから指定してください)")
            self.lbl_engine_badge.configure(bootstyle="warning")

    def _init_ui(self) -> None:
        # 上部ステータスバー
        top_bar = ttk.Frame(self)
        top_bar.pack(fill="x", pady=(0, 6))

        self.var_engine_badge = ttk.StringVar(value="")
        self.lbl_engine_badge = ttk.Label(top_bar, textvariable=self.var_engine_badge, font=("Meiryo UI", 9, "bold"))
        self.lbl_engine_badge.pack(side="left")

        if self.on_open_settings is not None:
            ttk.Button(
                top_bar,
                text="外部ツール設定",
                command=self.on_open_settings,
                bootstyle="secondary-outline",
            ).pack(side="right")

        # 左右 PanedWindow
        paned = ttk.Panedwindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left_container = ttk.Frame(paned, padding=(0, 0, 6, 0))
        right_container = ttk.Frame(paned, padding=(6, 0, 0, 0))
        paned.add(left_container, weight=2)
        paned.add(right_container, weight=5)

        self._build_left_pane(left_container)
        self._build_right_pane(right_container)

    def _build_left_pane(self, parent: ttk.Frame) -> None:
        # 1. 配列入力
        seq_group = ttk.Labelframe(parent, text="塩基配列入力 (5' → 3')", padding=8)
        seq_group.pack(fill="x", pady=(0, 6))

        self.text_seq = ScrolledText(seq_group, height=5, font=("Courier New", 10), autohide=True, padding=0)
        self.text_seq.pack(fill="x")
        self._bind_context_menu(self.text_seq.text)
        self.text_seq.text.bind("<KeyRelease>", self._on_seq_key_release, add="+")
        self.text_seq.text.bind("<<Paste>>", lambda _e: self.after(1, self._on_seq_edited), add="+")
        self.text_seq.text.bind("<<Cut>>", lambda _e: self.after(1, self._on_seq_edited), add="+")

        seq_btn_row = ttk.Frame(seq_group)
        seq_btn_row.pack(fill="x", pady=(6, 0))
        self.var_seq_len = ttk.StringVar(value="長さ: 0 nt")
        ttk.Label(seq_btn_row, textvariable=self.var_seq_len, font=("Meiryo UI", 9)).pack(side="left")
        ttk.Button(seq_btn_row, text="クリア", command=self._on_clear, bootstyle="warning-outline").pack(side="right", padx=2)
        ttk.Button(seq_btn_row, text="DNA→RNA変換", command=self._on_to_rna, bootstyle="info-outline").pack(side="right", padx=2)
        ttk.Button(seq_btn_row, text="整形", command=self._on_clean_seq, bootstyle="secondary-outline").pack(side="right", padx=2)

        # 2. WGE 反応条件 & 予測モード
        cond_group = ttk.Labelframe(parent, text="予測条件 (WGE 無細胞系向け設定)", padding=8)
        cond_group.pack(fill="x", pady=(0, 6))
        cond_group.columnconfigure(1, weight=1)

        ttk.Label(cond_group, text="分子種 / パラメータ:").grid(row=0, column=0, sticky="w", pady=3)
        self.var_na = ttk.StringVar(value="RNA (標準 Turner)")
        ttk.Combobox(
            cond_group,
            textvariable=self.var_na,
            values=list(NA_LABEL_MAP.keys()),
            state="readonly",
        ).grid(row=0, column=1, sticky="ew", pady=3, padx=(4, 0))

        ttk.Label(cond_group, text="予測モード:").grid(row=1, column=0, sticky="w", pady=3)
        self.var_mode = ttk.StringVar(value="シュードノット (ProbKnot)")
        ttk.Combobox(
            cond_group,
            textvariable=self.var_mode,
            values=list(MODE_LABEL_MAP.keys()),
            state="readonly",
        ).grid(row=1, column=1, sticky="ew", pady=3, padx=(4, 0))

        ttk.Label(cond_group, text="反応温度 (°C):").grid(row=2, column=0, sticky="w", pady=3)
        temp_frame = ttk.Frame(cond_group)
        temp_frame.grid(row=2, column=1, sticky="ew", pady=3, padx=(4, 0))
        self.var_temp = ttk.StringVar(value=f"{self.config.rna_default_temp_c:.1f}")
        ttk.Entry(temp_frame, textvariable=self.var_temp, width=7).pack(side="left")
        for label, val in (("25°C(WGE)", "25.0"), ("26°C", "26.0"), ("30°C", "30.0"), ("37°C", "37.0")):
            ttk.Button(
                temp_frame,
                text=label,
                command=lambda v=val: self.var_temp.set(v),
                bootstyle="secondary-outline",
                padding=(4, 1),
            ).pack(side="left", padx=2)

        # 3. 注目領域 (ROI: 5' GAA / IRES / 開始コドン)
        roi_group = ttk.Labelframe(parent, text="注目領域 (ROI: 5' GAA / IRES / 開始コドン)", padding=8)
        roi_group.pack(fill="both", expand=True, pady=(0, 6))

        quick_row = ttk.Frame(roi_group)
        quick_row.pack(fill="x", pady=(0, 4))
        ttk.Button(quick_row, text="5' GAA自動検出", command=self._on_auto_detect_wge, bootstyle="info-outline").pack(side="left", padx=2)

        self.var_motif = ttk.StringVar(value="CAA")
        ttk.Combobox(
            quick_row,
            textvariable=self.var_motif,
            values=["AUG", "CAA", "GCU", "GAAGAA"],
            width=8,
        ).pack(side="left", padx=(6, 2))
        ttk.Button(quick_row, text="モチーフ検索追加", command=self._on_add_motif_roi, bootstyle="secondary-outline").pack(side="left", padx=2)

        manual_row = ttk.Frame(roi_group)
        manual_row.pack(fill="x", pady=(0, 4))
        self.var_roi_name = ttk.StringVar(value="IRES領域")
        self.var_roi_start = ttk.StringVar(value="1")
        self.var_roi_end = ttk.StringVar(value="15")
        ttk.Entry(manual_row, textvariable=self.var_roi_name, width=12).pack(side="left", padx=(0, 3))
        ttk.Entry(manual_row, textvariable=self.var_roi_start, width=5).pack(side="left", padx=2)
        ttk.Label(manual_row, text="-").pack(side="left")
        ttk.Entry(manual_row, textvariable=self.var_roi_end, width=5).pack(side="left", padx=2)
        ttk.Button(manual_row, text="追加", command=self._on_add_manual_roi, bootstyle="primary-outline").pack(side="left", padx=3)
        ttk.Button(manual_row, text="削除", command=self._on_remove_roi, bootstyle="danger-outline").pack(side="right")

        self.tree_roi = ttk.Treeview(
            roi_group,
            columns=("name", "range"),
            show="headings",
            height=4,
        )
        self.tree_roi.heading("name", text="領域名")
        self.tree_roi.heading("range", text="位置 (1-based)")
        self.tree_roi.column("name", width=150, anchor="w")
        self.tree_roi.column("range", width=90, anchor="center")
        self.tree_roi.pack(fill="both", expand=True)

        # 4. ON/OFF リガンド結合制約比較
        con_group = ttk.Labelframe(parent, text="リボスイッチ ON/OFF 制約比較 (任意)", padding=8)
        con_group.pack(fill="x", pady=(0, 6))
        con_group.columnconfigure(1, weight=1)

        self.var_enable_compare = ttk.BooleanVar(value=False)
        ttk.Checkbutton(
            con_group,
            text="無制約 (基底) と 制約あり (ON模擬) を比較する",
            variable=self.var_enable_compare,
            bootstyle="primary",
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))

        ttk.Label(con_group, text="強制一本鎖 (例 10-20):").grid(row=1, column=0, sticky="w", pady=2)
        self.var_ss_spec = ttk.StringVar(value="")
        ttk.Entry(con_group, textvariable=self.var_ss_spec).grid(row=1, column=1, sticky="ew", pady=2, padx=(4, 0))

        ttk.Label(con_group, text="強制塩基対 (例 5:45):").grid(row=2, column=0, sticky="w", pady=2)
        self.var_pairs_spec = ttk.StringVar(value="")
        ttk.Entry(con_group, textvariable=self.var_pairs_spec).grid(row=2, column=1, sticky="ew", pady=2, padx=(4, 0))

        ttk.Label(con_group, text="禁止塩基対 (例 12:30):").grid(row=3, column=0, sticky="w", pady=2)
        self.var_forbid_spec = ttk.StringVar(value="")
        ttk.Entry(con_group, textvariable=self.var_forbid_spec).grid(row=3, column=1, sticky="ew", pady=2, padx=(4, 0))

        # 5. 実行ボタン & プログレスバー
        run_frame = ttk.Frame(parent)
        run_frame.pack(fill="x")

        self.btn_run = ttk.Button(
            run_frame,
            text="構造予測を実行",
            command=self._on_run_prediction,
            bootstyle="success",
        )
        self.btn_run.pack(fill="x", pady=(0, 4))

        self.progress = ttk.Progressbar(run_frame, mode="indeterminate", bootstyle="info-striped")
        self.progress.pack(fill="x")
        self.var_run_status = ttk.StringVar(value="待機中")
        self.lbl_run_status = ttk.Label(run_frame, textvariable=self.var_run_status, font=("Meiryo UI", 9, "bold"), bootstyle="secondary")
        self.lbl_run_status.pack(anchor="w", pady=(2, 0))

    def _build_right_pane(self, parent: ttk.Frame) -> None:
        # 上部サマリー + ROI 露出度テーブル
        summary_group = ttk.Labelframe(parent, text="予測サマリー・ROI 露出度評価", padding=8)
        summary_group.pack(fill="x", pady=(0, 6))

        self.var_summary = ttk.StringVar(value="配列を入力して「構造予測を実行」を押してください。")
        ttk.Label(summary_group, textvariable=self.var_summary, font=("Meiryo UI", 10, "bold")).pack(anchor="w", pady=(0, 4))

        self.tree_roi_res = ttk.Treeview(
            summary_group,
            columns=("name", "range", "unpaired", "paired", "pk_bases", "diff"),
            show="headings",
            height=4,
        )
        for col, title, w, anchor in (
            ("name", "ROI 領域名", 140, "w"),
            ("range", "範囲", 80, "center"),
            ("unpaired", "平均露出度 (一本鎖確率)", 145, "center"),
            ("paired", "構造中対合塩基", 105, "center"),
            ("pk_bases", "PK関与塩基", 90, "center"),
            ("diff", "ON/OFF 変化", 110, "center"),
        ):
            self.tree_roi_res.heading(col, text=title)
            self.tree_roi_res.column(col, width=w, anchor=anchor)
        self.tree_roi_res.pack(fill="x")

        # 可視化サブタブ
        self.viz_notebook = ttk.Notebook(parent)
        self.viz_notebook.pack(fill="both", expand=True)

        self.canvas_2d = Structure2DCanvas(self.viz_notebook)
        self.canvas_arc = ArcDiagramCanvas(self.viz_notebook)
        self.canvas_access = AccessibilityCanvas(self.viz_notebook)
        self.canvas_dotplot = DotPlotCanvas(self.viz_notebook)

        # ON/OFF 並列比較フレーム
        compare_tab = ttk.Frame(self.viz_notebook, padding=4)
        compare_pane = ttk.Panedwindow(compare_tab, orient="horizontal")
        compare_pane.pack(fill="both", expand=True)
        left_cmp = ttk.Labelframe(compare_pane, text="無制約 (基底)", padding=4)
        right_cmp = ttk.Labelframe(compare_pane, text="制約あり (ON模擬)", padding=4)
        compare_pane.add(left_cmp, weight=1)
        compare_pane.add(right_cmp, weight=1)
        self.canvas_cmp_uncon = Structure2DCanvas(left_cmp, compact=True)
        self.canvas_cmp_uncon.pack(fill="both", expand=True)
        self.canvas_cmp_con = Structure2DCanvas(right_cmp, compact=True)
        self.canvas_cmp_con.pack(fill="both", expand=True)

        # 準最適構造 & テキスト出力タブ
        text_tab = ttk.Frame(self.viz_notebook, padding=6)
        text_tab.rowconfigure(1, weight=1)
        text_tab.columnconfigure(0, weight=1)

        sub_top = ttk.Frame(text_tab)
        sub_top.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.tree_subopt = ttk.Treeview(
            sub_top,
            columns=("idx", "energy", "pairs", "pk", "db"),
            show="headings",
            height=5,
        )
        for col, title, w in (
            ("idx", "#", 40),
            ("energy", "ΔG (kcal/mol)", 110),
            ("pairs", "塩基対数", 80),
            ("pk", "PKペア数", 80),
            ("db", "Dot-Bracket (クリックで2D切替)", 360),
        ):
            self.tree_subopt.heading(col, text=title)
            self.tree_subopt.column(col, width=w, anchor="center" if col != "db" else "w")
        self.tree_subopt.pack(side="left", fill="x", expand=True)
        self.tree_subopt.bind("<<TreeviewSelect>>", self._on_select_subopt)

        self.text_output = ScrolledText(text_tab, height=12, font=("Consolas", 10), autohide=True)
        self.text_output.grid(row=1, column=0, sticky="nsew")

        copy_row = ttk.Frame(text_tab)
        copy_row.grid(row=2, column=0, sticky="e", pady=(6, 0))
        ttk.Button(copy_row, text="Dot-Bracket をコピー", command=self._on_copy_dot_bracket, bootstyle="info-outline").pack(side="right")

        self.viz_notebook.add(self.canvas_2d, text="2D 構造")
        self.viz_notebook.add(self.canvas_arc, text="Arc 図 (PK確認)")
        self.viz_notebook.add(self.canvas_access, text="露出度グラフ")
        self.viz_notebook.add(self.canvas_dotplot, text="ドットプロット")
        self.viz_notebook.add(compare_tab, text="ON / OFF 比較")
        self.viz_notebook.add(text_tab, text="準最適・テキスト")

    def _bind_context_menu(self, widget) -> None:
        menu = Menu(widget, tearoff=0)
        menu.add_command(label="切り取り", command=lambda: widget.event_generate("<<Cut>>"))
        menu.add_command(label="コピー", command=lambda: widget.event_generate("<<Copy>>"))
        menu.add_command(label="貼り付け", command=lambda: widget.event_generate("<<Paste>>"))
        widget.bind("<Button-3>", lambda e: (menu.tk_popup(e.x_root, e.y_root), "break")[1])

    def _get_cleaned_seq(self) -> str:
        raw = self.text_seq.get("1.0", "end-1c")
        cleaned, _ = clean_sequence(raw)
        return cleaned

    def _update_seq_len(self) -> None:
        seq = self._get_cleaned_seq()
        self.var_seq_len.set(f"長さ: {len(seq)} nt")

    def _on_seq_key_release(self, event) -> None:
        self._update_seq_len()
        if event.keysym in {
            "Return", "KP_Enter", "Tab", "Shift_L", "Shift_R",
            "Control_L", "Control_R", "Alt_L", "Alt_R",
            "Left", "Right", "Up", "Down", "Home", "End", "Escape",
        }:
            return
        if (event.state & 0x4) and event.keysym.lower() in ("c", "a"):
            return
        self._on_seq_edited()

    def _on_seq_edited(self) -> None:
        self._update_seq_len()
        if not self._is_running and self._last_fold is not None:
            self.var_run_status.set("● 入力が変更されました（未再解析）")
            self.lbl_run_status.configure(bootstyle="warning")

    def _on_clean_seq(self) -> None:
        raw = self.text_seq.get("1.0", "end-1c")
        cleaned, non_std = clean_sequence(raw)
        self.text_seq.delete("1.0", "end")
        self.text_seq.insert("1.0", cleaned)
        self._on_seq_edited()
        if non_std:
            messagebox.showwarning("非標準文字を検出", f"標準塩基以外の文字が含まれています: {', '.join(non_std)}", parent=self)

    def _on_to_rna(self) -> None:
        rna = transcription(self.text_seq.get("1.0", "end-1c"))
        self.text_seq.delete("1.0", "end")
        self.text_seq.insert("1.0", rna)
        self._on_seq_edited()

    def _on_clear(self) -> None:
        self.text_seq.delete("1.0", "end")
        self.rois.clear()
        self._refresh_roi_tree()
        self._update_seq_len()

    def _refresh_roi_tree(self) -> None:
        for item in self.tree_roi.get_children():
            self.tree_roi.delete(item)
        for idx, roi in enumerate(self.rois):
            self.tree_roi.insert("", "end", iid=str(idx), values=(roi.name, f"{roi.start}-{roi.end}"))

    def _append_roi(self, roi: RegionOfInterest) -> None:
        for existing in self.rois:
            if existing.start == roi.start and existing.end == roi.end and existing.name == roi.name:
                return
        color = ROI_PALETTE[len(self.rois) % len(ROI_PALETTE)]
        self.rois.append(RegionOfInterest(name=roi.name, start=roi.start, end=roi.end, color=color))
        self._refresh_roi_tree()

    def _on_auto_detect_wge(self) -> None:
        seq = self._get_cleaned_seq()
        if not seq:
            messagebox.showwarning("入力エラー", "先に塩基配列を入力してください。", parent=self)
            return
        detected = detect_wge_rois(seq)
        if not detected:
            messagebox.showinfo("検出結果", "先頭付近の GAA モチーフや AUG が見つかりませんでした。", parent=self)
            return
        for r in detected:
            self._append_roi(r)

    def _on_add_motif_roi(self) -> None:
        seq = self._get_cleaned_seq()
        motif = self.var_motif.get().strip().upper()
        if not seq or not motif:
            return
        found = find_motif_rois(seq, motif, name=f"モチーフ({motif})")
        if not found:
            messagebox.showinfo("検索結果", f"配列内に '{motif}' は見つかりませんでした。", parent=self)
            return
        for r in found[:8]:
            self._append_roi(r)

    def _on_add_manual_roi(self) -> None:
        seq = self._get_cleaned_seq()
        name = self.var_roi_name.get().strip() or "注目領域"
        try:
            start = int(self.var_roi_start.get())
            end = int(self.var_roi_end.get())
        except ValueError:
            messagebox.showerror("入力エラー", "開始・終了位置には整数を入力してください。", parent=self)
            return
        if start > end:
            start, end = end, start
        if seq and (start < 1 or end > len(seq)):
            messagebox.showerror("範囲エラー", f"位置は 1 〜 {len(seq)} の範囲で指定してください。", parent=self)
            return
        self._append_roi(RegionOfInterest(name=name, start=start, end=end))

    def _on_remove_roi(self) -> None:
        selected = self.tree_roi.selection()
        if not selected:
            return
        indices = sorted((int(i) for i in selected), reverse=True)
        for idx in indices:
            if 0 <= idx < len(self.rois):
                self.rois.pop(idx)
        self._refresh_roi_tree()

    def _on_run_prediction(self) -> None:
        if self._is_running:
            return
        if not self.engine.is_available():
            msg = (
                "RNAstructure が見つからないため構造予測を実行できません。\n"
                "上部メニュー「設定 → 外部ツール設定」から RNAstructure の exe フォルダを指定してください。"
            )
            if self.on_open_settings is not None:
                if messagebox.askyesno("外部ツール未設定", msg + "\n\n設定画面を開きますか？", parent=self):
                    self.on_open_settings()
            else:
                messagebox.showwarning("外部ツール未設定", msg, parent=self)
            return

        seq, non_std = clean_sequence(self.text_seq.get("1.0", "end-1c"))
        if not seq:
            messagebox.showerror("入力エラー", "塩基配列を入力してください。", parent=self)
            return
        if non_std:
            messagebox.showerror("入力エラー", f"標準塩基 (A, T, G, C, U) 以外の文字が含まれています: {', '.join(non_std)}", parent=self)
            return

        try:
            temp_c = float(self.var_temp.get())
        except ValueError:
            messagebox.showerror("入力エラー", "反応温度には数値を入力してください。", parent=self)
            return

        na_type = NA_LABEL_MAP.get(self.var_na.get(), NucleicAcidType.RNA)
        mode = MODE_LABEL_MAP.get(self.var_mode.get(), FoldingMode.PROBKNOT)
        compare_enabled = self.var_enable_compare.get()

        constraint: Optional[FoldingConstraint] = None
        if compare_enabled:
            try:
                constraint = parse_constraint_inputs(
                    ss_spec=self.var_ss_spec.get(),
                    forced_pairs_spec=self.var_pairs_spec.get(),
                    forbidden_pairs_spec=self.var_forbid_spec.get(),
                    seq_len=len(seq),
                )
                if constraint.is_empty():
                    messagebox.showwarning("比較入力確認", "比較モードが ON ですが制約が空のため、単一予測として実行します。", parent=self)
                    compare_enabled = False
            except ValueError as exc:
                messagebox.showerror("制約入力エラー", str(exc), parent=self)
                return

        self._is_running = True
        self._run_started_at = time.perf_counter()
        self.btn_run.configure(state="disabled", text="解析中...")
        self.progress.start(12)
        self.var_run_status.set("解析中... RNAstructure で計算しています")
        self.lbl_run_status.configure(bootstyle="info")

        rois_snapshot = list(self.rois)

        def worker():
            try:
                if compare_enabled and constraint is not None:
                    cmp_res = self.engine.analyze_riboswitch(
                        sequence=seq,
                        rois=rois_snapshot,
                        constraint=constraint,
                        nucleic_acid=na_type,
                        mode=mode,
                        temperature_c=temp_c,
                    )
                    self._msg_queue.put(("success", cmp_res.unconstrained, cmp_res))
                else:
                    fold_res = self.engine.fold_single(
                        sequence=seq,
                        nucleic_acid=na_type,
                        mode=mode,
                        temperature_c=temp_c,
                        constraint=None,
                        compute_probs=True,
                        render_svg=True,
                    )
                    self._msg_queue.put(("success", fold_res, None))
            except Exception as exc:
                self._msg_queue.put(("error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()
        self.after(30, self._poll_worker_queue)

    def _poll_worker_queue(self) -> None:
        """ワーカースレッドからの予測結果をメインスレッドで安全に受け取る"""
        while True:
            try:
                item = self._msg_queue.get_nowait()
            except queue.Empty:
                break

            if item[0] == "success":
                self._on_prediction_success(item[1], item[2])
            elif item[0] == "error":
                self._on_prediction_error(item[1])

        if self._is_running:
            self.after(30, self._poll_worker_queue)

    def _on_prediction_error(self, err_msg: str) -> None:
        self._is_running = False
        self.progress.stop()
        self.btn_run.configure(state="normal", text="構造予測を実行")
        self.var_run_status.set("✖ エラー終了")
        self.lbl_run_status.configure(bootstyle="danger")
        messagebox.showerror("予測エラー", f"構造予測中にエラーが発生しました:\n{err_msg}", parent=self)

    def _on_prediction_success(
        self,
        fold_res: FoldResult,
        cmp_res: Optional[RiboswitchComparisonResult],
    ) -> None:
        self._is_running = False
        self.progress.stop()
        self.btn_run.configure(state="normal", text="構造予測を実行")
        self._last_fold = fold_res
        self._last_comparison = cmp_res

        pk_count = sum(1 for bp in fold_res.pairs if bp.level >= 1)
        dg_text = f"{fold_res.energy_kcal:.2f} kcal/mol" if fold_res.energy_kcal is not None else "算出なし (MEA/ProbKnot)"
        summary = (
            f"長さ: {len(fold_res.sequence)} nt | モード: {fold_res.mode.value} | "
            f"温度: {fold_res.temperature_c:.1f}°C | ΔG: {dg_text} | "
            f"総塩基対: {len(fold_res.pairs)} (シュードノット交差対: {pk_count})"
        )
        if cmp_res is not None and cmp_res.delta_dg_kcal is not None:
            summary += f" | ON/OFF ΔΔG: {cmp_res.delta_dg_kcal:+.2f} kcal/mol"
        self.var_summary.set(summary)
        now_str = datetime.now().strftime("%H:%M:%S")
        elapsed = (time.perf_counter() - self._run_started_at) if self._run_started_at > 0 else 0.0
        warn_suffix = f" (注意: {len(fold_res.warnings)}件)" if fold_res.warnings else ""
        self.var_run_status.set(f"✔ 完了 ({now_str} / {elapsed:.2f}秒){warn_suffix}")
        self.lbl_run_status.configure(bootstyle="success")

        # ROI テーブル更新
        for item in self.tree_roi_res.get_children():
            self.tree_roi_res.delete(item)

        roi_uncon = (
            cmp_res.roi_unconstrained
            if cmp_res is not None
            else compute_roi_accessibility(self.rois, fold_res.pairs, fold_res.unpaired_probs)
        )
        roi_con = cmp_res.roi_constrained if cmp_res is not None else []
        for idx, acc in enumerate(roi_uncon):
            diff_str = "-"
            if idx < len(roi_con):
                diff_pct = (roi_con[idx].mean_unpaired_prob - acc.mean_unpaired_prob) * 100.0
                diff_str = f"{diff_pct:+.1f}%"
            roi_len = max(1, acc.roi.end - acc.roi.start + 1)
            self.tree_roi_res.insert(
                "",
                "end",
                values=(
                    acc.roi.name,
                    f"{acc.roi.start}-{acc.roi.end}",
                    f"{acc.mean_unpaired_prob * 100:.1f}%",
                    f"{acc.paired_bases_in_structure}/{roi_len}",
                    str(acc.pseudoknot_bases),
                    diff_str,
                ),
            )

        # 各可視化キャンバスを更新
        self.canvas_2d.set_data(
            sequence=fold_res.sequence,
            pairs=fold_res.pairs,
            layout=fold_res.svg_layout,
            unpaired_probs=fold_res.unpaired_probs,
            rois=self.rois,
        )
        self.canvas_arc.set_data(
            sequence=fold_res.sequence,
            pairs=fold_res.pairs,
            rois=self.rois,
        )
        self.canvas_dotplot.set_data(
            sequence=fold_res.sequence,
            pairs=fold_res.pairs,
            pair_probs=fold_res.pair_probs,
        )

        if cmp_res is not None:
            self.canvas_access.set_data(
                sequence=fold_res.sequence,
                probs_primary=cmp_res.unconstrained.unpaired_probs,
                rois=self.rois,
                probs_secondary=cmp_res.constrained.unpaired_probs,
            )
            self.canvas_cmp_uncon.set_data(
                sequence=cmp_res.unconstrained.sequence,
                pairs=cmp_res.unconstrained.pairs,
                layout=cmp_res.unconstrained.svg_layout,
                unpaired_probs=cmp_res.unconstrained.unpaired_probs,
                rois=self.rois,
            )
            self.canvas_cmp_con.set_data(
                sequence=cmp_res.constrained.sequence,
                pairs=cmp_res.constrained.pairs,
                layout=cmp_res.constrained.svg_layout,
                unpaired_probs=cmp_res.constrained.unpaired_probs,
                rois=self.rois,
            )
        else:
            self.canvas_access.set_data(
                sequence=fold_res.sequence,
                probs_primary=fold_res.unpaired_probs,
                rois=self.rois,
                label_primary="一本鎖確率 (露出度)",
            )
            self.canvas_cmp_uncon.set_data(
                sequence=fold_res.sequence,
                pairs=fold_res.pairs,
                layout=fold_res.svg_layout,
                unpaired_probs=fold_res.unpaired_probs,
                rois=self.rois,
            )
            self.canvas_cmp_con.clear()

        # 準最適構造・テキスト更新
        for item in self.tree_subopt.get_children():
            self.tree_subopt.delete(item)
        for idx, st in enumerate(fold_res.suboptimal_structures):
            pk_c = sum(1 for bp in st.pairs if bp.level >= 1)
            e_str = f"{st.energy_kcal:.2f}" if st.energy_kcal is not None else "-"
            self.tree_subopt.insert(
                "",
                "end",
                iid=str(idx),
                values=(st.index, e_str, len(st.pairs), pk_c, st.dot_bracket),
            )

        self._render_text_output(fold_res)

    def _render_text_output(self, fold_res: FoldResult) -> None:
        lines = [
            f"配列 ({len(fold_res.sequence)} nt):",
            fold_res.sequence,
            "",
            "拡張 Dot-Bracket ( ()=通常, []/{}=シュードノット ):",
            fold_res.dot_bracket,
        ]
        if fold_res.warnings:
            lines.append("")
            lines.append("注意事項:")
            for w in fold_res.warnings:
                lines.append(f"  - {w}")

        self.text_output.text.configure(state="normal")
        self.text_output.delete("1.0", "end")
        self.text_output.insert("1.0", "\n".join(lines))
        self.text_output.text.configure(state="disabled")

    def _on_select_subopt(self, _event) -> None:
        if not self._last_fold:
            return
        sel = self.tree_subopt.selection()
        if not sel:
            return
        idx = int(sel[0])
        if not (0 <= idx < len(self._last_fold.suboptimal_structures)):
            return
        st = self._last_fold.suboptimal_structures[idx]
        layout = (
            self.engine.render_ct_svg(
                self._last_fold.ct_content,
                sequence=st.sequence,
                pairs=st.pairs,
                unpaired_probs=self._last_fold.unpaired_probs,
                structure_index=st.index,
            )
            if self.engine.is_available()
            else generate_circular_layout(st.sequence, st.pairs, unpaired_probs=self._last_fold.unpaired_probs)
        )
        self.canvas_2d.set_data(
            sequence=st.sequence,
            pairs=st.pairs,
            layout=layout,
            unpaired_probs=self._last_fold.unpaired_probs,
            rois=self.rois,
        )
        self.canvas_arc.set_data(
            sequence=st.sequence,
            pairs=st.pairs,
            rois=self.rois,
        )

    def _on_copy_dot_bracket(self) -> None:
        if not self._last_fold:
            return
        self.clipboard_clear()
        self.clipboard_append(self._last_fold.dot_bracket)
        messagebox.showinfo("コピー完了", "Dot-Bracket 文字列をクリップボードにコピーしました。", parent=self)
