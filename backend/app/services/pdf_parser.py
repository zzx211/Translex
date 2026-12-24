from __future__ import annotations

import math
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf

from .sentence_splitter import split_sentences_with_spans
from .protection import (
    _REF_AUTHOR_LABEL_RE,
    has_prose_clause_markers,
    is_code_config_label,
    is_pseudocode_statement,
    is_dense_numeric_data,
    is_non_sentence_label,
    is_table_header_list_row,
    looks_like_reference_entry,
)

PAGE_NUMBER_RE = re.compile(r"^\s*(?:page\s+)?\d{1,4}\s*(?:of\s+\d{1,4})?\s*$", re.IGNORECASE)
LIST_RE = re.compile(r"^\s*(?:[•●▪◦‣·]|\(?\d{1,2}[.)]|[a-z][.)])\s+\S")
CAPTION_RE = re.compile(r"^\s*(?:Figure|Fig\.?|Table|Scheme|Algorithm|Supplementary\s+(?:Figure|Table))\s+\d+[.:]\s*\S", re.IGNORECASE)
CAPTION_LOOSE_RE = re.compile(r"^\s*(?:Figure|Fig\.?|Table|Scheme|Algorithm)\s+\d+\s+\S", re.IGNORECASE)
REF_HEADING_RE = re.compile(
    r"^\s*(?:references|bibliography|references\s+and\s+notes|literature\s+cited)\.?\s*$",
    re.IGNORECASE,
)
APPENDIX_HEADING_RE = re.compile(
    r"^\s*(?:\d{1,2}(?:\.\d+)*\.?\s+)?(?:appendix|appendices|supplement(?:ary)?\s+(?:materials?|information))\b",
    re.IGNORECASE,
)
NEW_REF_LABEL_RE = re.compile(
    r"^\s*(?:\[\d{1,3}\]|\[[^\]\n]{1,45},\s*(?:18|19|20)\d{2}[a-z]?\])\s+"
)
REF_LABEL_ANY_RE = re.compile(
    r"\[(?:\d{1,3}|[^\]\n]{1,45},\s*(?:18|19|20)\d{2}[a-z]?)\]\s+"
)
REF_INLINE_HEADING_RE = re.compile(r"^\s*(references|bibliography)\s+(?=\[)", re.IGNORECASE)
END_REF_SECTION_RE = re.compile(r"^\s*(?:[A-Z0-9]{1,4}\s+)?(?:biographies|about\s+the\s+authors)\b", re.IGNORECASE)
BIO_PARA_RE = re.compile(
    r"^\s*[A-Z][A-Za-z’'\-]+(?:\s+[A-Z][A-Za-z’'\-]+){1,3}(?:\s*\([^)]{1,10}\))?\s+(?:received|is\s+(?:a|an)\b)",
    re.IGNORECASE,
)
FIG_CAPTION_TOP_RE = re.compile(r"^\s*(?:Figure|Fig\.?|Table)\s*\d+", re.IGNORECASE)
SECTION_HEADING_RE = re.compile(
    r"^\s*(?:(?:\d+(?:\.\d+){0,3})\.?\s+)?"
    r"(?:abstract|introduction|background|related\s+works?|methods?|methodology|materials\s+and\s+methods|"
    r"results(?:\s+and\s+discussion)?|discussion|conclusions?|limitations|experimental\s+(?:setup|details)|"
    r"implementation\s+details|evaluation|analysis|acknowledg(?:e)?ments?|experiments?|applications?|"
    r"biographies|appendix\s*[A-Z]?)\b.*$",
    re.IGNORECASE,
)
NUMBERED_HEADING_RE = re.compile(r"^\s*\d{1,2}(?:\.\d+){0,3}\.?\s+[A-Z][^\n.]{1,110}$")
LETTERED_APPENDIX_RE = re.compile(r"^\s*[A-Z]\s+(?!et\b)[A-Z][A-Za-z][^\n.]{1,105}$")
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", re.IGNORECASE)
MATH_FONT_HINTS = ("math", "symbol", "cmmi", "cmsy", "cmex", "stmary", "eufm", "msbm", "msam")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
HYPHEN_PREFIXES = {
    "well", "non", "state", "high", "low", "cross", "multi", "pre", "post", "self",
    "in", "out", "over", "under", "semi", "anti", "re", "sub", "inter", "intra",
}
CONJUNCTIONS = {
    "and", "or", "but", "of", "to", "in", "the", "a", "an", "with", "by", "for",
    "that", "which", "as", "from", "on", "at", "is", "are", "was", "were", "be",
}


@dataclass
class RawBlock:
    page_number: int
    text: str
    bbox: list[float]
    font_size: float
    font_name: str
    bold: bool
    kind: str = "paragraph"
    has_visuals: bool = False

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Segment:
    page_number: int
    text: str
    bbox: list[float]
    connector_after: str = " "


@dataclass
class ParagraphDraft:
    key: str
    kind: str
    order_index: int
    segments: list[Segment] = field(default_factory=list)

    @property
    def last_segment(self) -> Segment:
        return self.segments[-1]

    @property
    def full_text(self) -> str:
        parts: list[str] = []
        for i, seg in enumerate(self.segments):
            parts.append(seg.text)
            if i < len(self.segments) - 1:
                parts.append(seg.connector_after)
        return "".join(parts).strip()


@dataclass
class ParsedPage:
    page_number: int
    width: float
    height: float
    raw_text: str
    body_chars: int
    has_visuals: bool
    status: str = "pending"
    error_message: str | None = None


@dataclass
class ParsedParagraph:
    key: str
    page_number: int
    end_page_number: int
    kind: str
    order_index: int
    source_text: str
    bbox: list[float] | None


@dataclass
class ParsedSentence:
    key: str
    paragraph_key: str
    source_text: str
    kind: str
    page_number: int
    end_page_number: int
    order_index: int
    sentence_index: int
    bbox: list[float] | None
    segments: list[tuple[int, str]]  # (page_number, exact page-local text)
    preserve_by_default: bool = False


@dataclass
class ParsedDocument:
    title: str
    authors: str
    doi: str
    page_count: int
    toc: list[dict[str, Any]]
    pages: list[ParsedPage]
    paragraphs: list[ParsedParagraph]
    sentences: list[ParsedSentence]
    scanned: bool = False
    warnings: list[str] = field(default_factory=list)


def normalize_running(text: str) -> str:
    value = re.sub(r"\s+", " ", text).strip().lower()
    value = re.sub(r"\d+", "#", value)
    return value


def should_dehyphenate(prev_text: str, next_text: str) -> bool:
    if prev_text.endswith("\xad"):
        return True
    if not prev_text.endswith("-") or len(prev_text) < 2:
        return False
    if not next_text or not next_text[0].islower():
        return False
    word_before = re.search(r"([A-Za-z]+)-$", prev_text)
    if not word_before:
        return False
    stem = word_before.group(1).lower()
    return stem not in HYPHEN_PREFIXES and len(stem) >= 3


def connector_for_join(prev_text: str, next_text: str) -> str:
    if not prev_text or not next_text:
        return ""
    if CJK_RE.match(prev_text[-1]) or CJK_RE.match(next_text[0]):
        return ""
    # Prefix hyphen kept at line end (e.g. 're-' + 'instantiate') must join as 're-instantiate', never 're- instantiate'.
    if prev_text.endswith(("-", "\xad")) and next_text[0].islower():
        return ""
    return " "


def reattach_drop_caps(items: list[dict[str, Any]]) -> None:
    """Reattach a trailing standalone capital letter glued onto a heading block back to the next line's word.

    Typical IEEE drop-cap / small-caps layout: PDF puts 'D' in a block after '1 INTRODUCTION' and the
    rest of the word 'ICHOTOMOUS' (small-caps) in the next block. Without this, heading becomes
    '1 INTRODUCTION D' and body sentence becomes 'ICHOTOMOUS...' (losing 'D').
    items: list of dicts with keys 'lines' [(text, bbox)], 'text', 'bbox' — mutated in place.
    """
    pending: list[tuple[str, float, float, float]] = []  # letter, top_y0, x1_right, src_index
    for bi, it in enumerate(items):
        lns = it.get("lines") or []
        if len(lns) < 2:
            continue
        last_text = (lns[-1][0] or "").strip()
        last_b = lns[-1][1]
        prev_b = lns[-2][1]
        if re.fullmatch(r"[A-Z]", last_text) and (float(last_b[1]) - float(prev_b[3])) > 3.0:
            top_y0 = float(last_b[1])
            pending.append((last_text, top_y0, float(last_b[2]), bi))
            kept = lns[:-1]
            it["lines"] = kept
            it["text"] = merge_lines_text([(t, max(10.0, b[3] - b[1])) for t, b in kept])
            nb = list(it["bbox"])
            nb[3] = max(float(b[3]) for _, b in kept)
            it["bbox"] = nb

    for letter, top_y0, x_right, src_bi in pending:
        best_j = None
        best_x = None
        for j, it in enumerate(items):
            if j == src_bi:
                continue
            lns = it.get("lines") or []
            if not lns:
                continue
            first_text = (lns[0][0] or "").strip()
            fb = lns[0][1]
            fx0 = float(fb[0])
            if abs(float(fb[1]) - top_y0) > 6.0:
                continue
            if not (-2.0 <= fx0 - x_right <= 30.0):
                continue
            fw = first_text.split()[0] if first_text.split() else ""
            if not re.match(r"^[A-Z]{4,}", fw):
                continue
            if best_x is None or fx0 < best_x:
                best_x = fx0
                best_j = j
        if best_j is not None:
            it2 = items[best_j]
            fw, rest = (it2["text"].split(" ", 1) + [""])[:2] if " " in it2["text"] else (it2["text"], "")
            merged_first = letter.upper() + fw.lower()  # e.g. 'D' + 'ichotomous' -> 'Dichotomous'
            it2["text"] = (merged_first + (" " + rest if rest else "")).strip()


