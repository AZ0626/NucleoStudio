# ==============================================================================
# NucleoStudio - gui/widgets/structure_canvas.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# - Pillow: HPND License
# ==============================================================================

from __future__ import annotations

import math
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Dict, List, Optional, Tuple

import ttkbootstrap as ttk
from PIL import Image, ImageDraw, ImageFont

from core.structure.ct_parser import generate_circular_layout
from core.structure.models import BasePair, RegionOfInterest, SvgLayoutData

BASE_COLORS: Dict[str, str] = {
    "A": "#16a34a",
    "U": "#dc2626",
    "T": "#dc2626",
    "G": "#d97706",
    "C": "#2563eb",
    "N": "#64748b",
}


def _prob_to_color(unpaired_prob: float) -> str:
    """一本鎖確率 (0.0=対合/青 〜 1.0=露出/赤オレンジ) を HEX カラーに変換する"""
    p = max(0.0, min(1.0, unpaired_prob))
    if p < 0.5:
        t = p / 0.5
        r = int(59 + (234 - 59) * t)
        g = int(130 + (179 - 130) * t)
        b = int(246 + (8 - 246) * t)
    else:
        t = (p - 0.5) / 0.5
        r = int(234 + (220 - 234) * t)
        g = int(179 + (38 - 179) * t)
        b = int(8 + (38 - 8) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


def _heatmap_color(prob: float) -> str:
    """塩基対確率 (0.0〜1.0) を白〜濃紺〜赤のヒートマップ色へ変換"""
    p = max(0.0, min(1.0, prob))
    if p < 0.5:
        t = p / 0.5
        r = int(226 + (37 - 226) * t)
        g = int(232 + (99 - 232) * t)
        b = int(240 + (235 - 240) * t)
    else:
        t = (p - 0.5) / 0.5
        r = int(37 + (220 - 37) * t)
        g = int(99 + (38 - 99) * t)
        b = int(235 + (38 - 235) * t)
    return f"#{r:02x}{g:02x}{b:02x}"


class Structure2DCanvas(ttk.Frame):
    """2D 二次構造のインタラクティブ Canvas ビューア（ズーム・パン・ホバー・SVG/PNG保存対応）"""

    def __init__(self, parent, compact: bool = False):
        super().__init__(parent)
        self.compact = compact
        self.layout: Optional[SvgLayoutData] = None
        self.sequence: str = ""
        self.pairs: List[BasePair] = []
        self.unpaired_probs: List[float] = []
        self.rois: List[RegionOfInterest] = []
        self.strand_break: Optional[int] = None

        self._pair_map: Dict[int, BasePair] = {}
        self._pk_indices: set[int] = set()
        self._roi_map: Dict[int, List[RegionOfInterest]] = {}

        self._scale = 1.0
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._drag_last: Optional[Tuple[int, int]] = None
        self._hover_idx: Optional[int] = None

        self.var_color_mode = ttk.StringVar(value="露出度(一本鎖確率)")
        self._build_ui()

    def _build_ui(self) -> None:
        toolbar = ttk.Frame(self, padding=(4, 4))
        toolbar.pack(fill="x")

        ttk.Button(toolbar, text="拡大", width=5, command=lambda: self._zoom_by(1.2), bootstyle="secondary-outline").pack(side="left", padx=2)
        ttk.Button(toolbar, text="縮小", width=5, command=lambda: self._zoom_by(1 / 1.2), bootstyle="secondary-outline").pack(side="left", padx=2)
        ttk.Button(toolbar, text="全体表示", width=8, command=self.fit_view, bootstyle="secondary-outline").pack(side="left", padx=2)

        if not self.compact:
            ttk.Label(toolbar, text="色分け:").pack(side="left", padx=(10, 4))
            combo = ttk.Combobox(
                toolbar,
                textvariable=self.var_color_mode,
                values=["露出度(一本鎖確率)", "塩基種", "シュードノット強調"],
                state="readonly",
                width=20,
            )
            combo.pack(side="left", padx=2)
            combo.bind("<<ComboboxSelected>>", lambda _e: self.redraw())

        ttk.Button(toolbar, text="PNG保存", width=8, command=self._on_save_png, bootstyle="info-outline").pack(side="right", padx=2)
        ttk.Button(toolbar, text="SVG保存", width=8, command=self._on_save_svg, bootstyle="info-outline").pack(side="right", padx=2)

        self.canvas = tk.Canvas(self, bg="#ffffff", highlightthickness=1, highlightbackground="#dee2e6")
        self.canvas.pack(fill="both", expand=True)

        self.status_var = ttk.StringVar(value="ホイールで拡大縮小、ドラッグで移動、塩基にカーソルを合わせると詳細を表示します")
        ttk.Label(self, textvariable=self.status_var, font=("Meiryo UI", 9), bootstyle="secondary").pack(
            fill="x", padx=6, pady=(2, 4)
        )

        self.canvas.bind("<MouseWheel>", self._on_mouse_wheel)
        self.canvas.bind("<ButtonPress-1>", self._on_drag_start)
        self.canvas.bind("<B1-Motion>", self._on_drag_move)
        self.canvas.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag_last", None))
        self.canvas.bind("<Motion>", self._on_hover)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Configure>", self._on_resize)

    def set_data(
        self,
        sequence: str,
        pairs: List[BasePair],
        layout: Optional[SvgLayoutData] = None,
        unpaired_probs: Optional[List[float]] = None,
        rois: Optional[List[RegionOfInterest]] = None,
        strand_break: Optional[int] = None,
    ) -> None:
        self.sequence = sequence or ""
        self.pairs = pairs or []
        self.unpaired_probs = unpaired_probs or []
        self.rois = rois or []
        self.strand_break = strand_break

        self.layout = (
            layout
            if layout is not None and layout.nucleotides
            else generate_circular_layout(
                self.sequence,
                self.pairs,
                unpaired_probs=self.unpaired_probs,
                strand_break=self.strand_break,
            )
        )

        self._pair_map.clear()
        self._pk_indices.clear()
        for bp in self.pairs:
            self._pair_map[bp.i] = bp
            self._pair_map[bp.j] = bp
            if bp.level >= 1:
                self._pk_indices.add(bp.i)
                self._pk_indices.add(bp.j)

        self._roi_map.clear()
        for roi in self.rois:
            for pos in range(max(1, roi.start), roi.end + 1):
                self._roi_map.setdefault(pos, []).append(roi)

        self._hover_idx = None
        self.fit_view()

    def clear(self) -> None:
        self.sequence = ""
        self.pairs = []
        self.layout = None
        self.canvas.delete("all")
        self.status_var.set("表示する構造データがありません")

    def fit_view(self) -> None:
        if not self.layout or not self.layout.nucleotides:
            self.canvas.delete("all")
            return
        cw = max(200, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())

        xs = [n.x for n in self.layout.nucleotides]
        ys = [n.y for n in self.layout.nucleotides]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_x = max(40.0, max_x - min_x)
        span_y = max(40.0, max_y - min_y)

        pad = 45.0
        self._scale = min((cw - pad * 2) / span_x, (ch - pad * 2) / span_y)
        self._scale = max(0.15, min(6.0, self._scale))

        world_cx = (min_x + max_x) / 2.0
        world_cy = (min_y + max_y) / 2.0
        self._offset_x = cw / 2.0 - world_cx * self._scale
        self._offset_y = ch / 2.0 - world_cy * self._scale
        self.redraw()

    def _zoom_by(self, factor: float, cx: Optional[float] = None, cy: Optional[float] = None) -> None:
        if not self.layout or not self.layout.nucleotides:
            return
        if cx is None:
            cx = max(100, self.canvas.winfo_width()) / 2.0
        if cy is None:
            cy = max(100, self.canvas.winfo_height()) / 2.0

        new_scale = max(0.15, min(10.0, self._scale * factor))
        ratio = new_scale / self._scale
        self._offset_x = cx - (cx - self._offset_x) * ratio
        self._offset_y = cy - (cy - self._offset_y) * ratio
        self._scale = new_scale
        self.redraw()

    def _on_mouse_wheel(self, event) -> None:
        factor = 1.15 if event.delta > 0 else (1.0 / 1.15)
        self._zoom_by(factor, cx=float(event.x), cy=float(event.y))

    def _on_drag_start(self, event) -> None:
        self._drag_last = (event.x, event.y)

    def _on_drag_move(self, event) -> None:
        if self._drag_last is None:
            return
        dx = event.x - self._drag_last[0]
        dy = event.y - self._drag_last[1]
        self._offset_x += dx
        self._offset_y += dy
        self._drag_last = (event.x, event.y)
        self.redraw()

    def _on_resize(self, _event) -> None:
        if self.layout and self.layout.nucleotides:
            self.redraw()

    def _world_to_canvas(self, wx: float, wy: float) -> Tuple[float, float]:
        return wx * self._scale + self._offset_x, wy * self._scale + self._offset_y

    def _node_fill_color(self, idx: int, base: str) -> str:
        mode = self.var_color_mode.get()
        if mode == "塩基種":
            return BASE_COLORS.get(base.upper(), "#475569")
        if mode == "シュードノット強調":
            if idx in self._pk_indices:
                return "#dc2626"
            if idx in self._pair_map:
                return "#2563eb"
            return "#94a3b8"
        # デフォルト: 露出度 (一本鎖確率)
        if self.unpaired_probs and 1 <= idx <= len(self.unpaired_probs):
            return _prob_to_color(self.unpaired_probs[idx - 1])
        if idx in self._pk_indices:
            return "#dc2626"
        return "#2563eb" if idx in self._pair_map else "#f59e0b"

    def redraw(self) -> None:
        self.canvas.delete("all")
        if not self.layout or not self.layout.nucleotides:
            return

        # 1. 骨格線と塩基対線を描画
        for ln in self.layout.lines:
            x1, y1 = self._world_to_canvas(ln.x1, ln.y1)
            x2, y2 = self._world_to_canvas(ln.x2, ln.y2)
            w = max(1.0, ln.width * min(1.8, max(0.7, self._scale)))
            dash = () if ln.is_pair else ()
            self.canvas.create_line(x1, y1, x2, y2, fill=ln.color, width=w, dash=dash)

        # 2. 塩基ノードを描画
        node_r = max(3.5, min(14.0, 8.5 * self._scale))
        font_sz = int(max(6, min(12, 8 * self._scale)))
        show_text = node_r >= 6.0

        for nuc in self.layout.nucleotides:
            cx, cy = self._world_to_canvas(nuc.x, nuc.y)

            # ROI ハイライトリング
            roi_list = self._roi_map.get(nuc.index)
            if roi_list:
                ring_r = node_r + 3.2
                self.canvas.create_oval(
                    cx - ring_r,
                    cy - ring_r,
                    cx + ring_r,
                    cy + ring_r,
                    outline=roi_list[0].color,
                    width=2.5,
                )

            fill = self._node_fill_color(nuc.index, nuc.base)
            outline = "#111827" if self._hover_idx == nuc.index else "#ffffff"
            outline_w = 2.4 if self._hover_idx == nuc.index else 1.0
            self.canvas.create_oval(
                cx - node_r,
                cy - node_r,
                cx + node_r,
                cy + node_r,
                fill=fill,
                outline=outline,
                width=outline_w,
            )
            if show_text:
                self.canvas.create_text(
                    cx,
                    cy,
                    text=nuc.base,
                    fill="#ffffff",
                    font=("Consolas", font_sz, "bold"),
                )

            # 5' 端 / 3' 端 / 鎖区切り / 10nt 目盛りラベル
            if nuc.index == 1:
                self.canvas.create_text(cx, cy - node_r - 10, text="5'", fill="#0f172a", font=("Meiryo UI", 9, "bold"))
            elif nuc.index == len(self.layout.nucleotides):
                self.canvas.create_text(cx, cy - node_r - 10, text="3'", fill="#0f172a", font=("Meiryo UI", 9, "bold"))
            elif self.strand_break and nuc.index == self.strand_break:
                self.canvas.create_text(cx, cy - node_r - 10, text="3'(鎖1)", fill="#475569", font=("Meiryo UI", 8))
            elif self.strand_break and nuc.index == self.strand_break + 1:
                self.canvas.create_text(cx, cy - node_r - 10, text="5'(鎖2)", fill="#475569", font=("Meiryo UI", 8))
            elif nuc.index % 20 == 0 and self._scale >= 0.75:
                self.canvas.create_text(cx, cy - node_r - 8, text=str(nuc.index), fill="#64748b", font=("Consolas", 8))

        # 3. 左上に凡例を描画
        self._draw_legend()

    def _draw_legend(self) -> None:
        items: List[Tuple[str, str]] = [
            ("#1d4ed8", "通常塩基対 ( )"),
            ("#e63946", "シュードノット交差対 [ ]"),
        ]
        if self.var_color_mode.get() == "露出度(一本鎖確率)" and self.unpaired_probs:
            items.append(("#dc2626", "高露出 (一本鎖確率 高)"))
            items.append(("#3b82f6", "対合 (一本鎖確率 低)"))
        for roi in self.rois[:4]:
            items.append((roi.color, f"ROI: {roi.name} ({roi.start}-{roi.end})"))

        y = 12
        for color, label in items:
            self.canvas.create_rectangle(10, y - 5, 22, y + 5, fill=color, outline="#334155")
            self.canvas.create_text(28, y, text=label, anchor="w", fill="#334155", font=("Meiryo UI", 8))
            y += 16

    def _on_hover(self, event) -> None:
        if not self.layout or not self.layout.nucleotides:
            return
        hit_r = max(8.0, 12.0 * self._scale)
        best_idx: Optional[int] = None
        best_dist = hit_r * hit_r

        for nuc in self.layout.nucleotides:
            cx, cy = self._world_to_canvas(nuc.x, nuc.y)
            d2 = (cx - event.x) ** 2 + (cy - event.y) ** 2
            if d2 <= best_dist:
                best_dist = d2
                best_idx = nuc.index

        if best_idx != self._hover_idx:
            self._hover_idx = best_idx
            self.redraw()

        if best_idx is not None:
            nuc = self.layout.nucleotides[best_idx - 1]
            bp = self._pair_map.get(best_idx)
            if bp:
                partner = bp.j if bp.i == best_idx else bp.i
                pk_tag = " [シュードノット]" if bp.level >= 1 else ""
                pair_info = f"対合: {partner}番目{pk_tag}"
            else:
                pair_info = "非対合 (一本鎖)"

            prob_info = ""
            if self.unpaired_probs and 1 <= best_idx <= len(self.unpaired_probs):
                prob_info = f" | 一本鎖確率: {self.unpaired_probs[best_idx - 1] * 100:.1f}%"

            roi_info = ""
            roi_list = self._roi_map.get(best_idx)
            if roi_list:
                roi_info = " | ROI: " + ", ".join(r.name for r in roi_list)

            self.status_var.set(f"位置 {best_idx} ({nuc.base}) | {pair_info}{prob_info}{roi_info}")

    def _on_leave(self, _event) -> None:
        if self._hover_idx is not None:
            self._hover_idx = None
            self.redraw()

    def build_svg_string(self) -> str:
        """現在のレイアウトをクリーンな SVG 文字列として生成（原本 SVG があればそれを優先）"""
        if self.layout and self.layout.raw_svg.strip():
            return self.layout.raw_svg
        if not self.layout or not self.layout.nucleotides:
            return ""

        w = int(math.ceil(self.layout.width))
        h = int(math.ceil(self.layout.height))
        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
            '<rect width="100%" height="100%" fill="#ffffff"/>',
        ]
        for ln in self.layout.lines:
            parts.append(
                f'<line x1="{ln.x1:.2f}" y1="{ln.y1:.2f}" x2="{ln.x2:.2f}" y2="{ln.y2:.2f}" '
                f'stroke="{ln.color}" stroke-width="{ln.width:.2f}"/>'
            )
        for nuc in self.layout.nucleotides:
            fill = self._node_fill_color(nuc.index, nuc.base)
            parts.append(f'<circle cx="{nuc.x:.2f}" cy="{nuc.y:.2f}" r="8" fill="{fill}"/>')
            parts.append(
                f'<text x="{nuc.x:.2f}" y="{nuc.y + 3.5:.2f}" text-anchor="middle" '
                f'font-family="Consolas, monospace" font-size="10" font-weight="bold" fill="#ffffff">{nuc.base}</text>'
            )
        parts.append("</svg>")
        return "\n".join(parts)

    def _on_save_svg(self) -> None:
        if not self.layout or not self.layout.nucleotides:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".svg",
            filetypes=[("SVG ファイル", "*.svg")],
            title="2D 構造を SVG として保存",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.build_svg_string())
            messagebox.showinfo("保存完了", f"SVG を保存しました:\n{path}", parent=self)
        except Exception as exc:
            messagebox.showerror("保存エラー", f"SVG 保存に失敗しました: {exc}", parent=self)

    def _on_save_png(self) -> None:
        if not self.layout or not self.layout.nucleotides:
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            defaultextension=".png",
            filetypes=[("PNG 画像", "*.png")],
            title="2D 構造を PNG として保存",
        )
        if not path:
            return
        try:
            scale = 2.0
            w = max(400, int(math.ceil(self.layout.width * scale)))
            h = max(400, int(math.ceil(self.layout.height * scale)))
            img = Image.new("RGB", (w, h), "#ffffff")
            draw = ImageDraw.Draw(img)
            font = ImageFont.load_default()

            for ln in self.layout.lines:
                draw.line(
                    [(ln.x1 * scale, ln.y1 * scale), (ln.x2 * scale, ln.y2 * scale)],
                    fill=ln.color,
                    width=max(1, int(ln.width * scale)),
                )

            r = 8.5 * scale
            for nuc in self.layout.nucleotides:
                cx, cy = nuc.x * scale, nuc.y * scale
                roi_list = self._roi_map.get(nuc.index)
                if roi_list:
                    rr = r + 3.5 * scale
                    draw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=roi_list[0].color, width=3)
                fill = self._node_fill_color(nuc.index, nuc.base)
                draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline="#ffffff", width=1)
                draw.text((cx - 3 * scale, cy - 5 * scale), nuc.base, fill="#ffffff", font=font)

            img.save(path, format="PNG")
            messagebox.showinfo("保存完了", f"PNG を保存しました:\n{path}", parent=self)
        except Exception as exc:
            messagebox.showerror("保存エラー", f"PNG 保存に失敗しました: {exc}", parent=self)


