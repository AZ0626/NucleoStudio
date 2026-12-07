# ==============================================================================
# NucleoStudio - core/structure/ct_parser.py
#
# このソフトウェアは以下のオープンソースライブラリを使用しています:
# - primer3-py: GPLv2 License
# - ttkbootstrap: MIT License
# ==============================================================================

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from typing import Dict, Iterable, List, Optional, Tuple

from core.structure.models import (
    BasePair,
    CtStructure,
    FoldingConstraint,
    RegionOfInterest,
    RoiAccessibility,
    SvgLayoutData,
    SvgLine,
    SvgNucleotide,
)

BRACKET_LEVELS: Tuple[Tuple[str, str], ...] = (
    ("(", ")"),
    ("[", "]"),
    ("{", "}"),
    ("<", ">"),
    ("A", "a"),
    ("B", "b"),
    ("C", "c"),
    ("D", "d"),
)

_NUM_UNIT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?")
_CT_HEADER_RE = re.compile(
    r"^\s*(\d+)(?:\s+ENERGY\s*=\s*([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?))?\s*(.*)$",
    re.IGNORECASE,
)


def _pairs_cross(a: Tuple[int, int], b: Tuple[int, int]) -> bool:
    """2 つの塩基対 (i1 < j1), (i2 < j2) が交差（シュードノット関係）するかを判定"""
    i1, j1 = a
    i2, j2 = b
    return (i1 < i2 < j1 < j2) or (i2 < i1 < j2 < j1)


def _group_stems(sorted_pairs: List[Tuple[int, int]]) -> List[List[Tuple[int, int]]]:
    """隣接するスタッキングペアをステム単位にグルーピングする"""
    pair_set = set(sorted_pairs)
    visited = set()
    stems: List[List[Tuple[int, int]]] = []

    for p in sorted_pairs:
        if p in visited:
            continue
        # 5'側へ遡れるだけ遡る
        cur_i, cur_j = p
        while (cur_i - 1, cur_j + 1) in pair_set and (cur_i - 1, cur_j + 1) not in visited:
            cur_i -= 1
            cur_j += 1

        stem: List[Tuple[int, int]] = []
        while (cur_i, cur_j) in pair_set and (cur_i, cur_j) not in visited:
            visited.add((cur_i, cur_j))
            stem.append((cur_i, cur_j))
            cur_i += 1
            cur_j -= 1
        if stem:
            stems.append(stem)

    return stems


def assign_pseudoknot_levels(
    raw_pairs: Iterable[Tuple[int, int]],
    pair_probs: Optional[Dict[Tuple[int, int], float]] = None,
) -> List[BasePair]:
    """
    塩基対リストにシュードノット階層レベル (0: 通常, >=1: 交差ペア) を割り当てる。
    長いステムを優先してレベル 0 に割り当てることで生物学的に自然な dot-bracket を生成する。
    """
    normalized = sorted({(min(i, j), max(i, j)) for i, j in raw_pairs if i != j and i > 0 and j > 0})
    if not normalized:
        return []

    stems = _group_stems(normalized)
    # 長いステムを優先（同長なら 5' 端が小さい順）
    stems.sort(key=lambda s: (-len(s), s[0][0], s[0][1]))

    levels: List[List[Tuple[int, int]]] = []
    pair_level_map: Dict[Tuple[int, int], int] = {}

    for stem in stems:
        placed = False
        for lvl_idx, lvl_pairs in enumerate(levels):
            conflict = any(
                _pairs_cross(sp, ep)
                for sp in stem
                for ep in lvl_pairs
            )
            if not conflict:
                lvl_pairs.extend(stem)
                for sp in stem:
                    pair_level_map[sp] = lvl_idx
                placed = True
                break
        if not placed:
            lvl_idx = len(levels)
            levels.append(list(stem))
            for sp in stem:
                pair_level_map[sp] = lvl_idx

    result: List[BasePair] = []
    for p in normalized:
        prob = pair_probs.get(p) if pair_probs else None
        result.append(BasePair(i=p[0], j=p[1], level=pair_level_map[p], probability=prob))
    return result


def pairs_to_dot_bracket(
    length: int,
    pairs: List[BasePair],
    strand_break: Optional[int] = None,
) -> str:
    """BasePair リストから拡張 dot-bracket 表記 ((), [], {}, ...) を生成する"""
    if length <= 0:
        return ""
    chars = ["."] * length
    for bp in pairs:
        if 1 <= bp.i <= length and 1 <= bp.j <= length and bp.i < bp.j:
            lvl = min(bp.level, len(BRACKET_LEVELS) - 1)
            open_ch, close_ch = BRACKET_LEVELS[lvl]
            chars[bp.i - 1] = open_ch
            chars[bp.j - 1] = close_ch

    if strand_break is not None and 0 < strand_break < length:
        return "".join(chars[:strand_break]) + "&" + "".join(chars[strand_break:])
    return "".join(chars)


