# ==============================================================================
# NucleoStudio - gui/tabs/sequence_utility.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from tkinter import Menu, messagebox
from typing import List

import ttkbootstrap as ttk
from ttkbootstrap.widgets.scrolled import ScrolledText

from core.sequence_utils import clean_sequence, get_complement, transcription, translate_sequence


class SequenceUtilityTab(ttk.Frame):
    """配列ユーティリティタブ画面クラス"""

    def __init__(self, parent):
        super().__init__(parent, padding=10)
        self._init_ui()

    def _init_ui(self):
        """ウィジェットの構築と配置"""
        # 入力グループ
        seq_input_group = ttk.Labelframe(self, text="塩基配列入力 (DNA or RNA)", padding=10)
        seq_input_group.pack(fill="both", expand=True, pady=(0, 10))

        self.text_seq_input = ScrolledText(
            seq_input_group, height=8, font=("Courier New", 10), autohide=True, padding=0
        )
        self.text_seq_input.pack(fill="both", expand=True, pady=5)
        self._bind_context_menu(self.text_seq_input.text)

        # 操作ボタン
        btn_seq_frame = ttk.Frame(self)
        btn_seq_frame.pack(fill="x", pady=5)

        btn_cleanup = ttk.Button(
            btn_seq_frame, text="配列クリーンアップ", command=self._on_seq_cleanup, bootstyle="primary"
        )
        btn_cleanup.pack(side="left", padx=5)

        btn_complement = ttk.Button(
            btn_seq_frame, text="逆相補鎖作成", command=self._on_seq_complement, bootstyle="secondary"
        )
        btn_complement.pack(side="left", padx=5)

        btn_trans = ttk.Button(
            btn_seq_frame, text="DNA → RNA転写", command=self._on_seq_transcription, bootstyle="info"
        )
        btn_trans.pack(side="left", padx=5)

        btn_translate = ttk.Button(
            btn_seq_frame, text="タンパク質翻訳", command=self._on_seq_translation, bootstyle="success"
        )
        btn_translate.pack(side="left", padx=5)

        btn_seq_clear = ttk.Button(
            btn_seq_frame, text="入力クリア", command=self._on_seq_clear, bootstyle="warning"
        )
        btn_seq_clear.pack(side="right", padx=5)

        # 出力グループ
        seq_output_group = ttk.Labelframe(self, text="処理結果", padding=10)
        seq_output_group.pack(fill="both", expand=True, pady=(5, 0))

        self.text_seq_output = ScrolledText(
            seq_output_group, height=8, font=("Courier New", 10), autohide=True, padding=0
        )
        self.text_seq_output.pack(fill="both", expand=True, pady=5)
        self.text_seq_output.text.configure(state="disabled")
        self._bind_context_menu(self.text_seq_output.text)

        # 統計とコピーのコンテナ
        seq_stats_frame = ttk.Frame(seq_output_group)
        seq_stats_frame.pack(fill="x", pady=5)

        self.lbl_seq_stats = ttk.Label(
            seq_stats_frame, text="長さ: 0 bp", font=("Meiryo UI", 9)
        )
        self.lbl_seq_stats.pack(side="left", padx=5)

        self.lbl_seq_warn = ttk.Label(
            seq_stats_frame, text="", font=("Meiryo UI", 9, "bold"), foreground="#dc3545"
        )
        self.lbl_seq_warn.pack(side="left", padx=15)

        btn_copy = ttk.Button(
            seq_stats_frame, text="結果をコピー", command=self._on_copy_seq_output, bootstyle="success-outline"
        )
        btn_copy.pack(side="right", padx=5)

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

    def _write_seq_output(self, text: str, is_error: bool = False):
        """配列ユーティリティの出力エリアにテキストを書き込む"""
        self.text_seq_output.text.configure(state="normal")
        self.text_seq_output.delete("1.0", "end")

        self.text_seq_output.tag_configure("error", foreground="#dc3545", font=("Courier New", 10, "bold"))
        self.text_seq_output.tag_configure("normal", foreground="#212529", font=("Courier New", 10))

        tag = "error" if is_error else "normal"
        self.text_seq_output.insert("end", text, tag)
        self.text_seq_output.text.configure(state="disabled")

    def _check_and_warn_non_standard(self, non_standard: List[str]):
        """非標準塩基が含まれる場合に警告ラベルとポップアップで通知する"""
        if non_standard:
            chars = ", ".join(non_standard)
            warn_msg = f"⚠️ 標準外文字が検出されました: {chars}"
            self.lbl_seq_warn.configure(text=warn_msg)
            messagebox.showwarning(
                "非標準文字の検出",
                f"配列内に標準塩基 (A, T, G, C, U) 以外の文字が検出されました。\n検出文字: {chars}\n\n※このままクリーンアップや処理は継続されます。",
                parent=self
            )
        else:
            self.lbl_seq_warn.configure(text="")

    def _on_seq_cleanup(self):
        """配列のクリーンアップを実行"""
        raw_text = self.text_seq_input.get("1.0", "end-1c")
        if not raw_text.strip():
            messagebox.showerror("エラー", "配列を入力してください。", parent=self)
            return

        cleaned, non_standard = clean_sequence(raw_text)
        self._write_seq_output(cleaned)

        self.lbl_seq_stats.configure(text=f"長さ: {len(cleaned)} bp")
        self._check_and_warn_non_standard(non_standard)

    def _on_seq_transcription(self):
        """DNA -> RNA 転写を実行"""
        raw_text = self.text_seq_input.get("1.0", "end-1c")
        if not raw_text.strip():
            messagebox.showerror("エラー", "配列を入力してください。", parent=self)
            return

        cleaned, non_standard = clean_sequence(raw_text)
        rna = transcription(raw_text)
        self._write_seq_output(rna)

        self.lbl_seq_stats.configure(text=f"長さ: {len(rna)} nt (RNA)")
        self._check_and_warn_non_standard(non_standard)

    def _on_seq_complement(self):
        """塩基配列の逆相補鎖を作成"""
        raw_text = self.text_seq_input.get("1.0", "end-1c")
        if not raw_text.strip():
            messagebox.showerror("エラー", "配列を入力してください。", parent=self)
            return

        cleaned, non_standard = clean_sequence(raw_text)
        complement_seq = get_complement(raw_text)
        self._write_seq_output(complement_seq)

        self.lbl_seq_stats.configure(text=f"長さ: {len(complement_seq)} bp")
        self._check_and_warn_non_standard(non_standard)

    def _on_seq_translation(self):
        """タンパク質翻訳を実行"""
        raw_text = self.text_seq_input.get("1.0", "end-1c")
        if not raw_text.strip():
            messagebox.showerror("エラー", "配列を入力してください。", parent=self)
            return

        cleaned, non_standard = clean_sequence(raw_text)

        try:
            protein = translate_sequence(raw_text)
            self._write_seq_output(protein)
            self.lbl_seq_stats.configure(text=f"アミノ酸長: {len(protein)} aa")
            self._check_and_warn_non_standard(non_standard)
        except ValueError as e:
            self._write_seq_output(str(e), is_error=True)
            self.lbl_seq_stats.configure(text="翻訳失敗")
            self._check_and_warn_non_standard(non_standard)

    def _on_seq_clear(self):
        """配列ユーティリティの入出力をクリア"""
        self.text_seq_input.delete("1.0", "end")
        self.text_seq_output.text.configure(state="normal")
        self.text_seq_output.delete("1.0", "end")
        self.text_seq_output.text.configure(state="disabled")
        self.lbl_seq_stats.configure(text="長さ: 0 bp")
        self.lbl_seq_warn.configure(text="")

    def _on_copy_seq_output(self):
        """処理結果をクリップボードにコピー"""
        out_text = self.text_seq_output.get("1.0", "end-1c")
        if not out_text.strip():
            return

        self.clipboard_clear()
        self.clipboard_append(out_text)
        messagebox.showinfo("コピー完了", "結果をクリップボードにコピーしました。", parent=self)