def merge_lines_text(lines: list[tuple[str, float]]) -> str:
    """Join lines within a PDF block, removing soft line-break hyphens."""
    out = ""
    for idx, (raw, line_height) in enumerate(lines):
        piece = re.sub(r"[\r\n\t]+", " ", (raw or "").replace("\x00", "")).strip()
        if not piece:
            continue
        if not out:
            out = piece
            continue
        prev_line = lines[idx - 1][0].strip() if idx > 0 else ""
        if should_dehyphenate(prev_line, piece) or out.endswith("\xad"):
            if out.endswith("\xad") or out.endswith("-"):
                out = out[:-1]
            out += piece
        else:
            out += connector_for_join(out, piece) + piece
    return out.strip()


def _weighted_median(pairs: list[tuple[float, float]]) -> float:
    if not pairs:
        return 0.0
    s = sorted(pairs, key=lambda x: x[0])
    total = sum(max(0.0, w) for _, w in s)
    if total <= 0:
        return s[len(s) // 2][0]
    acc = 0.0
    for v, w in s:
        acc += max(0.0, w)
        if acc >= total * 0.5:
            return float(v)
    return float(s[-1][0])


_BULLET_ONLY_RE = re.compile(r"[•●▪◦·∗*†‡]+")


def _detect_column_gutter_centers(recs: list[dict[str, Any]], pw: float) -> list[float]:
    """Detect vertical column-gutter centers (x positions) from ink-crossing density.

    On a two-column page almost no text line crosses the narrow gutter band between columns,
    whereas columns' interiors are crossed by dozens of lines. Used to forbid merging adjacent
    justified words across the inter-column gutter even when the gap (10-14pt) is word-sized.
    """
    if len(recs) < 16 or pw <= 40:
        return []
    x_lo = int(pw * 0.20)
    x_hi = int(pw * 0.80)
    if x_hi <= x_lo + 4:
        return []
    cross: dict[int, int] = {}
    for x in range(x_lo, x_hi + 1):
        c = 0
        for r in recs:
            b = r["bbox"]
            if b[0] + 3.0 < x < b[2] - 3.0:
                c += 1
        cross[x] = c
    centers: list[float] = []

    def _scan_band(lo: float, hi: float) -> None:
        ilo, ihi = int(lo), int(hi)
        ref_vals = [cross[x] for x in range(int(lo) - 30, int(lo) - 10) if x in cross] + [
            cross[x] for x in range(int(hi) + 10, int(hi) + 30) if x in cross
        ]
        if not ref_vals:
            return
        ref = float(statistics.median(ref_vals))
        if ref < 14.0:
            return
        thresh = max(2.0, 0.18 * ref)
        low_xs = [x for x in range(ilo, ihi + 1) if cross.get(x, 999) <= thresh]
        if not low_xs:
            return
        runs: list[list[int]] = []
        for x in low_xs:
            if runs and x - runs[-1][-1] <= 2:
                runs[-1].append(x)
            else:
                runs.append([x])
        # Pick the run closest to band center that is at least 3pt wide.
        band_mid = 0.5 * (lo + hi)
        cands = [rn for rn in runs if len(rn) >= 3]
        if not cands:
            return
        best_run = min(cands, key=lambda rn: abs(sum(rn) / len(rn) - band_mid))
        centers.append(0.5 * (best_run[0] + best_run[-1]))

    _scan_band(pw * 0.40, pw * 0.60)
    # Optional side gutters for 3-column layouts (only when primary gutter exists).
    if centers:
        _scan_band(pw * 0.23, pw * 0.35)
        _scan_band(pw * 0.65, pw * 0.77)
    return centers


def merge_visual_line_dicts(
    indexed_lines: list[tuple[int, int, dict]],
    img_bboxes: list[Any] | None = None,
    page_width: float | None = None,
) -> list[dict[str, Any]]:
    """Merge PyMuPDF line fragments that belong to ONE physical visual line on the page.

    LaTeX/PDF producers often split sub/superscript runs (e.g. F, superscript x, subscript beta)
    into separate `line` objects and even separate `block` objects; justified narrow columns also
    get split word-by-word when stretched inter-word spaces exceed PyMuPDF's space threshold.
    Left unmerged they cause math misclassification, scrambled word order, split block rects and
    orphaned unredacted English words. Cross-column merging is prevented by detected gutter bands.
    Each returned dict has: text, bbox (tight over non-space spans), origin_y, spans, owner_bi, member_keys.
    """
    recs: list[dict[str, Any]] = []
    for bi, lno, l in indexed_lines:
        d = l.get("dir", (1, 0))
        if abs(d[1] if isinstance(d, (list, tuple)) and len(d) > 1 else 0.0) > 0.05:
            continue
        spans = l.get("spans", [])
        nsp = [s for s in spans if s.get("text", "").strip()]
        if not nsp:
            continue
        chars_n = sum(len(s.get("text", "").strip()) for s in nsp)
        main_sp = max(nsp, key=lambda s: (len(s.get("text", "").strip()), float(s.get("size", 10.0))))
        oy = float(main_sp.get("origin", (0, l["bbox"][3]))[1])
        fs = float(main_sp.get("size", 10.0))
        x0 = min(float(s["bbox"][0]) for s in nsp)
        y0 = min(float(s["bbox"][1]) for s in nsp)
        x1 = max(float(s["bbox"][2]) for s in nsp)
        y1 = max(float(s["bbox"][3]) for s in nsp)
        txt_joined = re.sub(r"\s+", " ", "".join(s.get("text", "") for s in nsp)).strip()
        recs.append({
            "bi": int(bi), "lno": int(lno), "nsp": nsp, "chars_n": chars_n,
            "oy": oy, "fs": fs, "bbox": [x0, y0, x1, y1], "txt": txt_joined,
        })

    img_rects: list[Any] = []
    for b in (img_bboxes or []):
        try:
            ir = pymupdf.Rect(b)
            if ir.width >= 3 and ir.height >= 3:
                img_rects.append(ir)
        except Exception:
            continue

    def _center_in_img(x0: float, y0: float, x1: float, y1: float) -> bool:
        if not img_rects:
            return False
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        return any(ir.x0 - 4 <= cx <= ir.x1 + 4 and ir.y0 - 4 <= cy <= ir.y1 + 4 for ir in img_rects)

    for r in recs:
        rb = r["bbox"]
        r["in_img"] = _center_in_img(rb[0], rb[1], rb[2], rb[3])

    pw_eff = float(page_width or (max(r["bbox"][2] for r in recs) if recs else 595.0))
    gutter_centers = _detect_column_gutter_centers(recs, pw_eff)
    ink_min_x0 = min(r["bbox"][0] for r in recs) if recs else 0.0
    ink_max_x1 = max(r["bbox"][2] for r in recs) if recs else pw_eff
    ink_mid_x = 0.5 * (ink_min_x0 + ink_max_x1)

    def _sec_num_text_ok(txt: str) -> bool:
        t = (txt or "").strip()
        if re.fullmatch(r"\d+(?:\.\d+)+\.?", t):
            return True
        return bool(re.fullmatch(r"\d{1,2}\.?", t))

    # Step 1: group fragments into horizontal baseline bands.
    # Horizontally disjoint fragments (different words/columns) must share nearly the exact baseline (<=1.3pt);
    # only horizontally overlapping fragments (sub/superscripts) get the larger ~3pt vertical-offset tolerance.
    # Pick the closest-dy group rather than first-match so a foreign column's baseline never steals a digit.
    baseline_groups: list[dict[str, Any]] = []
    for r in sorted(recs, key=lambda x: (x["oy"], x["bbox"][0])):
        best_bg = None
        best_bg_diff = float("inf")
        for g in baseline_groups:
            dy = abs(r["oy"] - g["oy"])
            if dy > max(2.5, 0.32 * max(r["fs"], g["fs"])):
                continue
            x_near = any(
                min(r["bbox"][2], m["bbox"][2]) - max(r["bbox"][0], m["bbox"][0]) >= 1.2
                for m in g["members"]
            )
            eff_tol = max(2.5, 0.32 * max(r["fs"], g["fs"])) if x_near else 1.3
            if dy <= eff_tol and dy < best_bg_diff:
                best_bg = g
                best_bg_diff = dy
        if best_bg is None:
            baseline_groups.append({"oy": r["oy"], "fs": r["fs"], "members": [r]})
        else:
            best_bg["members"].append(r)
            best_bg["oy"] = _weighted_median([(m["oy"], m["chars_n"]) for m in best_bg["members"]])
            best_bg["fs"] = _weighted_median([(m["fs"], m["chars_n"]) for m in best_bg["members"]])
    baseline_groups.sort(key=lambda g: g["oy"])

    # Step 2: within each baseline band sweep left-to-right and merge adjacent compatible fragments.
    # Swept in x order (not char-count order) so earlier words always merge into the left run first.
    clusters: list[dict[str, Any]] = []
    guard_xs_base = list(gutter_centers)
    if page_width is not None and page_width > 40:
        guard_xs_base.append(0.5 * pw_eff)
    elif len(recs) < 16:
        guard_xs_base.append(ink_mid_x)

    def _new_cl(r: dict[str, Any]) -> dict[str, Any]:
        rb = r["bbox"]
        return {
            "members": [r], "chars_n": r["chars_n"], "oy": r["oy"], "fs": r["fs"],
            "bbox": list(rb), "left_txt": r["txt"], "left_x0": rb[0], "in_img": bool(r.get("in_img")),
        }

    def _extend_cl(cur: dict[str, Any], r: dict[str, Any]) -> None:
        rb = r["bbox"]
        cur["members"].append(r)
        cur["chars_n"] += r["chars_n"]
        cur["in_img"] = bool(cur.get("in_img")) or bool(r.get("in_img"))
        if rb[0] < cur.get("left_x0", rb[0]):
            cur["left_txt"] = r["txt"]
            cur["left_x0"] = rb[0]
        cur["bbox"] = [
            min(cur["bbox"][0], rb[0]), min(cur["bbox"][1], rb[1]),
            max(cur["bbox"][2], rb[2]), max(cur["bbox"][3], rb[3]),
        ]
        cur["oy"] = _weighted_median([(m["oy"], m["chars_n"]) for m in cur["members"]])
        cur["fs"] = _weighted_median([(m["fs"], m["chars_n"]) for m in cur["members"]])

    for bg in baseline_groups:
        recs_x = sorted(bg["members"], key=lambda x: (x["bbox"][0], -x["chars_n"]))
        cur: dict[str, Any] | None = None
        for r in recs_x:
            if cur is None:
                cur = _new_cl(r)
                continue
            rb = r["bbox"]
            cb = cur["bbox"]
            dy = abs(r["oy"] - cur["oy"])
            h_cl = max(0.5, cb[3] - cb[1])
            h_r = max(0.5, rb[3] - rb[1])
            y_ov = min(rb[3], cb[3]) - max(rb[1], cb[1])
            can_try = dy <= max(2.5, 0.40 * max(r["fs"], cur["fs"])) and y_ov >= 0.40 * min(h_r, h_cl)
            x_ok = False
            if can_try:
                h_ov = min(rb[2], cb[2]) - max(rb[0], cb[0])
                w_min = max(1.0, min(rb[2] - rb[0], cb[2] - cb[0]))
                # Horizontal gap interval between left piece and right piece.
                if rb[0] <= cb[0]:
                    gap_l, gap_r = rb[2], cb[0]
                else:
                    gap_l, gap_r = cb[2], rb[0]
                hgap = max(0.0, gap_r - gap_l)
                fs_max = max(r["fs"], cur["fs"])
                fs_min = max(0.5, min(r["fs"], cur["fs"]))
                # A gap crosses a gutter/guard line if the guard x lies inside (or on boundary of) the gap.
                crosses_gutter = hgap > 0.0 and any((gap_l - 0.2) < gx < (gap_r + 0.2) for gx in guard_xs_base)
                left_txt = r["txt"] if rb[0] < cb[0] else cur.get("left_txt", "")

                if h_ov >= 1.2:
                    # Horizontal overlap on a shared baseline is ALWAYS the same physical line (never a
                    # separate column). In an x-sorted sweep, also merge tail fragments whose left edge
                    # lands inside (or right at) the current cluster's right edge — this covers math runs
                    # whose ink bbox overlaps the preceding glyph advance (e.g. "i denotes" after a subscript).
                    tail_touch = cb[0] - 1.0 <= rb[0] <= cb[2] + 1.5 and dy <= max(2.0, 0.3 * max(r["fs"], cur["fs"]))
                    x_ok = (abs(rb[0] - cb[0]) <= 60.0 or h_ov >= 0.30 * w_min or tail_touch)
                else:
                    x_ok = abs(rb[0] - cb[0]) <= 20.0 and hgap <= 8.0 and not crosses_gutter and (
                        not (r.get("in_img") or cur.get("in_img")) or hgap <= 3.0
                    )
                    if not x_ok and dy <= 1.2 and not crosses_gutter and fs_max / fs_min <= 1.4:
                        dotted = bool(re.fullmatch(r"\d+(?:\.\d+)+\.?", left_txt.strip()))
                        if _sec_num_text_ok(left_txt) and hgap <= (18.0 if dotted else 12.5) and abs(rb[0] - cb[0]) <= 45.0:
                            x_ok = True
                    if not x_ok:
                        # Justified inter-word stretch: one `line` per word on identical baseline.
                        is_bullet_frag = bool(
                            _BULLET_ONLY_RE.fullmatch(left_txt.strip()) or _BULLET_ONLY_RE.fullmatch(r["txt"].strip())
                        )
                        size_ok = is_bullet_frag or (fs_max / fs_min <= 1.35)
                        dy_tight = abs(r["oy"] - cur["oy"]) <= max(1.5, 0.20 * fs_max)
                        max_hgap = max(21.0, 2.2 * fs_max)
                        near_img = bool(r.get("in_img") or cur.get("in_img"))
                        if (
                            size_ok
                            and dy_tight
                            and hgap <= max_hgap
                            and y_ov >= 0.25 * min(h_r, h_cl)
                            and not crosses_gutter
                            and not near_img
                        ):
                            x_ok = True
                    if not x_ok:
                        # Inline math island (fraction + sum glyph with its own sub/super origin) can split
                        # one visual text row into two prose fragments separated by a 8-32pt gap on the
                        # exact same baseline. Bridge only when the right side continues in English words
                        # (never equation numbers "(14)") and no column gutter lies in the gap.
                        has_prose_right = bool(re.search(r"[A-Za-z]{2,}", r["txt"]))
                        is_eq_num_right = bool(re.fullmatch(r"[,;\s]*\(\d+\)[.,;]?", r["txt"].strip()))
                        if (
                            has_prose_right
                            and not is_eq_num_right
                            and dy <= 2.4
                            and 8.0 < hgap <= 32.0
                            and not crosses_gutter
                            and not (r.get("in_img") or cur.get("in_img"))
                        ):
                            x_ok = True
            if x_ok:
                _extend_cl(cur, r)
            else:
                clusters.append(cur)
                cur = _new_cl(r)
        if cur is not None:
            clusters.append(cur)

    out: list[dict[str, Any]] = []
    for cl in clusters:
        spans_flat: list[dict[str, Any]] = []
        for m in cl["members"]:
            spans_flat.extend(m["nsp"])
        # Deduplicate identical spans that occasionally repeat in PDF content streams.
        uniq: dict[tuple, dict] = {}
        for s in spans_flat:
            k = (round(float(s["bbox"][0]), 2), round(float(s["bbox"][1]), 2), round(float(s["bbox"][2]), 2), s.get("text", "").strip())
            uniq.setdefault(k, s)
        all_sp = list(uniq.values())
        all_sp.sort(key=lambda s: (round(float(s["bbox"][0]), 2), -float(s.get("size", 10.0)), float(s.get("origin", (0, 0))[1])))

        atoms: list[list[dict]] = []
        atom_x1 = -1e9
        for s in all_sp:
            sx0 = float(s["bbox"][0])
            sx1 = float(s["bbox"][2])
            if atoms and sx0 <= atom_x1 + 0.9:
                atoms[-1].append(s)
                atom_x1 = max(atom_x1, sx1)
            else:
                atoms.append([s])
                atom_x1 = sx1

        text_parts: list[str] = []
        merged_spans: list[dict] = []
        prev_atom_x1 = -1e9
        for atom in atoms:
            oys_a = [float(s.get("origin", (0, 0))[1]) for s in atom]
            if max(oys_a) - min(oys_a) <= 1.2:
                # Same baseline: order left-to-right by x (small-caps initial caps have larger font size
                # than following small-cap letters — sorting by -size scrambles 'TECHNICAL REPORT'!).
                ordered_a = sorted(atom, key=lambda s: (float(s["bbox"][0]), -float(s.get("size", 10.0))))
            else:
                # Cross-baseline atom: base glyph before its superscript/subscript.
                ordered_a = sorted(atom, key=lambda s: (-float(s.get("size", 10.0)), float(s["bbox"][0])))
            a_x0 = min(float(s["bbox"][0]) for s in atom)
            a_x1 = max(float(s["bbox"][2]) for s in atom)
            atxt_parts: list[str] = []
            for s in ordered_a:
                raw_s = s.get("text", "") or ""
                piece = raw_s.strip()
                if not piece:
                    continue
                if atxt_parts and raw_s[:1].isspace():
                    atxt_parts.append(" ")
                atxt_parts.append(piece)
            atxt = "".join(atxt_parts)
            if text_parts:
                text_parts.append(" " if (a_x0 - prev_atom_x1) >= 0.8 else "")
            text_parts.append(atxt)
            merged_spans.extend(ordered_a)
            prev_atom_x1 = max(prev_atom_x1, a_x1)

        text = re.sub(r"\s+", " ", "".join(text_parts)).strip()
        if not text:
            continue
        owner_counts: Counter[int] = Counter()
        for m in cl["members"]:
            owner_counts[m["bi"]] += sum(len(s.get("text", "").strip()) for s in m["nsp"])
        owner_bi = sorted(owner_counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        mkeys = sorted({(m["bi"], m["lno"]) for m in cl["members"]})
        nb = [
            min(float(s["bbox"][0]) for s in all_sp),
            min(float(s["bbox"][1]) for s in all_sp),
            max(float(s["bbox"][2]) for s in all_sp),
            max(float(s["bbox"][3]) for s in all_sp),
        ]
        sizes_ns = sorted(float(s.get("size", 10.0)) for s in all_sp)
        # Tight per-fragment boxes (never hull across an inline math gap) for exact text-only redaction.
        mem_boxes = sorted([list(m["bbox"]) for m in cl["members"]], key=lambda b: (round(b[0], 2), round(b[1], 2)))
        merged_mem: list[list[float]] = []
        for mb in mem_boxes:
            if merged_mem and mb[0] <= merged_mem[-1][2] + 0.6 and (min(mb[3], merged_mem[-1][3]) - max(mb[1], merged_mem[-1][1])) > 0:
                pv = merged_mem[-1]
                merged_mem[-1] = [min(pv[0], mb[0]), min(pv[1], mb[1]), max(pv[2], mb[2]), max(pv[3], mb[3])]
            else:
                merged_mem.append(list(mb))
        out.append({
            "text": text,
            "bbox": nb,
            "origin_y": float(cl["oy"]),
            "size": float(sizes_ns[len(sizes_ns) // 2]) if sizes_ns else float(cl["fs"]),
            "spans": merged_spans,
            "owner_bi": owner_bi,
            "member_keys": mkeys,
            "member_bboxes": merged_mem,
        })
    # Sort by baseline (origin_y) first, never by box top (superscripts/bullets shift box tops).
    out.sort(key=lambda d: (d["owner_bi"], round(d["origin_y"], 1), d["bbox"][0]))
    return out


def compute_figure_zones_for_lines(image_bboxes: list[Any], lines: list[dict[str, Any]], pw: float, ph: float) -> list[list[float]]:
    """Figure tile cluster zones bounded by captions (same geometry rule as layout_service)."""
    img_rects = []
    for b in image_bboxes:
        try:
            r = pymupdf.Rect(b)
        except Exception:
            continue
        if r.width >= 3 and r.height >= 3:
            img_rects.append(r)
    clusters: list[pymupdf.Rect] = []
    for r in sorted(img_rects, key=lambda x: (round(x.y0), x.x0)):
        merged = False
        for i, c in enumerate(clusters):
            if not (pymupdf.Rect(c.x0 - 70, c.y0 - 70, c.x1 + 70, c.y1 + 70) & r).is_empty:
                clusters[i] = c | r
                merged = True
                break
        if not merged:
            clusters.append(pymupdf.Rect(r))
    changed = True
    while changed:
        changed = False
        for i in range(len(clusters)):
            for j in range(i + 1, len(clusters)):
                if not (pymupdf.Rect(clusters[i].x0 - 70, clusters[i].y0 - 70, clusters[i].x1 + 70, clusters[i].y1 + 70) & clusters[j]).is_empty:
                    clusters[i] = clusters[i] | clusters[j]
                    clusters.pop(j)
                    changed = True
                    break
            if changed:
                break
    clusters = [c for c in clusters if c.width >= 60 and c.height >= 30]
    caption_tops = [l["bbox"][1] for l in lines if FIG_CAPTION_TOP_RE.match(l.get("text", "")) and l.get("size", 10.0) < 12]
    zones: list[list[float]] = []
    for c in clusters:
        cap_below = [cy for cy in caption_tops if cy >= c.y1 - 10]
        z_bot = (min(cap_below) - 1.5) if cap_below else min(ph - 20, c.y1 + 36)
        xpad = 45.0 if c.width > 320 else 20.0
        zr = pymupdf.Rect(max(8.0, c.x0 - xpad), max(18.0, c.y0 - 42.0), min(pw - 8.0, c.x1 + xpad), max(c.y1 + 4, z_bot))
        for _ in range(2):
            for l in lines:
                lr = pymupdf.Rect(l["bbox"])
                if FIG_CAPTION_TOP_RE.match(l.get("text", "")) or len(l.get("text", "")) > 48 or l.get("size", 10.0) > 10.5:
                    continue
                if (zr.x0 - 26 <= lr.x0 and lr.x1 <= zr.x1 + 26) and (zr.y0 - 14 <= lr.y0 and lr.y1 <= z_bot + 1.0):
                    zr = zr | lr
        cap_below2 = [cy for cy in caption_tops if cy >= zr.y0 + 10]
        zb = (min(cap_below2) - 1.5) if cap_below2 else z_bot
        zr.y1 = max(c.y1, min(zr.y1, zb))
        zones.append([float(zr.x0), float(zr.y0), float(zr.x1), float(zr.y1)])
    return zones


def split_reference_spans(full_text: str) -> list[tuple[int, int, str]]:
    """Split a bibliography draft into individual bibliographic entries at [n] / [Author, year] labels."""
    text = full_text or ""
    if not text.strip():
        return []
    cuts: list[int] = [0]
    for m in REF_LABEL_ANY_RE.finditer(text):
        pos = m.start()
        if pos > 0 and text[pos - 1].isspace() and (not cuts or pos > cuts[-1]):
            cuts.append(pos)
    cuts.append(len(text))
    spans: list[tuple[int, int, str]] = []
    for i in range(len(cuts) - 1):
        a, b = cuts[i], cuts[i + 1]
        seg = text[a:b]
        if not seg.strip():
            continue
        ls = len(seg) - len(seg.lstrip())
        a2 = a + ls
        b2 = a + len(seg.rstrip())
        spans.append((a2, b2, text[a2:b2].strip()))
    return spans or [(0, len(text), text.strip())]


def is_formula_text(text: str, font_name: str, font_size: float, body_font: float) -> bool:
    if has_prose_clause_markers(text):
        return False
    lowered_font = font_name.lower()
    if any(h in lowered_font for h in MATH_FONT_HINTS) and len(text) < 300:
        # Avoid treating body text rendered in symbol fallback as formula without symbols.
        if re.search(r"[=<>±×÷∑∫√≤≥α-ωΑ-Ω]", text) or font_size < body_font * 0.9:
            return True
    symbols = len(re.findall(r"[=<>±×÷∑∫√≤≥≠α-ωΑ-Ω∂∇∈]", text))
    words = re.findall(r"[A-Za-z]{3,}", text)
    if len(text) <= 140 and ("=" in text or symbols >= 3) and len(words) <= 5:
        return True
    if re.match(r"^\s*\(?\d{1,3}\)?\s*$", text):
        return True
    return False


def is_heading_line_dict(ml: dict, body_font: float) -> bool:
    t = (ml.get("text") or "").strip()
    if not t or len(t) > 100 or t.endswith((".", ",", ";")):
        return False
    if re.fullmatch(r"\d+(?:\.\d+)*\.?", t) or not re.search(r"[A-Za-z]{2,}", t):
        return False
    if CAPTION_RE.match(t) or CAPTION_LOOSE_RE.match(t):
        return False
    sz = float(ml.get("size") or body_font)
    if REF_HEADING_RE.match(t) or NUMBERED_HEADING_RE.match(t):
        return True
    tail_txt = re.sub(r"^\s*\d+(?:\.\d+)*\.?\s*", "", t)
    if SECTION_HEADING_RE.match(t) and len(t) < 110 and sz >= body_font * 0.97 and tail_txt and tail_txt[0].isupper():
        return True
    if sz >= body_font * 1.16 and len(re.findall(r"[A-Za-z]{4,}", t)) <= 12 and not LIST_RE.match(t):
        return True
    return False


def is_heading_block(block: RawBlock, body_font: float, page_number: int, is_first_large: bool) -> bool:
    text = block.text.strip()
    if not text or len(text) > 200:
        return False
    if re.fullmatch(r"\d+(?:\.\d+)*\.?", text):
        return False
    if REF_HEADING_RE.match(text) or APPENDIX_HEADING_RE.match(text):
        return True
    if SECTION_HEADING_RE.match(text) and len(text) < 110 and not text.endswith(".") and block.font_size >= body_font * 0.95:
        return True
    if NUMBERED_HEADING_RE.match(text) and not block.bold and len(text) > 90:
        return False
    if NUMBERED_HEADING_RE.match(text):
        return True
    if page_number == 1 and is_first_large:
        return True
    if block.font_size >= body_font * 1.16 and not text.endswith("."):
        return True
    if block.bold and block.font_size >= body_font * 1.02 and len(text) < 110 and not text.endswith("."):
        return True
    return False


def order_page_blocks(blocks: list[RawBlock], page_width: float) -> list[RawBlock]:
    if not blocks:
        return []

    def col_of(b: RawBlock) -> int:
        w = b.width
        if b.x0 < page_width * 0.47 and b.x1 <= page_width * 0.57 and w < page_width * 0.53:
            return 0
        if b.x0 >= page_width * 0.43 and b.x1 > page_width * 0.53 and w < page_width * 0.53:
            return 1
        return -1

    cols = [col_of(b) for b in blocks]
    lefts = [b for b, c in zip(blocks, cols) if c == 0]
    rights = [b for b, c in zip(blocks, cols) if c == 1]
    is_two_col = (
        len(lefts) >= 2
        and len(rights) >= 2
        and abs(statistics.median(b.x0 for b in lefts) - statistics.median(b.x0 for b in rights))
        > page_width * 0.2
    )
    if not is_two_col:
        return sorted(blocks, key=lambda b: (b.y0, b.x0))

    seps = [
        b
        for b in blocks
        if b.width >= page_width * 0.62 and b.x0 <= page_width * 0.22 and b.x1 >= page_width * 0.78
    ]
    sep_ys = sorted(b.cy for b in seps)
    keyed: list[tuple[tuple[float, int, float, float], RawBlock]] = []
    for b, c in zip(blocks, cols):
        is_sep = any(b is s for s in seps)
        if is_sep:
            band = sum(1 for y in sep_ys if y < b.cy - 0.01) + 0.5
            rank = 0
        else:
            band = float(sum(1 for y in sep_ys if y < b.cy))
            rank = 0 if c in (0, -1) else 1
        keyed.append(((band, rank, b.y0, b.x0), b))
    keyed.sort(key=lambda item: item[0])
    return [b for _, b in keyed]


def parse_pdf(
    pdf_path: str | Path,
    filename_stem: str = "document",
    preserve_references: bool = True,
) -> ParsedDocument:
    doc = pymupdf.open(str(pdf_path))
    try:
        if doc.needs_pass and not doc.authenticate(""):
            raise ValueError("PDF_ENCRYPTED")
        if not doc.is_pdf:
            raise ValueError("NOT_A_PDF")
        page_count = len(doc)
        if page_count == 0:
            raise ValueError("PDF_EMPTY")

        meta = doc.metadata or {}
        toc_raw: list[list[Any]] = []
        try:
            toc_raw = doc.get_toc(simple=True) or []
        except Exception:
            toc_raw = []

        # Pass 1: sample pages for running header/footer patterns and base font size.
        sample_indices = (
            list(range(page_count))
            if page_count <= 30
            else sorted(set(int(i * page_count / 30) for i in range(30)))
        )
        top_counts: Counter[str] = Counter()
        bottom_counts: Counter[str] = Counter()
        font_sizes: list[float] = []

        for idx in sample_indices:
            page = doc.load_page(idx)
            h = float(page.rect.height) or 842.0
            d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
            seen_top: set[str] = set()
            seen_bottom: set[str] = set()
            for blk in d.get("blocks", []):
                if blk.get("type") != 0:
                    continue
                lines_txt = []
                for line in blk.get("lines", []):
                    spans = line.get("spans", [])
                    line_text = "".join(s.get("text", "") for s in spans).strip()
                    lines_txt.append(line_text)
                    for s in spans:
                        size = float(s.get("size", 10))
                        t = s.get("text", "").strip()
                        if t and 4 <= size <= 40:
                            font_sizes.extend([size] * min(len(t), 80))
                non_empty_lines = [x for x in lines_txt if x.strip()]
                text = " ".join(non_empty_lines).strip()
                if not text:
                    continue
                bbox = blk.get("bbox", (0, 0, 0, 0))
                norm = normalize_running(text)
                # Running headers/footers are short (1-2 lines, <= 140 chars); multi-line body
                # paragraphs near margins must NEVER be treated as running headers.
                if bbox[1] < h * 0.09 and len(norm) >= 3 and len(non_empty_lines) <= 2 and len(text) <= 140:
                    seen_top.add(norm)
                if bbox[3] > h * 0.91 and len(norm) >= 3 and len(non_empty_lines) == 1 and len(text) <= 120:
                    seen_bottom.add(norm)
            for item in seen_top:
                top_counts[item] += 1
            for item in seen_bottom:
                bottom_counts[item] += 1

        body_font = statistics.median(font_sizes) if font_sizes else 10.0
        threshold = max(2, math.ceil(len(sample_indices) * 0.4)) if len(sample_indices) >= 3 else 99
        running_top = {k for k, v in top_counts.items() if v >= threshold}
        running_bottom = {k for k, v in bottom_counts.items() if v >= threshold}

        def _running_match(norm_val: str, pool: set[str]) -> bool:
            if not norm_val:
                return False
            if norm_val in pool:
                return True
            # Multi-part headers share one PDF block in sampling ('Title Tech Report') but appear as
            # separate physical lines on pages: accept exact prefix/suffix component of the running text.
            nb = re.sub(r"\s*#+\s*$", "", norm_val).strip()
            if len(nb) < 8:
                return False
            for r in pool:
                rb = re.sub(r"\s*#+\s*$", "", r).strip()
                if len(rb) >= len(nb) and (rb.startswith(nb) or rb.endswith(nb)):
                    return True
            return False

        pages: list[ParsedPage] = []
        blocks_by_page: dict[int, list[RawBlock]] = {}
        page_first_body_id: dict[int, str] = {}
        in_references = False
        last_draft: ParagraphDraft | None = None
        last_body_draft: ParagraphDraft | None = None
        drafts: list[ParagraphDraft] = []

        for page_index in range(page_count):
            page_num = page_index + 1
            page = doc.load_page(page_index)
            w = float(page.rect.width) or 595.0
            h = float(page.rect.height) or 842.0
            raw_text = re.sub(r"[ \t]+", " ", page.get_text("text")).strip()
            try:
                has_visuals = len(page.get_images()) > 0 or len(page.get_drawings()) > 10
            except Exception:
                has_visuals = False

            extracted: list[RawBlock] = []
            cap_items: list[dict[str, Any]] = []
            d = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
            indexed_lines: list[tuple[int, int, dict]] = []
            for bi, blk in enumerate(d.get("blocks", [])):
                if blk.get("type") != 0:
                    continue
                for lno, l in enumerate(blk.get("lines", [])):
                    if any(s.get("text", "").strip() for s in l.get("spans", [])):
                        indexed_lines.append((bi, lno, l))
            try:
                img_bboxes = [info.get("bbox") for info in page.get_image_info() if info.get("bbox")]
            except Exception:
                img_bboxes = []
            mlines = merge_visual_line_dicts(indexed_lines, img_bboxes=img_bboxes, page_width=w)
            lines_by_bi: dict[int, list[dict]] = {}
            for ml in mlines:
                lines_by_bi.setdefault(ml["owner_bi"], []).append(ml)
            page_figure_zones = compute_figure_zones_for_lines(img_bboxes, mlines, w, h)

            for bi, blk in enumerate(d.get("blocks", [])):
                if blk.get("type") != 0:
                    continue
                m_ls = sorted(
                    lines_by_bi.get(bi, []),
                    key=lambda m: (round(float(m.get("origin_y") or m["bbox"][1]), 1), m["bbox"][0]),
                )
                if not m_ls:
                    continue
                # Split PyMuPDF blocks that glue section heading lines onto body lines into sub-blocks.
                sub_groups: list[list[dict]] = []
                sub_is_h: list[bool] = []
                for ml in m_ls:
                    mh = is_heading_line_dict(ml, body_font)
                    if mh:
                        t_ml = ml["text"].strip()
                        can_cont_prev_heading = (
                            sub_groups and sub_is_h[-1]
                            and not NUMBERED_HEADING_RE.match(t_ml)
                            and not REF_HEADING_RE.match(t_ml)
                            and not APPENDIX_HEADING_RE.match(t_ml)
                            and (ml["bbox"][1] - sub_groups[-1][-1]["bbox"][3]) <= body_font * 1.6
                            and abs(float(ml.get("size") or body_font) - float(sub_groups[-1][-1].get("size") or body_font)) <= 1.6
                        )
                        if can_cont_prev_heading:
                            sub_groups[-1].append(ml)
                        else:
                            sub_groups.append([ml])
                            sub_is_h.append(True)
                    elif sub_groups and not sub_is_h[-1]:
                        prev_ml = sub_groups[-1][-1]
                        pb, lb = prev_ml["bbox"], ml["bbox"]
                        is_margin_hf = (lb[1] < 46.0 or pb[1] < 46.0 or lb[3] > h - 40.0 or pb[3] > h - 40.0)
                        # Detect staggered column interleaving inside one PyMuPDF block (two labels on
                        # different nearby baselines, >90pt apart horizontally, vertically overlapping),
                        # without touching same-baseline table rows (|d_oy| <= 1.2) or numeric cells.
                        d_oy_sub = float(ml["origin_y"]) - float(prev_ml["origin_y"])
                        x_gap_far_sub = max(lb[0] - pb[2], pb[0] - lb[2])
                        gap_y_sub = lb[1] - pb[3]
                        staggered_col = (
                            d_oy_sub > 1.2
                            and x_gap_far_sub > 90.0
                            and gap_y_sub < body_font * 1.0
                            and not is_dense_numeric_data(ml["text"])
                            and not is_dense_numeric_data(prev_ml["text"])
                        )
                        if not is_margin_hf and not staggered_col:
                            sub_groups[-1].append(ml)
                        else:
                            sub_groups.append([ml])
                            sub_is_h.append(False)
                    else:
                        sub_groups.append([ml])
                        sub_is_h.append(False)

                for m_sub in sub_groups:
                    line_tuples: list[tuple[str, float]] = []
                    lines_tb: list[tuple[str, Any]] = []
                    span_font_chars: Counter[tuple[str, float, bool]] = Counter()
                    total_chars = 0
                    for line in m_sub:
                        spans = line.get("spans", [])
                        line_text = line["text"]
                        lb = line["bbox"]
                        line_h = float(lb[3]) - float(lb[1])
                        line_tuples.append((line_text, max(line_h, 10.0)))
                        lines_tb.append((line_text, tuple(float(v) for v in lb)))
                        for s in spans:
                            t = s.get("text", "").strip()
                            if not t:
                                continue
                            size = round(float(s.get("size", 10.0)), 1)
                            fname = str(s.get("font", ""))
                            flags = int(s.get("flags", 0))
                            bold = bool(flags & 16) or "bold" in fname.lower() or "black" in fname.lower()
                            span_font_chars[(fname, size, bold)] += len(t)
                            total_chars += len(t)
                    text = merge_lines_text(line_tuples)
                    if not text or total_chars == 0:
                        continue
                    bbox = [
                        min(l["bbox"][0] for l in m_sub), min(l["bbox"][1] for l in m_sub),
                        max(l["bbox"][2] for l in m_sub), max(l["bbox"][3] for l in m_sub),
                    ]

                    # Filter running headers, footers, standalone page numbers and side stamps.
                    norm = normalize_running(text)
                    n_lines = len(line_tuples)
                    short_single = n_lines <= 2 and len(text) <= 140
                    is_header_zone = (bbox[1] < 46.0) or (bbox[1] < h * 0.085 and short_single and len(text) <= 120)
                    is_footer_zone = (bbox[3] > h - 40.0) or (bbox[3] > h * 0.91 and n_lines == 1 and len(text) <= 120)
                    if is_header_zone and short_single and _running_match(norm, running_top):
                        continue
                    if is_footer_zone and n_lines == 1 and len(text) <= 120 and _running_match(norm, running_bottom):
                        continue
                    if (bbox[1] < 46.0 or bbox[3] > h - 40.0 or (bbox[3] > h * 0.92 and n_lines == 1)) and PAGE_NUMBER_RE.match(text):
                        continue
                    if bbox[2] - bbox[0] < 28 and bbox[3] - bbox[1] > 120 and (
                        bbox[2] < 40 or bbox[0] > w - 40
                    ):
                        continue
                    # Figure-internal label blocks (labels inside raster figure zones, handled inline by
                    # figure_labels pipeline) must never become body paragraphs or cross-page merge sources.
                    bcx, bcy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
                    if (
                        not CAPTION_RE.match(text)
                        and not CAPTION_LOOSE_RE.match(text)
                        and len(text) <= 240
                        and n_lines <= 8
                        and any(z[0] <= bcx <= z[2] and z[1] <= bcy <= z[3] for z in page_figure_zones)
                    ):
                        continue

                    main_style = span_font_chars.most_common(1)[0][0] if span_font_chars else ("", body_font, False)
                    blk_obj = RawBlock(
                        page_number=page_num,
                        text=text,
                        bbox=bbox,
                        font_size=main_style[1],
                        font_name=main_style[0],
                        bold=main_style[2],
                        has_visuals=has_visuals,
                    )
                    extracted.append(blk_obj)
                    cap_items.append({"lines": lines_tb, "text": text, "bbox": bbox, "block": blk_obj})

            if cap_items:
                reattach_drop_caps(cap_items)
                by_id = {id(d["block"]): d for d in cap_items}
                rebuilt: list[RawBlock] = []
                for b in extracted:
                    d = by_id.get(id(b))
                    if d is not None:
                        b.text = d["text"]
                        b.bbox = d["bbox"]
                    if b.text.strip():
                        rebuilt.append(b)
                extracted = rebuilt

            ordered_raw = order_page_blocks(extracted, w)
            ordered: list[RawBlock] = []
            for ob in ordered_raw:
                m_inline_ref = REF_INLINE_HEADING_RE.match(ob.text)
                if m_inline_ref:
                    head_txt = m_inline_ref.group(1).capitalize()
                    hh = min(max(9.0, ob.font_size * 1.15), max(9.0, (ob.bbox[3] - ob.bbox[1]) * 0.45))
                    head_b = RawBlock(
                        page_number=ob.page_number,
                        text=head_txt,
                        bbox=[ob.bbox[0], ob.bbox[1], min(ob.bbox[2], ob.bbox[0] + 95.0), ob.bbox[1] + hh],
                        font_size=ob.font_size,
                        font_name=ob.font_name,
                        bold=True,
                        kind="heading",
                    )
                    ordered.append(head_b)
                    ob.text = ob.text[m_inline_ref.end():].strip()
                    ob.bbox = [ob.bbox[0], ob.bbox[1] + hh, ob.bbox[2], max(ob.bbox[3], ob.bbox[1] + hh + 8.0)]
                if ob.text.strip():
                    ordered.append(ob)

            max_font_page1 = max((b.font_size for b in ordered), default=body_font)
            first_large_assigned = False
            body_char_count = 0
            nonfootnote_rank = 0
            left_tail_draft: ParagraphDraft | None = None
            right_prose_since_left = False

            for b in ordered:
                # Section state transitions.
                if REF_HEADING_RE.match(b.text):
                    b.kind = "heading"
                    in_references = True
                elif APPENDIX_HEADING_RE.match(b.text) or END_REF_SECTION_RE.match(b.text):
                    b.kind = "heading" if len(b.text) < 150 else "paragraph"
                    in_references = False
                else:
                    is_large_title = (
                        page_num == 1
                        and not first_large_assigned
                        and b.font_size >= max(body_font * 1.25, max_font_page1 * 0.94)
                        and b.y0 < h * 0.45
                        and len(b.text) < 300
                        and not NUMBERED_HEADING_RE.match(b.text)
                        and not SECTION_HEADING_RE.match(b.text)
                        and not CAPTION_RE.match(b.text)
                    )
                    if is_heading_block(b, body_font, page_num, is_large_title) and not (in_references and NEW_REF_LABEL_RE.match(b.text)):
                        b.kind = "heading" if not is_large_title else "title"
                        if is_large_title:
                            first_large_assigned = True
                    elif CAPTION_RE.match(b.text) or (
                        CAPTION_LOOSE_RE.match(b.text) and b.font_size < body_font * 0.94 and len(b.text) < 360
                    ):
                        b.kind = "caption"
                    elif is_dense_numeric_data(b.text) or is_pseudocode_statement(b.text):
                        # Pure numeric table rows and pseudocode assignment statements stay original.
                        b.kind = "formula"
                    elif looks_like_reference_entry(b.text) and (
                        _REF_AUTHOR_LABEL_RE.match(b.text) or re.match(r"^\s*\[\d{1,3}\]", b.text)
                    ) and (
                        in_references or _REF_AUTHOR_LABEL_RE.match(b.text) or re.search(r"\b(?:18|19|20)\d{2}\b", b.text)
                    ):
                        b.kind = "reference"
                    elif is_formula_text(b.text, b.font_name, b.font_size, body_font):
                        # Do not misclassify normal sentences containing '=' once.
                        if len(re.findall(r"[A-Za-z]{4,}", b.text)) <= 6 or len(b.text) < 90:
                            b.kind = "formula"
                        else:
                            b.kind = "paragraph"
                    elif in_references and not BIO_PARA_RE.match(b.text):
                        b.kind = "reference"
                    elif re.match(r"^\s*\[\d{1,3}\]\s+\S", b.text) and re.search(
                        r"\b(?:19|20)\d{2}\b", b.text
                    ):
                        b.kind = "reference"
                    elif b.font_size < body_font * 0.86 and b.y0 > h * 0.68 and len(b.text) > 15:
                        b.kind = "footnote"
                    elif LIST_RE.match(b.text):
                        b.kind = "list_item"
                    else:
                        b.kind = "paragraph"

                # Close bibliography state on genuine post-bibliography section headings (lettered appendix
                # like 'A Contributions', standard section headings, numbered body sections), never on
                # reference labels or year-bearing bibliographic entries.
                if in_references and not REF_HEADING_RE.match(b.text) and b.kind in ("heading", "title"):
                    t_strip = b.text.strip()
                    is_ref_start = bool(NEW_REF_LABEL_RE.match(t_strip) or re.match(r"^\s*\[\d{1,3}\]", t_strip))
                    has_year = bool(re.search(r"\b(?:18|19|20)\d{2}\b", t_strip))
                    if not is_ref_start:
                        if APPENDIX_HEADING_RE.match(t_strip) or END_REF_SECTION_RE.match(t_strip) or LETTERED_APPENDIX_RE.match(t_strip):
                            in_references = False
                        elif (SECTION_HEADING_RE.match(t_strip) or NUMBERED_HEADING_RE.match(t_strip)) and not has_year:
                            in_references = False

                if b.kind != "footnote":
                    nonfootnote_rank += 1
                body_char_count += len(b.text)
                # Attach trailing equation numbers to previous formula block on same page.
                if re.fullmatch(r"\(\d{1,3}\)", b.text.strip()) and last_draft is not None:
                    prev_seg = last_draft.last_segment
                    if (
                        prev_seg.page_number == b.page_number
                        and last_draft.kind == "formula"
                        and b.y0 - prev_seg.bbox[3] < body_font * 2
                    ):
                        prev_seg.text = prev_seg.text + "    " + b.text.strip()
                        prev_seg.bbox[2] = max(prev_seg.bbox[2], b.x1)
                        body_char_count -= len(b.text)
                        continue

                target_draft: ParagraphDraft | None = None
                connector = " "

                # Same-page paragraph merge.
                if (
                    last_draft is not None
                    and last_draft.last_segment.page_number == b.page_number
                    and b.kind in ("paragraph", "list_item", "reference")
                    and last_draft.kind == b.kind
                ):
                    prev_seg = last_draft.last_segment
                    gap = b.y0 - prev_seg.bbox[3]
                    prev_txt = prev_seg.text
                    prev_terminal = bool(re.search(r"[.!?。！？][\"'”’)\]]*$", prev_txt))
                    next_lower = bool(b.text and b.text[0].islower())
                    next_bullet = bool(LIST_RE.match(b.text))
                    next_new_ref = bool(NEW_REF_LABEL_RE.match(b.text) or re.match(r"^\s*\d{1,2}\.\s+", b.text))
                    align_ok = abs(b.x0 - prev_seg.bbox[0]) < 32 or b.x0 > prev_seg.bbox[0] - 8
                    # Never jump rightward across a large figure/column gutter to a distant block (>90pt to the
                    # right of the previous block's right edge); adjacent table cells (<90pt apart) still merge
                    # into full table rows so numeric-table preservation keeps working.
                    no_far_right_jump = (b.x0 - prev_seg.bbox[2]) <= 90.0

                    can_merge = False
                    if gap <= max(14.0, body_font * 1.5) and align_ok and no_far_right_jump:
                        if b.kind == "paragraph":
                            if not prev_terminal or next_lower or prev_txt.endswith(("-", "\xad", ",", ";")):
                                can_merge = True
                        elif b.kind == "list_item":
                            if not next_bullet and not prev_terminal:
                                can_merge = True
                        elif b.kind == "reference":
                            # A bibliography entry ends only at the next [n] / [Author, year] label
                            # (or section end), never at author initials like 'D.-P.' or 'James M.'.
                            if not next_new_ref and not NEW_REF_LABEL_RE.match(b.text):
                                can_merge = True

                    if can_merge:
                        target_draft = last_draft
                        if should_dehyphenate(prev_txt, b.text):
                            prev_seg.text = prev_txt.rstrip("-\xad")
                            connector = ""
                        else:
                            connector = connector_for_join(prev_txt, b.text)

                # Same-page cross-column continuation: bottom of left column flowing into top of right column.
                if target_draft is None and b.kind in ("paragraph", "list_item", "reference"):
                    b_is_right_col = (b.x0 >= w * 0.43 and b.x1 > w * 0.53 and b.width < w * 0.58)
                    if b_is_right_col and b.kind == "reference" and left_tail_draft is not None and not right_prose_since_left:
                        prev_seg_r = left_tail_draft.last_segment
                        next_new_ref_r = bool(NEW_REF_LABEL_RE.match(b.text) or re.match(r"^\s*\d{1,2}\.\s+", b.text))
                        if (
                            left_tail_draft.kind == "reference"
                            and prev_seg_r.page_number == b.page_number
                            and prev_seg_r.bbox[0] < w * 0.47
                            and prev_seg_r.bbox[3] > h * 0.60
                            and not next_new_ref_r
                            and not NEW_REF_LABEL_RE.match(b.text)
                            and len(prev_seg_r.text.strip()) >= 20
                        ):
                            target_draft = left_tail_draft
                            prev_txt_r = prev_seg_r.text
                            if should_dehyphenate(prev_txt_r, b.text):
                                prev_seg_r.text = prev_txt_r.rstrip("-\xad")
                                connector = ""
                            else:
                                connector = connector_for_join(prev_txt_r, b.text)
                    elif b_is_right_col and b.kind in ("paragraph", "list_item") and not right_prose_since_left and left_tail_draft is not None:
                        prev_seg_l = left_tail_draft.last_segment
                        prev_txt_l = prev_seg_l.text
                        prev_terminal_l = bool(re.search(r"[.!?。！？][\"'”’)\]]*$", prev_txt_l))
                        next_lower_l = bool(b.text and (b.text[0].islower() or CJK_RE.match(b.text[0])))
                        next_bullet_l = bool(LIST_RE.match(b.text))
                        next_new_ref_l = bool(NEW_REF_LABEL_RE.match(b.text) or re.match(r"^\s*\d{1,2}\.\s+", b.text))
                        left_tail_is_body = (
                            left_tail_draft.kind in ("paragraph", "list_item")
                            and prev_seg_l.page_number == b.page_number
                            and prev_seg_l.bbox[0] < w * 0.47
                            and prev_seg_l.bbox[2] <= w * 0.58
                            and prev_seg_l.bbox[3] > h * 0.66
                            and len(prev_txt_l.strip()) >= 30
                        )
                        if (
                            left_tail_is_body
                            and not next_bullet_l
                            and not next_new_ref_l
                            and not is_non_sentence_label(b.text)
                            and not is_table_header_list_row(b.text)
                            and b.text.count(" + ") < 2
                            and (not prev_terminal_l or prev_txt_l.endswith(("-", "\xad", ",")))
                            and (next_lower_l or prev_txt_l.endswith(("-", "\xad", ",", ";")))
                        ):
                            target_draft = left_tail_draft
                            if should_dehyphenate(prev_txt_l, b.text):
                                prev_seg_l.text = prev_txt_l.rstrip("-\xad")
                                connector = ""
                            else:
                                connector = connector_for_join(prev_txt_l, b.text)

                # Cross-page paragraph / sentence merge (never re-translate previous part).
                if target_draft is None and b.page_number > 1:
                    is_first_content = nonfootnote_rank == 1
                    if last_body_draft is not None and last_body_draft.last_segment.page_number == b.page_number - 1:
                        prev_txt = last_body_draft.last_segment.text
                        prev_terminal = bool(re.search(r"[.!?。！？][\"'”’)\]]*$", prev_txt))
                        next_bullet = bool(LIST_RE.match(b.text))
                        ends_comma_or_conj = bool(
                            prev_txt.endswith((",", ";", ":", "-", "\xad"))
                            or (prev_txt.split() and prev_txt.split()[-1].lower() in CONJUNCTIONS)
                        )
                        next_lower = bool(b.text and (b.text[0].islower() or CJK_RE.match(b.text[0])))
                        b_not_heading_like = (
                            b.kind in ("paragraph", "list_item")
                            and not next_bullet
                            and not NEW_REF_LABEL_RE.match(b.text)
                        )
                        prev_is_tail_body = not any(
                            d.order_index > last_body_draft.order_index
                            and d.kind in ("paragraph", "list_item")
                            and any(seg.page_number == b.page_number - 1 for seg in d.segments)
                            for d in drafts
                        )

                        if (
                            is_first_content
                            and b_not_heading_like
                            and prev_is_tail_body
                            and last_body_draft.kind in ("paragraph", "list_item")
                            and len(prev_txt.strip()) >= 30
                            and not is_non_sentence_label(b.text)
                            and not is_table_header_list_row(b.text)
                            and b.text.count(" + ") < 2
                            and (not prev_terminal or prev_txt.endswith(("-", "\xad", ",")))
                            and (next_lower or prev_txt.endswith(("-", "\xad", ",", ";")) or ends_comma_or_conj)
                        ):
                            target_draft = last_body_draft
                            if should_dehyphenate(prev_txt, b.text):
                                last_body_draft.last_segment.text = prev_txt.rstrip("-\xad")
                                connector = ""
                            else:
                                connector = connector_for_join(prev_txt, b.text)

                if target_draft is None:
                    target_draft = ParagraphDraft(
                        key=f"p{len(drafts) + 1}",
                        kind=b.kind,
                        order_index=len(drafts),
                        segments=[
                            Segment(
                                page_number=b.page_number,
                                text=b.text.strip(),
                                bbox=list(b.bbox),
                                connector_after="",
                            )
                        ],
                    )
                    drafts.append(target_draft)
                else:
                    # Close previous segment of this draft with proper connector to new page/block.
                    prev_seg = target_draft.segments[-1]
                    prev_seg.connector_after = connector
                    target_draft.segments.append(
                        Segment(
                            page_number=b.page_number,
                            text=b.text.strip(),
                            bbox=list(b.bbox),
                            connector_after="",
                        )
                    )

                if b.kind in ("paragraph", "list_item"):
                    last_body_draft = target_draft
                last_draft = target_draft
                blocks_by_page.setdefault(page_num, []).append(b)

                # Track left-column tail candidate and whether right-column prose has started in this column band.
                b_is_left_col = (b.x0 < w * 0.47 and b.x1 <= w * 0.57 and b.width < w * 0.58)
                b_is_right_col2 = (b.x0 >= w * 0.43 and b.x1 > w * 0.53 and b.width < w * 0.58)
                b_is_wide_sep = b.width >= w * 0.60
                if b.kind not in ("paragraph", "list_item", "reference") or b_is_wide_sep:
                    left_tail_draft = None
                    right_prose_since_left = False
                elif b.kind == "reference":
                    # Keep reference tail only if left column, else mark right side as seen.
                    if b_is_left_col:
                        left_tail_draft = target_draft
                        right_prose_since_left = False
                    elif b_is_right_col2:
                        right_prose_since_left = True
                    left_tail_draft = None
                    right_prose_since_left = False
                elif b_is_left_col:
                    left_tail_draft = target_draft
                    right_prose_since_left = False
                elif b_is_right_col2:
                    right_prose_since_left = True

            pages.append(
                ParsedPage(
                    page_number=page_num,
                    width=w,
                    height=h,
                    raw_text=raw_text,
                    body_chars=body_char_count,
                    has_visuals=has_visuals,
                )
            )

        # Determine paragraph-level text and sentence-level splits with page-local segments.
        paragraphs: list[ParsedParagraph] = []
        sentences: list[ParsedSentence] = []
        global_sentence_order = 0

        for draft in drafts:
            full_text = draft.full_text
            # Build char range map for each segment in full_text.
            seg_ranges: list[tuple[int, int, Segment]] = []
            cursor = 0
            for idx, seg in enumerate(draft.segments):
                seg_ranges.append((cursor, cursor + len(seg.text), seg))
                cursor += len(seg.text)
                if idx < len(draft.segments) - 1:
                    cursor += len(seg.connector_after)
            # full_text was .strip()ed; adjust if leading whitespace existed (segments are stripped so none).
            if not full_text:
                continue
            first_page = draft.segments[0].page_number
            last_page = draft.segments[-1].page_number
            paragraphs.append(
                ParsedParagraph(
                    key=draft.key,
                    page_number=first_page,
                    end_page_number=last_page,
                    kind=draft.kind,
                    order_index=draft.order_index,
                    source_text=full_text,
                    bbox=draft.segments[0].bbox,
                )
            )

            # Overall character extent per page in full_text.
            page_extents: dict[int, list[int]] = {}
            for rs, re_, seg in seg_ranges:
                if seg.page_number not in page_extents:
                    page_extents[seg.page_number] = [rs, re_]
                else:
                    page_extents[seg.page_number][0] = min(page_extents[seg.page_number][0], rs)
                    page_extents[seg.page_number][1] = max(page_extents[seg.page_number][1], re_)
            ordered_page_extents = sorted(
                ((pg, ext[0], ext[1]) for pg, ext in page_extents.items()),
                key=lambda item: item[1],
            )

            if draft.kind == "reference":
                spans = split_reference_spans(full_text)
            else:
                spans = split_sentences_with_spans(full_text, kind=draft.kind)
            for s_idx, (s, e, sent_text) in enumerate(spans):
                merged_pieces: list[tuple[int, str]] = []
                for pg, p_start, p_end in ordered_page_extents:
                    ov_s = max(s, p_start)
                    ov_e = min(e, p_end)
                    if ov_e <= ov_s:
                        continue
                    piece = full_text[ov_s:ov_e].strip()
                    if piece:
                        merged_pieces.append((pg, piece))
                if not merged_pieces:
                    merged_pieces = [(first_page, sent_text)]

                symbol_only_frag = (
                    draft.kind != "reference"
                    and len(re.findall(r"[A-Za-z]{3,}", sent_text)) == 0
                    and not re.search(r"[\u4e00-\u9fff]", sent_text)
                    and (
                        (len(sent_text.strip()) <= 4 and not re.search(r"[A-Za-z]{2,}", sent_text))
                        or (
                            draft.kind in ("paragraph", "list_item")
                            and any(op in sent_text for op in ("=", "⊙", "∥", "±", "exp(", "λ", "σ"))
                            and re.search(r"\d", sent_text)
                        )
                    )
                )
                preserve = draft.kind == "formula" or (
                    draft.kind == "reference" and preserve_references
                ) or symbol_only_frag
                sentences.append(
                    ParsedSentence(
                        key=f"s{global_sentence_order + 1}",
                        paragraph_key=draft.key,
                        source_text=sent_text,
                        kind=draft.kind,
                        page_number=merged_pieces[0][0],
                        end_page_number=merged_pieces[-1][0],
                        order_index=global_sentence_order,
                        sentence_index=s_idx,
                        bbox=draft.segments[0].bbox,
                        segments=merged_pieces,
                        preserve_by_default=preserve,
                    )
                )
                global_sentence_order += 1

        # Page status for blank / scanned pages.
        sentence_count_by_start: Counter[int] = Counter(s.page_number for s in sentences)
        scanned_like_pages = 0
        low_char_pages = 0
        for pg in pages:
            n_start = sentence_count_by_start[pg.page_number]
            if pg.body_chars < 25:
                low_char_pages += 1
                if pg.has_visuals:
                    pg.status = "failed"
                    pg.error_message = "本页疑似扫描图片页，未检测到文本层（第一版暂不支持 OCR）。"
                    scanned_like_pages += 1
                elif n_start == 0:
                    # Truly blank page: complete with zero sentences, not an error.
                    pg.status = "completed"
                else:
                    pg.status = "pending"
            else:
                pg.status = "pending"

        avg_chars = sum(p.body_chars for p in pages) / max(1, page_count)
        scanned_doc = avg_chars < 60 and scanned_like_pages >= max(1, math.ceil(page_count * 0.8))
        warnings: list[str] = []
        if scanned_doc:
            for pg in pages:
                if pg.status != "completed" or pg.body_chars < 25:
                    pg.status = "failed"
                    pg.error_message = "扫描版 PDF 缺少文本层，第一版暂不支持 OCR；未生成空白翻译。"
            warnings.append("扫描版 PDF 缺少文本层，已明确标记为不支持自动识别，未生成空白译文。")
        elif low_char_pages > 0:
            warnings.append(f"有 {low_char_pages} 页文本极少或疑似扫描页，已在对应页面单独标记。")

        # Title, authors, DOI, TOC.
        meta_title = (meta.get("title") or "").strip()
        meta_title = re.sub(r"\s+", " ", meta_title)
        bad_titles = {"", "untitled", "microsoft word", "document", "latex"}
        title = meta_title if len(meta_title) >= 4 and meta_title.lower() not in bad_titles else ""
        if title.lower().endswith((".pdf", ".doc", ".docx")):
            title = ""
        if not title:
            for d in drafts:
                if d.kind == "title":
                    title = re.sub(r"\s+", " ", d.full_text)[:300]
                    break
        if not title:
            title = filename_stem[:250]

        authors = re.sub(r"\s+", " ", (meta.get("author") or "").strip())
        first_two_text = " ".join(p.raw_text for p in pages[:2])
        doi_match = DOI_RE.search(first_two_text)
        doi = doi_match.group(0).rstrip(".") if doi_match else ""
        # Extract author line heuristically from page 1 between title and abstract.
        p1_blocks = blocks_by_page.get(1, [])
        for idx, b in enumerate(p1_blocks):
            if b.kind == "title" and idx + 1 < len(p1_blocks):
                nxt = p1_blocks[idx + 1]
                if (
                    nxt.kind == "paragraph"
                    and len(nxt.text) < 260
                    and ("," in nxt.text or " and " in nxt.text)
                    and not nxt.text.lower().startswith(("abstract", "this paper", "in this"))
                ):
                    authors = authors or nxt.text[:240]
                break

        if toc_raw:
            toc = [
                {
                    "title": re.sub(r"\s+", " ", str(item[1])).strip()[:200],
                    "level": max(1, min(4, int(item[0]))),
                    "page_number": max(1, min(page_count, int(item[2]))),
                }
                for item in toc_raw
                if len(item) >= 3 and 1 <= int(item[2]) <= page_count
            ][:500]
        else:
            toc = []
            for p in paragraphs:
                if p.kind == "title":
                    toc.append({"title": p.source_text[:200], "level": 1, "page_number": p.page_number})
                elif p.kind == "heading" and len(toc) < 250:
                    toc.append({"title": p.source_text[:200], "level": 2, "page_number": p.page_number})

        return ParsedDocument(
            title=title,
            authors=authors,
            doi=doi,
            page_count=page_count,
            toc=toc,
            pages=pages,
            paragraphs=paragraphs,
            sentences=sentences,
            scanned=scanned_doc,
            warnings=warnings,
        )
    finally:
        doc.close()