def _is_linker_base(base_str: str) -> bool:
    """bifold 等の CT 出力における分子間リンカー ('I' または 'III') を判定"""
    up = base_str.strip().upper()
    return len(up) > 0 and all(ch == "I" for ch in up)


def parse_ct(
    ct_text: str,
    pair_probs: Optional[Dict[Tuple[int, int], float]] = None,
) -> List[CtStructure]:
    """
    RNAstructure の .ct テキスト（複数構造・ENERGY 省略・bifold の III リンカー対応）をパースする。
    """
    lines = [ln.rstrip("\r\n") for ln in ct_text.splitlines() if ln.strip()]
    structures: List[CtStructure] = []
    cursor = 0
    struct_idx = 0

    while cursor < len(lines):
        header_match = _CT_HEADER_RE.match(lines[cursor])
        if not header_match:
            cursor += 1
            continue

        total_rows = int(header_match.group(1))
        energy_str = header_match.group(2)
        title = header_match.group(3).strip()
        energy_val = float(energy_str) if energy_str is not None else None
        cursor += 1

        body_rows: List[Tuple[int, str, int]] = []
        read_count = 0
        while cursor < len(lines) and read_count < total_rows:
            parts = lines[cursor].split()
            cursor += 1
            if len(parts) < 5:
                continue
            try:
                old_idx = int(parts[0])
                base = parts[1]
                partner_idx = int(parts[4])
            except ValueError:
                continue
            body_rows.append((old_idx, base, partner_idx))
            read_count += 1

        if not body_rows:
            continue

        # リンカー ('I' / 'III') を除外して新インデックス (1-based) へ再マッピング
        old_to_new: Dict[int, int] = {}
        strand_break: Optional[int] = None
        seq_chars: List[str] = []
        kept_rows: List[Tuple[int, int]] = []

        new_idx = 0
        for old_idx, base, partner_idx in body_rows:
            if _is_linker_base(base):
                if strand_break is None:
                    strand_break = new_idx
                continue
            new_idx += 1
            old_to_new[old_idx] = new_idx
            seq_chars.append(base.upper())
            kept_rows.append((new_idx, partner_idx))

        raw_pairs: List[Tuple[int, int]] = []
        for mapped_i, old_partner in kept_rows:
            if old_partner > 0 and old_partner in old_to_new:
                mapped_j = old_to_new[old_partner]
                if mapped_i < mapped_j:
                    raw_pairs.append((mapped_i, mapped_j))

        seq_str = "".join(seq_chars)
        if strand_break == 0 or strand_break == len(seq_str):
            strand_break = None

        base_pairs = assign_pseudoknot_levels(raw_pairs, pair_probs=pair_probs)
        dot_bracket = pairs_to_dot_bracket(len(seq_str), base_pairs, strand_break=strand_break)
        struct_idx += 1
        structures.append(
            CtStructure(
                index=struct_idx,
                sequence=seq_str,
                energy_kcal=energy_val,
                pairs=base_pairs,
                dot_bracket=dot_bracket,
                strand_break=strand_break,
                title=title,
            )
        )

    return structures


def parse_probability_plot_text(
    text: str,
    seq_len: int,
) -> Tuple[Dict[Tuple[int, int], float], List[float]]:
    """
    `ProbabilityPlot --text` の出力（-log10(Probability) 形式）をパースし、
    (塩基対確率辞書, 各塩基の一本鎖確率リスト [len=seq_len]) を返す。
    """
    pair_probs: Dict[Tuple[int, int], float] = {}
    paired_sum = [0.0] * max(0, seq_len)

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            i = int(parts[0])
            j = int(parts[1])
            neg_log10 = float(parts[2])
        except ValueError:
            # ヘッダ行 ("i j -log10(Probability)") や長さ行はスキップ
            continue

        if i <= 0 or j <= 0 or i == j:
            continue
        if seq_len > 0 and (i > seq_len or j > seq_len):
            continue

        prob = 10.0 ** (-neg_log10)
        prob = max(0.0, min(1.0, prob))
        key = (min(i, j), max(i, j))
        pair_probs[key] = prob

    for (i, j), prob in pair_probs.items():
        if 1 <= i <= seq_len:
            paired_sum[i - 1] += prob
        if 1 <= j <= seq_len:
            paired_sum[j - 1] += prob

    unpaired_probs = [max(0.0, min(1.0, 1.0 - s)) for s in paired_sum]
    return pair_probs, unpaired_probs


