# ==============================================================================
# NucleoStudio - gui/tabs/pcr_simulation.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from tkinter import Menu, messagebox

import ttkbootstrap as ttk
from ttkbootstrap.scrolled import ScrolledFrame
from ttkbootstrap.widgets.scrolled import ScrolledText

from core.pcr_simulator import simulate_multi_stage_pcr
from core.pcr_designer import design_pcr_steps
from core.sequence_utils import clean_sequence


class PcrSimulationTab(ttk.Frame):
    """多段階PCR予測タブ画面クラス"""

    def __init__(self, parent):
        super().__init__(parent, padding=10)
        self.pcr_stages = []  # 動的なステージ入力行を保持するリスト
        self.designed_stages = None  # 自動設計されたステージ情報を一時保持
        self._init_ui()

    def _init_ui(self):
        """ウィジェットの構築と配置"""
        # 1. PCR条件設定グループ
        pcr_input_group = ttk.Labelframe(self, text="PCR条件設定", padding=10)
        pcr_input_group.pack(fill="x", expand=False, pady=(0, 10))
        pcr_input_group.columnconfigure(1, weight=1)

        # 初期鋳型DNA
        ttk.Label(pcr_input_group, text="初期鋳型DNA (Sense鎖):").grid(
            row=0, column=0, sticky="nw", pady=5, padx=(0, 5)
        )
        self.text_pcr_template = ScrolledText(
            pcr_input_group, height=4, font=("Courier New", 10), autohide=True, padding=0
        )
        self.text_pcr_template.grid(row=0, column=1, sticky="ew", pady=5)
        self._bind_context_menu(self.text_pcr_template.text)

        # 目的PCR産物
        ttk.Label(pcr_input_group, text="目的の最終PCR産物 (任意):").grid(
            row=1, column=0, sticky="nw", pady=5, padx=(0, 5)
        )
        self.text_pcr_target = ScrolledText(
            pcr_input_group, height=3, font=("Courier New", 10), autohide=True, padding=0
        )
        self.text_pcr_target.grid(row=1, column=1, sticky="ew", pady=5)
        self._bind_context_menu(self.text_pcr_target.text)

        # ------------------ 自動設計アシスタント ------------------
        btn_show_designer = ttk.Button(
            self,
            text="プライマー自動設計アシスタントを起動",
            command=self._on_open_designer_window,
            bootstyle="info-outline",
        )
        btn_show_designer.pack(fill="x", pady=(0, 10))
        # -----------------------------------------------------------------

        # 3. プライマーリスト (ScrolledFrame)
        self.pcr_list_group = ttk.Labelframe(self, text="PCRステージ設定", padding=10)
        self.pcr_list_group.pack(fill="x", expand=False, pady=(0, 5))
        self.pcr_list_group.columnconfigure(1, weight=1)

        ttk.Label(self.pcr_list_group, text="PCRステージ:").grid(
            row=0, column=0, sticky="nw", pady=5, padx=(0, 5)
        )
        
        self.pcr_primers_frame = ScrolledFrame(
            self.pcr_list_group, height=150, autohide=True, padding=5
        )
        self.pcr_primers_frame.grid(row=0, column=1, sticky="nsew", pady=5)

        # ステージ操作用ボタン
        btn_stage_ops = ttk.Frame(self.pcr_list_group)
        btn_stage_ops.grid(row=1, column=1, sticky="w", pady=5)

        btn_add_stage = ttk.Button(
            btn_stage_ops, text="ステージを追加", command=self._on_add_pcr_stage, bootstyle="info-outline"
        )
        btn_add_stage.pack(side="left", padx=5)

        btn_remove_stage = ttk.Button(
            btn_stage_ops, text="最後のステージを削除", command=self._on_remove_pcr_stage, bootstyle="danger-outline"
        )
        btn_remove_stage.pack(side="left", padx=5)

        # 実行・クリアボタンコンテナ
        self.pcr_btn_container = ttk.Frame(self)
        self.pcr_btn_container.pack(fill="x", pady=5)

        btn_pcr_clear = ttk.Button(
            self.pcr_btn_container, text="入力クリア", command=self._on_pcr_clear, bootstyle="warning"
        )
        btn_pcr_clear.pack(side="left", padx=5)

        btn_pcr_run = ttk.Button(
            self.pcr_btn_container, text="シミュレーション実行", command=self._on_run_pcr_sim, bootstyle="success"
        )
        btn_pcr_run.pack(side="right", padx=5)

        # 結果表示エリア
        pcr_result_group = ttk.Labelframe(self, text="シミュレーション結果", padding=10)
        pcr_result_group.pack(fill="both", expand=True, pady=(5, 0))

        self.text_pcr_output = ScrolledText(
            pcr_result_group, height=15, font=("Courier New", 10), autohide=True, padding=0
        )
        self.text_pcr_output.pack(fill="both", expand=True, pady=5)
        self.text_pcr_output.text.configure(state="disabled")
        self._bind_context_menu(self.text_pcr_output.text)

        # デフォルトで最初の1ステージ目を追加しておく
        self._on_add_pcr_stage()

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

    # ------------------ 自動設計アシスタント用メソッド ------------------
    def _on_open_designer_window(self):
        """自動設計アシスタントウィンドウ（別ウィンドウ）を開く"""
        if hasattr(self, "designer_window") and self.designer_window and self.designer_window.winfo_exists():
            self.designer_window.lift()
            return

        self.designer_window = ttk.Toplevel(self)
        self.designer_window.title("プライマー自動設計アシスタント")
        self.designer_window.transient(self.winfo_toplevel())

        # 親ウィンドウの中央に配置
        parent = self.winfo_toplevel()
        parent_x = parent.winfo_x()
        parent_y = parent.winfo_y()
        parent_w = parent.winfo_width()
        parent_h = parent.winfo_height()

        child_w = 620
        child_h = 520
        x = parent_x + (parent_w - child_w) // 2
        y = parent_y + (parent_h - child_h) // 2
        self.designer_window.geometry(f"{child_w}x{child_h}+{x}+{y}")

        # パラメータ入力
        param_frame = ttk.Frame(self.designer_window, padding=10)
        param_frame.pack(fill="x", pady=5)

        ttk.Label(param_frame, text="プライマー最大長:").pack(side="left", padx=5)
        self.entry_max_primer_len = ttk.Entry(param_frame, width=8)
        self.entry_max_primer_len.insert(0, "80")
        self.entry_max_primer_len.pack(side="left", padx=5)

        ttk.Label(param_frame, text="目標Tm値 (℃):").pack(side="left", padx=15)
        self.entry_target_tm = ttk.Entry(param_frame, width=8)
        self.entry_target_tm.insert(0, "60.0")
        self.entry_target_tm.pack(side="left", padx=5)

        btn_run_design = ttk.Button(
            param_frame, text="設計を実行", command=self._on_run_designer, bootstyle="info"
        )
        btn_run_design.pack(side="right", padx=5)

        # 設計結果出力エリア
        self.text_designer_output = ScrolledText(
            self.designer_window, height=12, font=("Courier New", 10), autohide=True, padding=5
        )
        self.text_designer_output.pack(fill="both", expand=True, pady=5, padx=10)
        self.text_designer_output.text.configure(state="disabled")
        self._bind_context_menu(self.text_designer_output.text)

        # 反映ボタン
        self.btn_apply_design = ttk.Button(
            self.designer_window,
            text="設計結果をシミュレーターに入力反映",
            command=self._on_apply_designed_stages,
            bootstyle="success-outline",
            state="disabled"
        )
        self.btn_apply_design.pack(fill="x", pady=10, padx=10)

    def _on_run_designer(self):
        """自動プライマー設計を実行"""
        template = self.text_pcr_template.get("1.0", "end-1c").strip()
        target = self.text_pcr_target.get("1.0", "end-1c").strip()

        if not template or not target:
            messagebox.showerror(
                "入力エラー",
                "自動設計を行うには、「初期鋳型DNA」と「目的の最終PCR産物」の両方を入力してください。",
                parent=self
            )
            return

        try:
            max_primer_len = int(self.entry_max_primer_len.get())
            target_tm = float(self.entry_target_tm.get())
        except ValueError:
            messagebox.showerror(
                "入力エラー",
                "パラメータ（最大長、目標Tm）には数値を入力してください。",
                parent=self
            )
            return

        # コア設計ロジックの呼び出し
        res = design_pcr_steps(
            template, target, max_intermediate_primer_len=max_primer_len, target_tm=target_tm
        )

        self.text_designer_output.text.configure(state="normal")
        self.text_designer_output.delete("1.0", "end")

        if not res["success"]:
            self.text_designer_output.insert("end", f"❌ 設計失敗:\n{res['error']}")
            self.text_designer_output.text.configure(state="disabled")
            self.btn_apply_design.configure(state="disabled")
            self.designed_stages = None
            return

        # 成功時：結果を画面に出力
        self.text_designer_output.tag_configure("bold_tag", font=("Courier New", 10, "bold"))
        self.text_designer_output.tag_configure("ok_tag", foreground="#28a745", font=("Courier New", 10, "bold"))
        
        self.text_designer_output.insert("end", f"✅ 設計成功！ 推奨ステージ数: {len(res['stages'])}\n", "ok_tag")
        self.text_designer_output.insert("end", f"共通コアアニーリング領域長: {res['core_len']} bp\n")
        self.text_designer_output.insert("end", f"追加が必要な配列長: 左側 5'端 {res['left_overhang_len']} bp | 右側 3'端 {res['right_overhang_len']} bp\n\n")

        for stage in res["stages"]:
            self.text_designer_output.insert("end", f"--- Stage {stage['stage']} ({stage['type']}) ---\n", "bold_tag")
            self.text_designer_output.insert("end", f"  Fwd ({stage['fwd_len']}mer, Tm={stage['fwd_tm']:.1f}℃): {stage['fwd_primer']}\n")
            self.text_designer_output.insert("end", f"  Rev ({stage['rev_len']}mer, Tm={stage['rev_tm']:.1f}℃): {stage['rev_primer']}\n")
            self.text_designer_output.insert("end", f"  説明: {stage['description']}\n\n")

        self.text_designer_output.text.configure(state="disabled")
        self.btn_apply_design.configure(state="normal")  # 反映ボタンの有効化
        self.designed_stages = res["stages"]

    def _on_apply_designed_stages(self):
        """自動設計されたプライマー配列をシミュレータに反映適用する"""
        if not self.designed_stages:
            return

        if messagebox.askyesno(
            "シミュレーターへの反映",
            "現在シミュレーターに入力されているステージ設定をクリアし、自動設計されたプライマーを適用しますか？",
            parent=self
        ):
            # 既存ステージをすべてクリア
            while len(self.pcr_stages) > 0:
                last_stage = self.pcr_stages.pop()
                last_stage["frame"].destroy()

            # 設計されたステージ数に合わせてエントリー行を追加・自動入力
            for stage in self.designed_stages:
                self._on_add_pcr_stage()
                last_stage_ui = self.pcr_stages[-1]
                
                last_stage_ui["entry_fwd"].insert(0, stage["fwd_primer"])
                last_stage_ui["entry_rev"].insert(0, stage["rev_primer"])

            messagebox.showinfo(
                "反映完了",
                f"自動設計された {len(self.designed_stages)} ステージのプライマー配列をシミュレーターに入力しました。\n「シミュレーション実行」を押して結果を確認してください。",
                parent=self
            )
    # -----------------------------------------------------------------

    def _on_add_pcr_stage(self):
        """新しいPCRステージ入力行を追加する"""
        stage_idx = len(self.pcr_stages) + 1

        row_frame = ttk.Frame(self.pcr_primers_frame)
        row_frame.pack(fill="x", pady=2)

        lbl_num = ttk.Label(row_frame, text=f"Stage {stage_idx}:", font=("Meiryo UI", 9, "bold"), width=8)
        lbl_num.pack(side="left", padx=2)

        lbl_fwd = ttk.Label(row_frame, text="Fwd:")
        lbl_fwd.pack(side="left", padx=2)
        entry_fwd = ttk.Entry(row_frame, width=25, font=("Courier New", 9))
        entry_fwd.pack(side="left", padx=2, fill="x", expand=True)
        self._bind_context_menu(entry_fwd)

        lbl_rev = ttk.Label(row_frame, text="Rev:")
        lbl_rev.pack(side="left", padx=2)
        entry_rev = ttk.Entry(row_frame, width=25, font=("Courier New", 9))
        entry_rev.pack(side="left", padx=2, fill="x", expand=True)
        self._bind_context_menu(entry_rev)

        self.pcr_stages.append({
            "frame": row_frame,
            "lbl_num": lbl_num,
            "entry_fwd": entry_fwd,
            "entry_rev": entry_rev
        })

        self.pcr_primers_frame.update_idletasks()

    def _on_remove_pcr_stage(self):
        """最後のPCRステージ入力行を削除する（最低1ステージは維持）"""
        if len(self.pcr_stages) <= 1:
            return

        last_stage = self.pcr_stages.pop()
        last_stage["frame"].destroy()

        self.pcr_primers_frame.update_idletasks()

    def _on_pcr_clear(self):
        """多段階PCRタブの入出力をクリア"""
        if messagebox.askyesno("確認", "多段階PCRの入力内容をすべて消去しますか？", parent=self):
            self.text_pcr_template.delete("1.0", "end")
            self.text_pcr_target.delete("1.0", "end")

            while len(self.pcr_stages) > 1:
                self._on_remove_pcr_stage()

            self.pcr_stages[0]["entry_fwd"].delete(0, "end")
            self.pcr_stages[0]["entry_rev"].delete(0, "end")

            self.text_pcr_output.text.configure(state="normal")
            self.text_pcr_output.delete("1.0", "end")
            self.text_pcr_output.text.configure(state="disabled")

    def _on_run_pcr_sim(self):
        """多段階PCRシミュレーションの実行"""
        template = self.text_pcr_template.get("1.0", "end-1c").strip()
        target = self.text_pcr_target.get("1.0", "end-1c").strip()

        if not template:
            messagebox.showerror("入力エラー", "初期鋳型DNAを入力してください。", parent=self)
            return

        primers_list = []
        for i, stage in enumerate(self.pcr_stages, 1):
            fwd = stage["entry_fwd"].get().strip()
            rev = stage["entry_rev"].get().strip()

            if not fwd or not rev:
                messagebox.showerror("入力エラー", f"Stage {i} のプライマーが入力されていません。", parent=self)
                return
            primers_list.append((fwd, rev))

        results = simulate_multi_stage_pcr(template, primers_list)

        self.text_pcr_output.text.configure(state="normal")
        self.text_pcr_output.delete("1.0", "end")

        self.text_pcr_output.tag_configure("info_tag", foreground="#17a2b8", font=("Consolas", 10, "bold"))
        self.text_pcr_output.tag_configure("ok_tag", foreground="#28a745", font=("Consolas", 10, "bold"))
        self.text_pcr_output.tag_configure("ng_tag", foreground="#dc3545", font=("Consolas", 10, "bold"))
        self.text_pcr_output.tag_configure("title_tag", font=("Meiryo UI", 10, "bold"))
        self.text_pcr_output.tag_configure("seq_tag", font=("Courier New", 9))

        self.text_pcr_output.insert("end", "--- PCR Simulation Start (Extension-Aware) ---\n\n", "info_tag")

        last_product = None
        pcr_failed = False

        for res in results:
            stage_num = res["stage"]
            self.text_pcr_output.insert("end", f"Running PCR Stage {stage_num}...\n", "title_tag")

            if res["success"]:
                self.text_pcr_output.insert("end", "  [ OK ] ", "ok_tag")
                self.text_pcr_output.insert("end", f"Fwd アニーリング位置: {res['fwd_start']} (マッチ長: {res['fwd_anneal_len']} bp)\n")
                self.text_pcr_output.insert("end", "         Rev アニーリング位置: ")
                self.text_pcr_output.insert("end", f"{res['rev_start']} (マッチ長: {res['rev_anneal_len']} bp)\n")

                prod = res["product"]
                self.text_pcr_output.insert("end", f"  Stage {stage_num} Product (Len: {len(prod)} bp):\n")
                self.text_pcr_output.insert("end", f"  Seq: {prod}\n", "seq_tag")
                self.text_pcr_output.insert("end", "-" * 40 + "\n\n")
                last_product = prod
            else:
                self.text_pcr_output.insert("end", "  [ NG ] ", "ng_tag")
                self.text_pcr_output.insert("end", f"{res['error_message']}\n")
                self.text_pcr_output.insert("end", f"\n[Result] PCR Failed at Stage {stage_num}\n", "ng_tag")
                pcr_failed = True
                break

        if not pcr_failed and last_product:
            self.text_pcr_output.insert("end", "\n--- Final Verification ---\n", "title_tag")

            if target:
                target_clean, _ = clean_sequence(target)
                if last_product.upper() == target_clean.upper():
                    self.text_pcr_output.insert("end", "✅ 成功: 最終PCR産物は目的の配列と完全に一致しました。\n", "ok_tag")
                else:
                    self.text_pcr_output.insert("end", "❌ 失敗: 最終PCR産物は目的の配列と一致しませんでした。\n", "ng_tag")
                    self.text_pcr_output.insert("end", f"  得られた配列長: {len(last_product)} bp\n")
                    self.text_pcr_output.insert("end", f"  目的の配列長  : {len(target_clean)} bp\n")
            else:
                self.text_pcr_output.insert("end", "✅ シミュレーション完了: すべてのステージが成功しました。\n", "ok_tag")
                self.text_pcr_output.insert("end", f"  最終産物長: {len(last_product)} bp\n")

        self.text_pcr_output.text.configure(state="disabled")