class ArcDiagramCanvas(ttk.Frame):
    """配列を横一列に並べ、通常ペア (青) とシュードノット交差ペア (赤) を円弧表示する Canvas"""

    def __init__(self, parent):
        super().__init__(parent)
        self.sequence: str = ""
        self.pairs: List[BasePair] = []
        self.rois: List[RegionOfInterest] = []
        self.strand_break: Optional[int] = None
        self._hover_idx: Optional[int] = None
        self._pair_map: Dict[int, BasePair] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        self.canvas = tk.Canvas(self, bg="#ffffff", highlightthickness=1, highlightbackground="#dee2e6")
        self.canvas.pack(fill="both", expand=True)
        self.status_var = ttk.StringVar(value="青線: 通常塩基対 / 赤太線: シュードノット交差塩基対")
        ttk.Label(self, textvariable=self.status_var, font=("Meiryo UI", 9), bootstyle="secondary").pack(
            fill="x", padx=6, pady=(2, 4)
        )
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<Motion>", self._on_hover)

    def set_data(
        self,
        sequence: str,
        pairs: List[BasePair],
        rois: Optional[List[RegionOfInterest]] = None,
        strand_break: Optional[int] = None,
    ) -> None:
        self.sequence = sequence or ""
        self.pairs = pairs or []
        self.rois = rois or []
        self.strand_break = strand_break
        self._pair_map = {}
        for bp in self.pairs:
            self._pair_map[bp.i] = bp
            self._pair_map[bp.j] = bp
        self._hover_idx = None
        self.redraw()

    def _x_for_pos(self, pos: int, n: int, left: float, right: float) -> float:
        if n <= 1:
            return (left + right) / 2.0
        return left + (pos - 1) * (right - left) / (n - 1)

    def redraw(self) -> None:
        self.canvas.delete("all")
        n = len(self.sequence)
        if n == 0:
            return

        cw = max(300, self.canvas.winfo_width())
        ch = max(240, self.canvas.winfo_height())
        left = 36.0
        right = cw - 36.0
        base_y = ch - 52.0
        max_arc_h = max(40.0, base_y - 30.0)

        # ROI 背景帯
        for roi in self.rois:
            x1 = self._x_for_pos(max(1, roi.start), n, left, right)
            x2 = self._x_for_pos(min(n, roi.end), n, left, right)
            self.canvas.create_rectangle(x1 - 3, base_y - 12, x2 + 3, base_y + 18, fill="#fef3c7", outline=roi.color, width=1.5)
            self.canvas.create_text((x1 + x2) / 2.0, base_y + 28, text=roi.name, fill="#b45309", font=("Meiryo UI", 8, "bold"))

        # 塩基対円弧（通常ペアを先に描き、シュードノットを前面に描く）
        ordered = sorted(self.pairs, key=lambda b: b.level)
        for bp in ordered:
            if not (1 <= bp.i <= n and 1 <= bp.j <= n):
                continue
            x1 = self._x_for_pos(bp.i, n, left, right)
            x2 = self._x_for_pos(bp.j, n, left, right)
            span_ratio = (bp.j - bp.i) / max(1, n - 1)
            arc_h = min(max_arc_h, max(16.0, span_ratio * max_arc_h * 1.15))

            is_hover = self._hover_idx in (bp.i, bp.j)
            if bp.level >= 1:
                color = "#dc2626"
                width = 2.8 if is_hover else 2.2
            else:
                color = "#1d4ed8" if is_hover else "#60a5fa"
                width = 2.4 if is_hover else 1.4

            self.canvas.create_arc(
                x1,
                base_y - arc_h,
                x2,
                base_y + arc_h,
                start=0,
                extent=180,
                style=tk.ARC,
                outline=color,
                width=width,
            )

        # ベースライン
        self.canvas.create_line(left, base_y, right, base_y, fill="#334155", width=2)

        # 鎖区切りマーカー
        if self.strand_break and 0 < self.strand_break < n:
            bx = (self._x_for_pos(self.strand_break, n, left, right) + self._x_for_pos(self.strand_break + 1, n, left, right)) / 2.0
            self.canvas.create_line(bx, base_y - 20, bx, base_y + 20, fill="#ef4444", width=2, dash=(4, 2))
            self.canvas.create_text(bx, base_y - 28, text="鎖境界 (&)", fill="#ef4444", font=("Meiryo UI", 8, "bold"))

        # 塩基文字または目盛り
        step = max(1, n // 45)
        draw_bases = (right - left) / max(1, n) >= 9.0
        for idx, base in enumerate(self.sequence, start=1):
            x = self._x_for_pos(idx, n, left, right)
            if draw_bases:
                self.canvas.create_text(x, base_y + 10, text=base, fill="#1e293b", font=("Consolas", 8))
            if idx == 1 or idx == n or idx % (10 if draw_bases else max(10, step * 2)) == 0:
                self.canvas.create_line(x, base_y - 3, x, base_y + 3, fill="#475569")
                self.canvas.create_text(x, base_y + (20 if draw_bases else 12), text=str(idx), fill="#64748b", font=("Consolas", 8))

        # 凡例
        self.canvas.create_line(14, 14, 34, 14, fill="#60a5fa", width=2)
        self.canvas.create_text(40, 14, text="通常塩基対", anchor="w", fill="#334155", font=("Meiryo UI", 8))
        self.canvas.create_line(115, 14, 135, 14, fill="#dc2626", width=2.5)
        self.canvas.create_text(141, 14, text="シュードノット交差対", anchor="w", fill="#dc2626", font=("Meiryo UI", 8, "bold"))

    def _on_hover(self, event) -> None:
        n = len(self.sequence)
        if n == 0:
            return
        cw = max(300, self.canvas.winfo_width())
        left = 36.0
        right = cw - 36.0
        if event.x < left - 5 or event.x > right + 5:
            return
        ratio = max(0.0, min(1.0, (event.x - left) / max(1.0, right - left)))
        pos = int(round(ratio * (n - 1))) + 1
        if pos != self._hover_idx:
            self._hover_idx = pos
            self.redraw()
            bp = self._pair_map.get(pos)
            base = self.sequence[pos - 1]
            if bp:
                partner = bp.j if bp.i == pos else bp.i
                pk = " (シュードノット)" if bp.level >= 1 else ""
                self.status_var.set(f"位置 {pos} ({base}) ↔ 位置 {partner} ({self.sequence[partner - 1]}){pk}")
            else:
                self.status_var.set(f"位置 {pos} ({base}): 非対合")


class AccessibilityCanvas(ttk.Frame):
    """塩基ごとの一本鎖確率（露出度 %）プロファイルグラフ"""

    def __init__(self, parent):
        super().__init__(parent)
        self.sequence: str = ""
        self.probs_primary: List[float] = []
        self.probs_secondary: List[float] = []
        self.rois: List[RegionOfInterest] = []
        self.label_primary: str = "露出度 (一本鎖確率)"
        self.label_secondary: str = "制約あり (ON)"
        self._build_ui()

    def _build_ui(self) -> None:
        self.canvas = tk.Canvas(self, bg="#ffffff", highlightthickness=1, highlightbackground="#dee2e6")
        self.canvas.pack(fill="both", expand=True)
        self.status_var = ttk.StringVar(value="縦軸: 一本鎖確率 (100%に近いほど露出・結合しやすい)")
        ttk.Label(self, textvariable=self.status_var, font=("Meiryo UI", 9), bootstyle="secondary").pack(
            fill="x", padx=6, pady=(2, 4)
        )
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<Motion>", self._on_hover)

    def set_data(
        self,
        sequence: str,
        probs_primary: List[float],
        rois: Optional[List[RegionOfInterest]] = None,
        probs_secondary: Optional[List[float]] = None,
        label_primary: str = "無制約 (基底)",
        label_secondary: str = "制約あり (ON模擬)",
    ) -> None:
        self.sequence = sequence or ""
        self.probs_primary = probs_primary or []
        self.probs_secondary = probs_secondary or []
        self.rois = rois or []
        self.label_primary = label_primary
        self.label_secondary = label_secondary
        self.redraw()

    def redraw(self) -> None:
        self.canvas.delete("all")
        n = len(self.sequence)
        if n == 0 or not self.probs_primary:
            self.canvas.create_text(
                max(150, self.canvas.winfo_width() // 2),
                max(100, self.canvas.winfo_height() // 2),
                text="一本鎖確率データがありません（partition / ProbabilityPlot 実行時に表示されます）",
                fill="#64748b",
                font=("Meiryo UI", 10),
            )
            return

        cw = max(320, self.canvas.winfo_width())
        ch = max(240, self.canvas.winfo_height())
        left, right = 52.0, cw - 24.0
        top, bottom = 30.0, ch - 42.0
        plot_w = max(40.0, right - left)
        plot_h = max(40.0, bottom - top)

        # グリッドと Y 軸目盛り (0, 25, 50, 75, 100%)
        for pct in (0, 25, 50, 75, 100):
            y = bottom - (pct / 100.0) * plot_h
            self.canvas.create_line(left, y, right, y, fill="#e2e8f0", dash=(3, 3))
            self.canvas.create_text(left - 6, y, text=f"{pct}%", anchor="e", fill="#64748b", font=("Consolas", 8))

        # ROI 帯ハイライト
        for roi in self.rois:
            x1 = left + (max(1, roi.start) - 1) * plot_w / max(1, n - 1)
            x2 = left + (min(n, roi.end) - 1) * plot_w / max(1, n - 1)
            self.canvas.create_rectangle(x1, top, x2, bottom, fill="#fef3c7", outline=roi.color, width=1)
            self.canvas.create_text((x1 + x2) / 2.0, top + 10, text=roi.name, fill="#b45309", font=("Meiryo UI", 8, "bold"))

        # 軸枠
        self.canvas.create_rectangle(left, top, right, bottom, outline="#475569")

        # 折れ線プロット
        def plot_series(series: List[float], color: str, width: float) -> None:
            pts: List[float] = []
            for idx, p in enumerate(series[:n]):
                x = left + idx * plot_w / max(1, n - 1)
                y = bottom - max(0.0, min(1.0, p)) * plot_h
                pts.extend([x, y])
            if len(pts) >= 4:
                self.canvas.create_line(*pts, fill=color, width=width)

        plot_series(self.probs_primary, "#2563eb", 2.0)
        if self.probs_secondary:
            plot_series(self.probs_secondary, "#dc2626", 2.0)

        # X 軸目盛り
        step = max(10, (n // 10 // 10 + 1) * 10)
        for pos in range(1, n + 1):
            if pos == 1 or pos == n or pos % step == 0:
                x = left + (pos - 1) * plot_w / max(1, n - 1)
                self.canvas.create_line(x, bottom, x, bottom + 4, fill="#475569")
                self.canvas.create_text(x, bottom + 14, text=str(pos), fill="#475569", font=("Consolas", 8))

        # 凡例
        self.canvas.create_line(left, 14, left + 20, 14, fill="#2563eb", width=2.5)
        self.canvas.create_text(left + 26, 14, text=self.label_primary, anchor="w", fill="#1e293b", font=("Meiryo UI", 8))
        if self.probs_secondary:
            self.canvas.create_line(left + 150, 14, left + 170, 14, fill="#dc2626", width=2.5)
            self.canvas.create_text(left + 176, 14, text=self.label_secondary, anchor="w", fill="#dc2626", font=("Meiryo UI", 8))

    def _on_hover(self, event) -> None:
        n = len(self.sequence)
        if n == 0 or not self.probs_primary:
            return
        cw = max(320, self.canvas.winfo_width())
        left, right = 52.0, cw - 24.0
        if event.x < left or event.x > right:
            return
        ratio = max(0.0, min(1.0, (event.x - left) / max(1.0, right - left)))
        pos = int(round(ratio * (n - 1))) + 1
        p1 = self.probs_primary[pos - 1] * 100.0 if pos <= len(self.probs_primary) else 0.0
        base = self.sequence[pos - 1]
        if self.probs_secondary and pos <= len(self.probs_secondary):
            p2 = self.probs_secondary[pos - 1] * 100.0
            diff = p2 - p1
            self.status_var.set(f"位置 {pos} ({base}) | {self.label_primary}: {p1:.1f}% → {self.label_secondary}: {p2:.1f}% (変化: {diff:+.1f}%)")
        else:
            self.status_var.set(f"位置 {pos} ({base}) | 一本鎖確率: {p1:.1f}%")


class DotPlotCanvas(ttk.Frame):
    """塩基対確率ドットプロット（上三角: 確率 / 下三角: 予測構造ペア）"""

    def __init__(self, parent):
        super().__init__(parent)
        self.sequence: str = ""
        self.pairs: List[BasePair] = []
        self.pair_probs: Dict[Tuple[int, int], float] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        self.canvas = tk.Canvas(self, bg="#ffffff", highlightthickness=1, highlightbackground="#dee2e6")
        self.canvas.pack(fill="both", expand=True)
        self.status_var = ttk.StringVar(value="右上三角: アンサンブル塩基対確率 / 左下三角: 予測構造 (赤=シュードノット)")
        ttk.Label(self, textvariable=self.status_var, font=("Meiryo UI", 9), bootstyle="secondary").pack(
            fill="x", padx=6, pady=(2, 4)
        )
        self.canvas.bind("<Configure>", lambda _e: self.redraw())
        self.canvas.bind("<Motion>", self._on_hover)

    def set_data(
        self,
        sequence: str,
        pairs: List[BasePair],
        pair_probs: Optional[Dict[Tuple[int, int], float]] = None,
    ) -> None:
        self.sequence = sequence or ""
        self.pairs = pairs or []
        self.pair_probs = pair_probs or {}
        self.redraw()

    def _plot_bounds(self) -> Tuple[float, float, float]:
        cw = max(260, self.canvas.winfo_width())
        ch = max(260, self.canvas.winfo_height())
        side = max(120.0, min(cw - 80.0, ch - 70.0))
        x0 = (cw - side) / 2.0
        y0 = 28.0
        return x0, y0, side

    def redraw(self) -> None:
        self.canvas.delete("all")
        n = len(self.sequence)
        if n == 0:
            return
        x0, y0, side = self._plot_bounds()
        self.canvas.create_rectangle(x0, y0, x0 + side, y0 + side, fill="#f8fafc", outline="#475569")
        self.canvas.create_line(x0, y0, x0 + side, y0 + side, fill="#cbd5e1")

        cell = side / n
        dot_min = max(2.0, cell)

        # 上三角: 塩基対確率 (i < j => x = j, y = i)
        for (i, j), prob in self.pair_probs.items():
            if prob < 0.01 or i >= j or j > n:
                continue
            cx = x0 + (j - 0.5) * cell
            cy = y0 + (i - 0.5) * cell
            r = max(1.2, dot_min * 0.45 * math.sqrt(prob))
            self.canvas.create_rectangle(
                cx - r, cy - r, cx + r, cy + r, fill=_heatmap_color(prob), outline=""
            )

        # 下三角: 予測ペア (i < j => x = i, y = j)
        for bp in self.pairs:
            if bp.i >= bp.j or bp.j > n:
                continue
            cx = x0 + (bp.i - 0.5) * cell
            cy = y0 + (bp.j - 0.5) * cell
            r = max(1.6, dot_min * 0.48)
            color = "#dc2626" if bp.level >= 1 else "#1d4ed8"
            self.canvas.create_rectangle(cx - r, cy - r, cx + r, cy + r, fill=color, outline="")

        # 目盛り
        step = max(20, (n // 5 // 10 + 1) * 10)
        for pos in range(1, n + 1):
            if pos == 1 or pos == n or pos % step == 0:
                px = x0 + (pos - 0.5) * cell
                py = y0 + (pos - 0.5) * cell
                self.canvas.create_text(px, y0 + side + 12, text=str(pos), fill="#475569", font=("Consolas", 8))
                self.canvas.create_text(x0 - 8, py, text=str(pos), anchor="e", fill="#475569", font=("Consolas", 8))

    def _on_hover(self, event) -> None:
        n = len(self.sequence)
        if n == 0:
            return
        x0, y0, side = self._plot_bounds()
        if not (x0 <= event.x <= x0 + side and y0 <= event.y <= y0 + side):
            return
        col = int((event.x - x0) / side * n) + 1
        row = int((event.y - y0) / side * n) + 1
        if 1 <= row <= n and 1 <= col <= n and row != col:
            i, j = min(row, col), max(row, col)
            p = self.pair_probs.get((i, j))
            p_str = f"{p * 100:.1f}%" if p is not None else "0.0%"
            self.status_var.set(f"ペア ({i} {self.sequence[i - 1]}, {j} {self.sequence[j - 1]}) | アンサンブル確率: {p_str}")