def format_constraint_file(constraint: FoldingConstraint) -> str:
    """RNAstructure の .con 制約ファイルを生成する"""
    lines: List[str] = ["DS:"]
    for pos in sorted(set(constraint.double_stranded)):
        lines.append(str(pos))
    lines.append("-1")

    lines.append("SS:")
    for pos in sorted(set(constraint.single_stranded)):
        lines.append(str(pos))
    lines.append("-1")

    lines.append("Mod:")
    lines.append("-1")

    lines.append("Pairs:")
    for i, j in sorted({(min(a, b), max(a, b)) for a, b in constraint.forced_pairs if a != b}):
        lines.append(f"{i} {j}")
    lines.append("-1 -1")

    lines.append("FMN:")
    lines.append("-1")

    lines.append("Forbids:")
    for i, j in sorted({(min(a, b), max(a, b)) for a, b in constraint.forbidden_pairs if a != b}):
        lines.append(f"{i} {j}")
    lines.append("-1 -1")

    return "\n".join(lines) + "\n"


def _parse_positions_text(spec: str, seq_len: int) -> List[int]:
    """'10-20, 25, 30-32' 形式の文字列を 1-based 整数リストへ展開する"""
    positions: List[int] = []
    if not spec.strip():
        return positions
    for token in re.split(r"[,;\s]+", spec.strip()):
        if not token:
            continue
        if "-" in token:
            parts = token.split("-", 1)
            if len(parts) != 2:
                raise ValueError(f"範囲指定が不正です: '{token}'")
            start, end = int(parts[0]), int(parts[1])
            if start > end:
                start, end = end, start
            if start < 1 or end > seq_len:
                raise ValueError(f"塩基番号が配列範囲外です (1-{seq_len}): '{token}'")
            positions.extend(range(start, end + 1))
        else:
            pos = int(token)
            if pos < 1 or pos > seq_len:
                raise ValueError(f"塩基番号が配列範囲外です (1-{seq_len}): '{token}'")
            positions.append(pos)
    return sorted(set(positions))


def _parse_pair_list_text(spec: str, seq_len: int) -> List[Tuple[int, int]]:
    """'5:45, 6-44' 形式の塩基対指定リストをパースする"""
    pairs: List[Tuple[int, int]] = []
    if not spec.strip():
        return pairs
    for token in re.split(r"[,;\s]+", spec.strip()):
        if not token:
            continue
        m = re.fullmatch(r"(\d+)[:\-](\d+)", token)
        if not m:
            raise ValueError(f"塩基対の指定が不正です ('5:45' 形式で入力してください): '{token}'")
        i, j = int(m.group(1)), int(m.group(2))
        if i == j or i < 1 or j < 1 or i > seq_len or j > seq_len:
            raise ValueError(f"塩基対が配列範囲外または自己対合です (1-{seq_len}): '{token}'")
        pairs.append((min(i, j), max(i, j)))
    return sorted(set(pairs))


def parse_constraint_inputs(
    ss_spec: str = "",
    ds_spec: str = "",
    forced_pairs_spec: str = "",
    forbidden_pairs_spec: str = "",
    seq_len: int = 0,
) -> FoldingConstraint:
    """GUI 入力文字列から FoldingConstraint を生成・検証する"""
    return FoldingConstraint(
        single_stranded=_parse_positions_text(ss_spec, seq_len),
        double_stranded=_parse_positions_text(ds_spec, seq_len),
        forced_pairs=_parse_pair_list_text(forced_pairs_spec, seq_len),
        forbidden_pairs=_parse_pair_list_text(forbidden_pairs_spec, seq_len),
    )


def _extract_float_attr(val: Optional[str], default: float = 0.0) -> float:
    if not val:
        return default
    m = _NUM_UNIT_RE.search(val)
    return float(m.group(0)) if m else default


def _extract_style_color(elem: ET.Element, default: str = "#222222") -> str:
    style = elem.attrib.get("style", "")
    for key in ("fill", "stroke"):
        if key in elem.attrib and elem.attrib[key] not in ("none", ""):
            return elem.attrib[key]
        m = re.search(rf"{key}\s*:\s*([^;]+)", style)
        if m and m.group(1).strip() not in ("none", ""):
            return m.group(1).strip()
    return default


