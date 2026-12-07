# ==============================================================================
# NucleoStudio - gui/app.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox

import ttkbootstrap as ttk

from core import __version__
from core.config import (
    CORE_TOOLS,
    OPTIONAL_TOOLS,
    detect_rnastructure,
    load_config,
    save_config,
)
from core.structure import RNAstructureEngine
from gui.tabs import (
    PcrSimulationTab,
    PrimerValidationTab,
    RnaStructureTab,
    SequenceUtilityTab,
)
from utils import resource_path


class NucleoStudioGUI(ttk.Window):
    """NucleoStudioのメインウィンドウクラス"""

    def __init__(self):
        super().__init__(
            themename="litera",
            title=f"NucleoStudio v{__version__}",
            iconphoto=resource_path("icon.png"),
        )
        self.geometry("1180x860")
        self.minsize(920, 700)

        self.app_config = load_config()
        self.rnastructure_engine = RNAstructureEngine(
            configured_dir=self.app_config.rnastructure_exe_dir
        )

        self._init_menu()
        self._init_ui()

    def _init_menu(self) -> None:
        """メインメニューバーの構築"""
        menubar = tk.Menu(self)
        settings_menu = tk.Menu(menubar, tearoff=0)
        settings_menu.add_command(
            label="外部ツール設定 (RNAstructure)...",
            command=self.open_external_tools_dialog,
        )
        menubar.add_cascade(label="設定", menu=settings_menu)
        self.configure(menu=menubar)

    def _init_ui(self):
        """全体のコンテナとタブ（Notebook）の構築"""
        main_container = ttk.Frame(self, padding=12)
        main_container.pack(fill="both", expand=True)

        notebook = ttk.Notebook(main_container)
        notebook.pack(fill="both", expand=True)

        self.tab_primer_check = PrimerValidationTab(
            notebook,
            config=self.app_config,
            rnastructure_engine=self.rnastructure_engine,
        )
        self.tab_seq_util = SequenceUtilityTab(notebook)
        self.tab_pcr_sim = PcrSimulationTab(notebook)
        self.tab_rna_struct = RnaStructureTab(
            notebook,
            config=self.app_config,
            rnastructure_engine=self.rnastructure_engine,
            on_open_settings=self.open_external_tools_dialog,
        )

        notebook.add(self.tab_primer_check, text="プライマー検証")
        notebook.add(self.tab_seq_util, text="配列ユーティリティ")
        notebook.add(self.tab_pcr_sim, text="PCRシミュレーション")
        notebook.add(self.tab_rna_struct, text="RNA・リボスイッチ解析")

    def open_external_tools_dialog(self) -> None:
        """RNAstructure のパス設定・検出確認ダイアログを開く"""
        dialog = ttk.Toplevel(self)
        dialog.title("外部ツール設定 (RNAstructure)")
        dialog.resizable(False, False)
        dialog.transient(self)
        dialog.grab_set()

        w, h = 640, 420
        x = self.winfo_x() + max(0, (self.winfo_width() - w) // 2)
        y = self.winfo_y() + max(0, (self.winfo_height() - h) // 2)
        dialog.geometry(f"{w}x{h}+{x}+{y}")

        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)

        ttk.Label(
            frame,
            text="RNAstructure インストールフォルダ (または exe フォルダ):",
            font=("Meiryo UI", 10, "bold"),
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))

        var_dir = ttk.StringVar(value=self.app_config.rnastructure_exe_dir)
        entry_dir = ttk.Entry(frame, textvariable=var_dir)
        entry_dir.grid(row=1, column=0, columnspan=2, sticky="ew", padx=(0, 6))

        def browse_dir():
            chosen = filedialog.askdirectory(
                parent=dialog,
                title="RNAstructure フォルダ（または exe フォルダ）を選択",
            )
            if chosen:
                var_dir.set(chosen)
                refresh_status()

        ttk.Button(frame, text="参照...", command=browse_dir, bootstyle="secondary-outline").grid(
            row=1, column=2, sticky="e"
        )

        var_status_head = ttk.StringVar(value="")
        lbl_status = ttk.Label(frame, textvariable=var_status_head, font=("Meiryo UI", 10, "bold"))
        lbl_status.grid(row=2, column=0, columnspan=3, sticky="w", pady=(12, 4))

        txt_detail = tk.Text(frame, height=11, font=("Consolas", 9), wrap="word")
        txt_detail.grid(row=3, column=0, columnspan=3, sticky="nsew", pady=(0, 10))
        frame.rowconfigure(3, weight=1)

        def refresh_status():
            st = detect_rnastructure(var_dir.get())
            if st.available:
                var_status_head.set("状態: 利用可能")
                lbl_status.configure(bootstyle="success")
            else:
                var_status_head.set("状態: 未検出 / 一部不足")
                lbl_status.configure(bootstyle="warning")

            lines = [
                f"メッセージ: {st.message}",
                f"exe フォルダ: {st.exe_dir or '(未検出)'}",
                f"data_tables: {st.data_tables_dir or '(未検出)'}",
                "",
                "必須ツール: "
                + ", ".join(
                    f"{t}({'OK' if t in st.found_tools else 'NG'})" for t in CORE_TOOLS
                ),
                "拡張ツール: "
                + ", ".join(
                    f"{t}({'OK' if t in st.found_tools else 'なし'})" for t in OPTIONAL_TOOLS
                ),
                "",
                "入手先: Mathews Lab RNAstructure (https://rna.urmc.rochester.edu/RNAstructure.html)",
                "※ ダウンロード・展開後、RNAstructure フォルダまたは内部の exe フォルダを指定してください。",
            ]
            txt_detail.configure(state="normal")
            txt_detail.delete("1.0", "end")
            txt_detail.insert("1.0", "\n".join(lines))
            txt_detail.configure(state="disabled")

        btn_row = ttk.Frame(frame)
        btn_row.grid(row=4, column=0, columnspan=3, sticky="e")

        def reset_auto():
            var_dir.set("")
            refresh_status()

        def save_and_apply():
            self.app_config.rnastructure_exe_dir = var_dir.get().strip()
            save_config(self.app_config)
            self.rnastructure_engine.reload(self.app_config.rnastructure_exe_dir)
            self.tab_primer_check.set_engine(self.app_config, self.rnastructure_engine)
            self.tab_rna_struct.set_engine(self.app_config, self.rnastructure_engine)
            if not self.rnastructure_engine.is_available():
                messagebox.showwarning(
                    "確認",
                    "設定を保存しましたが、RNAstructure がまだ検出できません。\nパスをご確認ください。",
                    parent=dialog,
                )
            dialog.destroy()

        ttk.Button(btn_row, text="自動検出に戻す", command=reset_auto, bootstyle="warning-outline").pack(side="left", padx=4)
        ttk.Button(btn_row, text="再チェック", command=refresh_status, bootstyle="info-outline").pack(side="left", padx=4)
        ttk.Button(btn_row, text="保存して適用", command=save_and_apply, bootstyle="success").pack(side="left", padx=4)

        refresh_status()