def _parse_translate(transform: str) -> Tuple[float, float]:
    m = re.search(r"translate\(\s*([-+]?\d+(?:\.\d+)?)(?:[,\s]+([-+]?\d+(?:\.\d+)?))?\s*\)", transform or "")
    if not m:
        return 0.0, 0.0
    dx = float(m.group(1))
    dy = float(m.group(2)) if m.group(2) is not None else 0.0
    return dx, dy


def generate_circular_layout(
    sequence: str,
    pairs: List[BasePair],
    unpaired_probs: Optional[List[float]] = None,
    strand_break: Optional[int] = None,
    size: float = 520.0,
) -> SvgLayoutData:
    """
    draw.exe 未使用時やフォールバック用の円周 2D レイアウトを生成する。
    シュードノット (level >= 1) は赤/オレンジ系の線で強調される。
    """
    n = len(sequence)
    if n == 0:
        return SvgLayoutData(width=size, height=size, is_fallback=True)

    cx = size / 2.0
    cy = size / 2.0
    radius = max(80.0, min(size * 0.40, n * 3.8))
    canvas_size = max(size, radius * 2.4)
    cx = canvas_size / 2.0
    cy = canvas_size / 2.0

    # 2鎖の場合は 5'-3' ギャップに加えて鎖間ギャップを入れる
    gap_slots = 4 if (strand_break is not None and 0 < strand_break < n) else 2
    total_slots = n + gap_slots

    nucleotides: List[SvgNucleotide] = []
    for idx, base in enumerate(sequence, start=1):
        slot = idx - 1
        if strand_break is not None and idx > strand_break:
            slot += 2
        angle = -math.pi / 2.0 + (2.0 * math.pi * slot / total_slots)
        x = cx + radius * math.cos(angle)
        y = cy + radius * math.sin(angle)
        nucleotides.append(SvgNucleotide(index=idx, base=base, x=x, y=y, color="#222222"))

    lines: List[SvgLine] = []
    # 骨格線
    for i in range(n - 1):
        if strand_break is not None and (i + 1) == strand_break:
            continue
        p1 = nucleotides[i]
        p2 = nucleotides[i + 1]
        lines.append(SvgLine(p1.x, p1.y, p2.x, p2.y, color="#adb5bd", is_pair=False, width=1.2))

    # 塩基対線
    for bp in pairs:
        if 1 <= bp.i <= n and 1 <= bp.j <= n:
            n1 = nucleotides[bp.i - 1]
            n2 = nucleotides[bp.j - 1]
            color = "#e63946" if bp.level >= 1 else "#1d4ed8"
            width = 2.0 if bp.level >= 1 else 1.4
            lines.append(SvgLine(n1.x, n1.y, n2.x, n2.y, color=color, is_pair=True, width=width))

    return SvgLayoutData(
        width=canvas_size,
        height=canvas_size,
        nucleotides=nucleotides,
        lines=lines,
        raw_svg="",
        is_fallback=True,
    )


def parse_draw_svg(
    svg_text: str,
    sequence: str,
    pairs: List[BasePair],
    unpaired_probs: Optional[List[float]] = None,
    strand_break: Optional[int] = None,
) -> SvgLayoutData:
    """
    RNAstructure `draw --svg` 出力をパースして座標データを構築する。
    パースできない場合や塩基数が一致しない場合は円周レイアウトにフォールバックする。
    """
    if not svg_text.strip() or not sequence:
        return generate_circular_layout(sequence, pairs, unpaired_probs, strand_break)

    try:
        root = ET.fromstring(svg_text)
    except ET.ParseError:
        return generate_circular_layout(sequence, pairs, unpaired_probs, strand_break)

    width = _extract_float_attr(root.attrib.get("width"), 600.0)
    height = _extract_float_attr(root.attrib.get("height"), 600.0)
    view_box = root.attrib.get("viewBox", "")
    if view_box:
        vb_parts = [_extract_float_attr(p) for p in re.split(r"[\s,]+", view_box.strip()) if p]
        if len(vb_parts) == 4:
            width = max(width, vb_parts[2])
            height = max(height, vb_parts[3])

    nucleotides: List[SvgNucleotide] = []
    lines: List[SvgLine] = []

    def walk(elem: ET.Element, ox: float, oy: float):
        tag = elem.tag.split("}")[-1].lower()
        dx, dy = _parse_translate(elem.attrib.get("transform", ""))
        cx, cy = ox + dx, oy + dy

        if tag == "text":
            txt = "".join(elem.itertext()).strip().upper()
            if len(txt) == 1 and txt in ("A", "C", "G", "T", "U", "N"):
                x = _extract_float_attr(elem.attrib.get("x")) + cx
                y = _extract_float_attr(elem.attrib.get("y")) + cy
                color = _extract_style_color(elem, "#222222")
                nucleotides.append(
                    SvgNucleotide(
                        index=len(nucleotides) + 1,
                        base=txt,
                        x=x,
                        y=y,
                        color=color,
                    )
                )
        elif tag == "line":
            x1 = _extract_float_attr(elem.attrib.get("x1")) + cx
            y1 = _extract_float_attr(elem.attrib.get("y1")) + cy
            x2 = _extract_float_attr(elem.attrib.get("x2")) + cx
            y2 = _extract_float_attr(elem.attrib.get("y2")) + cy
            color = _extract_style_color(elem, "#666666")
            lines.append(SvgLine(x1=x1, y1=y1, x2=x2, y2=y2, color=color, is_pair=True, width=1.4))

        for child in elem:
            walk(child, cx, cy)

    walk(root, 0.0, 0.0)

    if len(nucleotides) != len(sequence):
        return generate_circular_layout(sequence, pairs, unpaired_probs, strand_break)

    # 骨格線が足りない場合は塩基座標から補完し、ペア線は pairs から正確に引く
    rebuilt_lines: List[SvgLine] = []
    for i in range(len(nucleotides) - 1):
        if strand_break is not None and (i + 1) == strand_break:
            continue
        p1, p2 = nucleotides[i], nucleotides[i + 1]
        rebuilt_lines.append(SvgLine(p1.x, p1.y, p2.x, p2.y, color="#cbd5e1", is_pair=False, width=1.1))

    for bp in pairs:
        if 1 <= bp.i <= len(nucleotides) and 1 <= bp.j <= len(nucleotides):
            p1, p2 = nucleotides[bp.i - 1], nucleotides[bp.j - 1]
            color = "#e63946" if bp.level >= 1 else "#1d4ed8"
            width_px = 2.0 if bp.level >= 1 else 1.4
            rebuilt_lines.append(SvgLine(p1.x, p1.y, p2.x, p2.y, color=color, is_pair=True, width=width_px))

    # 座標がマイナス域にはみ出している場合は正規化
    min_x = min(n.x for n in nucleotides)
    min_y = min(n.y for n in nucleotides)
    max_x = max(n.x for n in nucleotides)
    max_y = max(n.y for n in nucleotides)
    pad = 30.0
    shift_x = pad - min_x if min_x < pad else 0.0
    shift_y = pad - min_y if min_y < pad else 0.0
    if shift_x or shift_y:
        for nuc in nucleotides:
            nuc.x += shift_x
            nuc.y += shift_y
        for ln in rebuilt_lines:
            ln.x1 += shift_x
            ln.y1 += shift_y
            ln.x2 += shift_x
            ln.y2 += shift_y
    width = max(width, max_x + shift_x + pad)
    height = max(height, max_y + shift_y + pad)

    return SvgLayoutData(
        width=width,
        height=height,
        nucleotides=nucleotides,
        lines=rebuilt_lines,
        raw_svg=svg_text,
        is_fallback=False,
    )


def format_dimer_ascii(
    seq1: str,
    seq2: str,
    intermolecular_pairs: List[BasePair],
    dot_bracket: str = "",
) -> str:
    """2 鎖ダイマーの結合状態をテキスト / HTML 向けの ASCII 形式で整形する"""
    if not seq1 or not seq2:
        return ""
    n1 = len(seq1)
    n2 = len(seq2)
    if not intermolecular_pairs:
        return f"5' {seq1} 3'\n(分子間塩基対なし)\n3' {seq2[::-1]} 5'"

    # 鎖1と鎖2の相対オフセット (j_on_seq2_rev - i_on_seq1) の最頻値を使ってアライン表示
    # 鎖2を 3'->5' に並べると、元の 1-based pos_2 はインデックス (n2 - pos_2) になる
    offsets: Dict[int, int] = {}
    mapped_pairs: List[Tuple[int, int]] = []
    for bp in intermolecular_pairs:
        idx1 = bp.i - 1
        pos2 = bp.j - n1  # 1-based in seq2
        idx2_rev = n2 - pos2
        offset = idx1 - idx2_rev
        offsets[offset] = offsets.get(offset, 0) + 1
        mapped_pairs.append((idx1, idx2_rev))

    best_offset = max(offsets.items(), key=lambda kv: kv[1])[0]
    shift1 = max(0, -best_offset)
    shift2 = max(0, best_offset)
    total_width = max(shift1 + n1, shift2 + n2)

    line1 = [" "] * total_width
    line_mid = [" "] * total_width
    line2 = [" "] * total_width

    for k, ch in enumerate(seq1):
        line1[shift1 + k] = ch
    for k, ch in enumerate(seq2[::-1]):
        line2[shift2 + k] = ch

    for idx1, idx2_rev in mapped_pairs:
        c1 = shift1 + idx1
        c2 = shift2 + idx2_rev
        if c1 == c2 and 0 <= c1 < total_width:
            line_mid[c1] = "|"

    rows = [
        f"5' {''.join(line1)} 3'",
        f"   {''.join(line_mid)}   ",
        f"3' {''.join(line2)} 5'",
    ]
    if dot_bracket:
        rows.append(f"Dot-Bracket: {dot_bracket}")
    return "\n".join(rows)


_VALID_BASE_CHARS = set("ATGCUN")


def parse_primer3_ascii(
    ascii_structure: str,
    is_dimer: bool = False,
) -> Tuple[str, str, List[BasePair], str, Optional[int]]:
    """
    primer3-py の ascii_structure 文字列をパースし、
    (seq1, seq2, pairs, dot_bracket, strand_break) を返す。
    """
    if not ascii_structure or not ascii_structure.strip():
        return "", "", [], "", None

    seq_rows: List[str] = []
    str_rows: List[str] = []
    for raw_line in ascii_structure.splitlines():
        if "\t" not in raw_line:
            continue
        tag, body = raw_line.split("\t", 1)
        tag = tag.strip().upper()
        if tag == "SEQ":
            seq_rows.append(body)
        elif tag == "STR":
            str_rows.append(body)

    # ヘアピン: SEQ 1行 + STR 1行
    if not is_dimer and len(seq_rows) == 1 and len(str_rows) == 1:
        struct_line = str_rows[0]
        seq_line = seq_rows[0]
        # primer3 hairpin は SEQ 行に "--///---\\\"、STR 行に配列が入る
        # もし逆に並んでいる場合も安全に判定
        if any(ch in seq_line for ch in ("/", "\\")) and not any(ch in struct_line for ch in ("/", "\\")):
            struct_line, seq_line = seq_line, struct_line

        seq_clean = "".join(ch.upper() for ch in seq_line if ch.upper() in _VALID_BASE_CHARS)
        n = len(seq_clean)
        stack: List[int] = []
        raw_pairs: List[Tuple[int, int]] = []
        base_idx = 0
        for col, ch in enumerate(seq_line):
            if ch.upper() not in _VALID_BASE_CHARS:
                continue
            base_idx += 1
            sym = struct_line[col] if col < len(struct_line) else ""
            if sym == "/":
                stack.append(base_idx)
            elif sym == "\\" and stack:
                i = stack.pop()
                if i < base_idx:
                    raw_pairs.append((i, base_idx))

        pairs = assign_pseudoknot_levels(raw_pairs)
        db = pairs_to_dot_bracket(n, pairs)
        return seq_clean, "", pairs, db, None

    # ダイマー (Homodimer / Heterodimer): SEQ 2行 + STR 2行
    if len(seq_rows) >= 2 and len(str_rows) >= 2:
        s1_unpaired, s1_paired = seq_rows[0], seq_rows[1]
        s2_paired, s2_unpaired = str_rows[0], str_rows[1]
        max_col = max(len(s1_unpaired), len(s1_paired), len(s2_paired), len(s2_unpaired))
        s1_u = s1_unpaired.ljust(max_col)
        s1_p = s1_paired.ljust(max_col)
        s2_p = s2_paired.ljust(max_col)
        s2_u = s2_unpaired.ljust(max_col)

        seq1_chars: List[str] = []
        pos1_at_col: Dict[int, int] = {}
        for col in range(max_col):
            c_u = s1_u[col].upper()
            c_p = s1_p[col].upper()
            base = c_u if c_u in _VALID_BASE_CHARS else (c_p if c_p in _VALID_BASE_CHARS else "")
            if base:
                seq1_chars.append(base)
                pos1_at_col[col] = len(seq1_chars)

        seq2_chars: List[str] = []
        pos2_at_col: Dict[int, int] = {}
        for col in range(max_col - 1, -1, -1):
            c_u = s2_u[col].upper()
            c_p = s2_p[col].upper()
            base = c_u if c_u in _VALID_BASE_CHARS else (c_p if c_p in _VALID_BASE_CHARS else "")
            if base:
                seq2_chars.append(base)
                pos2_at_col[col] = len(seq2_chars)

        n1 = len(seq1_chars)
        n2 = len(seq2_chars)
        raw_pairs = []
        for col in range(max_col):
            if s1_p[col].upper() in _VALID_BASE_CHARS and s2_p[col].upper() in _VALID_BASE_CHARS:
                p1 = pos1_at_col.get(col)
                p2 = pos2_at_col.get(col)
                if p1 is not None and p2 is not None:
                    raw_pairs.append((p1, n1 + p2))

        pairs = assign_pseudoknot_levels(raw_pairs)
        strand_break = n1 if (n1 > 0 and n2 > 0) else None
        db = pairs_to_dot_bracket(n1 + n2, pairs, strand_break=strand_break)
        return "".join(seq1_chars), "".join(seq2_chars), pairs, db, strand_break

    return "", "", [], "", None


def find_motif_rois(
    sequence: str,
    motif: str,
    name: str,
    color: str = "#ff9800",
    max_search_end: Optional[int] = None,
) -> List[RegionOfInterest]:
    """配列中の指定モチーフを検索して 1-based closed ROI リストを返す"""
    seq_up = sequence.upper().replace("T", "U")
    mot_up = motif.upper().replace("T", "U").strip()
    if not seq_up or not mot_up:
        return []
    limit_seq = seq_up[:max_search_end] if max_search_end is not None else seq_up

    rois: List[RegionOfInterest] = []
    start = 0
    count = 0
    while True:
        idx = limit_seq.find(mot_up, start)
        if idx == -1:
            break
        count += 1
        label = name if count == 1 else f"{name} #{count}"
        rois.append(
            RegionOfInterest(
                name=label,
                start=idx + 1,
                end=idx + len(mot_up),
                color=color,
            )
        )
        start = idx + 1
    return rois


def detect_wge_rois(sequence: str) -> List[RegionOfInterest]:
    """
    小麦胚芽抽出液 (WGE) 翻訳系向けの代表エレメント自動検出:
    - 先頭 45nt 以内の連続 GAA モチーフ (5' GAA リーダー/リボザイム系)
    - 開始コドン候補 AUG (非AUG開始の CAA/GCU 等は任意モチーフ検索で追加可能)
    """
    seq_up = sequence.upper().replace("T", "U")
    rois: List[RegionOfInterest] = []
    if not seq_up:
        return rois

    # 先頭 45nt 以内の (GAA)+ 連続領域（最小 6nt、無ければ最初の GAA）
    head = seq_up[:45]
    gaa_cluster = re.search(r"(?:GAA){2,}", head)
    if gaa_cluster:
        rois.append(
            RegionOfInterest(
                name="5' GAAクラスター",
                start=gaa_cluster.start() + 1,
                end=gaa_cluster.end(),
                color="#0ea5e9",
            )
        )
    else:
        first_gaa = head.find("GAA")
        if first_gaa != -1:
            rois.append(
                RegionOfInterest(
                    name="5' GAA",
                    start=first_gaa + 1,
                    end=first_gaa + 3,
                    color="#0ea5e9",
                )
            )

    rois.extend(find_motif_rois(seq_up, "AUG", "開始コドン(AUG)", color="#f59e0b"))
    return rois


def parse_probability_plot_text_with_linker(
    text: str,
    len1: int,
    len2: int,
    linker_len: int = 3,
) -> Tuple[Dict[Tuple[int, int], float], List[float]]:
    """
    bifold/bipartition 用の 3 塩基リンカー ('III') を含む ProbabilityPlot 出力をデコードし、
    リンカーを除いた 1..(len1 + len2) 座標系の (pair_probs, unpaired_probs) を返す。
    """
    total_raw = len1 + linker_len + len2
    raw_pairs, raw_unpaired = parse_probability_plot_text(text, total_raw)

    linker_start = len1 + 1
    linker_end = len1 + linker_len

    def remap(idx: int) -> Optional[int]:
        if 1 <= idx <= len1:
            return idx
        if linker_start <= idx <= linker_end:
            return None
        if linker_end < idx <= total_raw:
            return idx - linker_len
        return None

    mapped_pairs: Dict[Tuple[int, int], float] = {}
    for (i, j), prob in raw_pairs.items():
        mi = remap(i)
        mj = remap(j)
        if mi is not None and mj is not None and mi != mj:
            mapped_pairs[(min(mi, mj), max(mi, mj))] = prob

    mapped_unpaired = list(raw_unpaired[:len1]) + list(raw_unpaired[linker_end : linker_end + len2])
    expected = len1 + len2
    if len(mapped_unpaired) < expected:
        mapped_unpaired.extend([1.0] * (expected - len(mapped_unpaired)))
    return mapped_pairs, mapped_unpaired[:expected]


def detect_start_codons(seq1: str, seq2: str = "") -> List[RegionOfInterest]:
    """
    配列中の開始コドン (AUG / ATG) を検出して 1-based closed ROI リストを返す。
    2鎖複合体では鎖2の位置に len(seq1) をオフセットして統合インデックスを返す。
    """
    rois: List[RegionOfInterest] = []
    s1 = (seq1 or "").upper().replace("T", "U")
    s2 = (seq2 or "").upper().replace("T", "U")
    has_two = bool(s2)

    count = 0
    for strand_label, seq_str, offset in (
        ("鎖1", s1, 0),
        ("鎖2", s2, len(s1)),
    ):
        if not seq_str:
            continue
        cursor = 0
        while True:
            idx = seq_str.find("AUG", cursor)
            if idx == -1:
                break
            count += 1
            label = f"開始コドン #{count} ({strand_label})" if has_two else f"開始コドン #{count}"
            rois.append(
                RegionOfInterest(
                    name=label,
                    start=offset + idx + 1,
                    end=offset + idx + 3,
                    color="#f59e0b",
                )
            )
            cursor = idx + 1
    return rois


def find_sequence_rois(
    seq1: str,
    seq2: str = "",
    queries: Optional[List[Dict[str, str]]] = None,
    max_hits_per_query: int = 20,
) -> List[RegionOfInterest]:
    """
    ユーザーが指定した任意配列クエリ一覧 ([{sequence, name, color}, ...]) を
    T/U 同一視して検索し、1-based closed RegionOfInterest リストを返す。
    """
    if not queries:
        return []
    s1 = "".join((seq1 or "").split()).upper().replace("T", "U")
    s2 = "".join((seq2 or "").split()).upper().replace("T", "U")
    has_two = bool(s2)

    rois: List[RegionOfInterest] = []
    for q in queries:
        if not isinstance(q, dict):
            continue
        raw_motif = str(q.get("sequence", ""))
        mot = "".join(raw_motif.split()).upper().replace("T", "U")
        if not mot:
            continue
        base_name = str(q.get("name") or "").strip() or f"ROI({raw_motif.strip().upper()})"
        color = str(q.get("color") or "#f59e0b")

        hits: List[Tuple[str, int, int]] = []
        for strand_label, target_seq, offset in (
            ("鎖1", s1, 0),
            ("鎖2", s2, len(s1)),
        ):
            if not target_seq:
                continue
            cursor = 0
            while len(hits) < max_hits_per_query:
                idx = target_seq.find(mot, cursor)
                if idx == -1:
                    break
                hits.append((strand_label, offset + idx + 1, offset + idx + len(mot)))
                cursor = idx + 1

        multi = len(hits) > 1
        for k, (strand_label, start1, end1) in enumerate(hits, start=1):
            label = f"{base_name} #{k}" if multi else base_name
            if has_two:
                label = f"{label} ({strand_label})"
            rois.append(
                RegionOfInterest(
                    name=label,
                    start=start1,
                    end=end1,
                    color=color,
                )
            )
    return rois


def compute_roi_accessibility(
    rois: List[RegionOfInterest],
    pairs: List[BasePair],
    unpaired_probs: List[float],
) -> List[RoiAccessibility]:
    """各 ROI の平均一本鎖確率（露出度）・対合率・シュードノット関与塩基数を集計する"""
    pk_positions = set()
    all_paired_positions = set()
    for bp in pairs:
        all_paired_positions.add(bp.i)
        all_paired_positions.add(bp.j)
        if bp.level >= 1:
            pk_positions.add(bp.i)
            pk_positions.add(bp.j)

    results: List[RoiAccessibility] = []
    n_probs = len(unpaired_probs)
    for roi in rois:
        s = max(1, roi.start)
        e = max(s, roi.end)
        positions = list(range(s, e + 1))

        if n_probs > 0:
            vals = [unpaired_probs[p - 1] for p in positions if 1 <= p <= n_probs]
            mean_unpaired = sum(vals) / len(vals) if vals else 0.0
        else:
            # 確率行列がない場合は予測構造の非対合割合で代替
            unpaired_cnt = sum(1 for p in positions if p not in all_paired_positions)
            mean_unpaired = unpaired_cnt / len(positions)

        pk_bases = sum(1 for p in positions if p in pk_positions)
        paired_bases = sum(1 for p in positions if p in all_paired_positions)
        results.append(
            RoiAccessibility(
                roi=roi,
                mean_unpaired_prob=mean_unpaired,
                mean_paired_prob=max(0.0, 1.0 - mean_unpaired),
                pseudoknot_bases=pk_bases,
                paired_bases_in_structure=paired_bases,
            )
        )
    return results
