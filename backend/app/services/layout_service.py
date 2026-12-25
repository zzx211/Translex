"""Layout-preserving translated page service (BabelDOC / PDFMathTranslate style).

Core guarantees:
- Uses ORIGINAL PDF text blocks as atomic translation units: original block rects are disjoint,
  so translated blocks never overlap each other. Within a block only translatable lines (excluding
  math lines, email/URL lines) are redacted via exact original line bboxes; original English is never
  left underneath Chinese.
- Formulas (`kind='formula'`), math lines, preserved references / numeric table rows, author names,
  email lines, running headers/page numbers and rotated margin stamps are never redacted — original
  vector formulas and typography stay 100% identical to the source PDF.
- Figure labels are spatially clustered from actual PDF line positions (vertical neighbors in the
  same column only, never labels at far apart x positions). Vector labels use content-stream text
  removal with fill=False so colored dashed-box backgrounds stay intact.
- Raster-baked labels inside figure zones: RapidOCR ONNX text DETECTION (boxes only) -> GLM-OCR
  recognition per label crop (`Text Recognition:`) -> Hy-MT3 concise label translation persisted in
  `figure_labels` table -> background-sampled patch + centered Chinese drawn inside image.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import statistics
import threading
from pathlib import Path
from typing import Any

import pymupdf

from ..utils import AppError, json_dumps, json_loads, new_id, utc_now
from .exporter import wrap_lines
from .protection import has_prose_clause_markers, is_dense_numeric_data, is_non_sentence_label

logger = logging.getLogger(__name__)

_RENDER_SEMAPHORE = threading.BoundedSemaphore(2)
_DET_RUN_LOCK = threading.Lock()
_DET_INIT_LOCK = threading.Lock()

SERIF_FONT_FILE = "/System/Library/Fonts/Supplemental/Songti.ttc"
SANS_FONT_FILE = "/System/Library/Fonts/STHeiti Medium.ttc"
# Pre-subsetted compact TTF derived from SANS_FONT_FILE (full GB2312 hanzi/symbols + Latin/Greek/punct/math).
# Identical glyph outlines & advance widths to SANS_FONT_FILE, but embedding avoids scanning 51k+ TTC glyphs.
_FAST_CJK_FONT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "cjk_fast_base.ttf")
_FAST_CJK_FONT_NAME = "FFast"
_FAST_CJK_LOCK = threading.Lock()
_FAST_CJK_CODEPOINTS: frozenset[int] | None = None
# Shared per-process glyph width tables keyed by real font file path. PyMuPDF's default get_char_widths
# rebuilds 0..maxcode whenever a line has a higher codepoint (e.g. fullwidth punctuation 0xFF0C = 65,292),
# repeating 130k-600k C calls per page. Caching one complete BMP table per font file eliminates this.
_CJK_WIDTHS_CACHE: dict[str, list] = {}
_CJK_WIDTHS_LOCK = threading.Lock()

EMAIL_URL_RE = re.compile(r"(?:[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|https?://\S+|www\.\S+)")
CAPTION_START_RE = re.compile(r"^\s*(?:Figure|Fig\.|Table)\s*\d+", re.IGNORECASE)
MATH_FONT_HINTS = ("cmr", "cmmi", "cmsy", "cmex", "msbm", "msam", "symbol", "math", "stix", "eufm", "mtmi", "mtsyn", "mathtime", "eurm", "lasy")
MATH_SYMBOL_RE = re.compile(r"[α-ωΑ-Ω∑∏∫√±×÷⊙⊕∈≤≥≠≈∂∇∼∞]")

_RAPID_OCR = None


def _get_rapid_ocr():
    global _RAPID_OCR
    if _RAPID_OCR is None:
        with _DET_INIT_LOCK:
            if _RAPID_OCR is None:
                from rapidocr_onnxruntime import RapidOCR

                _RAPID_OCR = RapidOCR()
    return _RAPID_OCR


def _body_font_file() -> str | None:
    if os.path.isfile(SANS_FONT_FILE):
        return SANS_FONT_FILE
    if os.path.isfile(SERIF_FONT_FILE):
        return SERIF_FONT_FILE
    return None


def _load_measure_font(style: str) -> pymupdf.Font:
    try:
        if style in ("head", "label"):
            p = SANS_FONT_FILE if os.path.isfile(SANS_FONT_FILE) else SERIF_FONT_FILE
            return pymupdf.Font(fontfile=p) if os.path.isfile(p) else pymupdf.Font("china-ss")
        p = _body_font_file()
        return pymupdf.Font(fontfile=p) if p else pymupdf.Font("china-ss")
    except Exception:
        return pymupdf.Font("china-ss")


LAYOUT_ENGINE_REV = "layout-v16-contiguous-slots-visual-merge"
_MEASURE_FONTS: dict[str, pymupdf.Font] = {}

def _merge_rect_boxes_fast(padded: list) -> list:
    """Connected-overlap bounding-box closure equivalent to greedy repeated union, computed fast.

    Uses spatial y-buckets + union-find in passes until no pair of group bounding boxes overlaps by
    more than 0.05pt in both axes. Equivalent to the previous O(N^2) restart cascade.
    """
    groups: list = [pymupdf.Rect(r) for r in padded]
    if len(groups) <= 1:
        return groups
    BUCKET = 16.0

    while True:
        n = len(groups)
        if n <= 1:
            return groups
        parent = list(range(n))

        def find(x: int) -> int:
            root = x
            while parent[root] != root:
                root = parent[root]
            while parent[x] != root:
                nxt = parent[x]
                parent[x] = root
                x = nxt
            return root

        xs0 = [float(r.x0) for r in groups]
        ys0 = [float(r.y0) for r in groups]
        xs1 = [float(r.x1) for r in groups]
        ys1 = [float(r.y1) for r in groups]

        buckets: dict[int, list[int]] = {}
        for i in range(n):
            b0 = int(ys0[i] // BUCKET)
            b1 = int(ys1[i] // BUCKET)
            for bk in range(b0, b1 + 1):
                buckets.setdefault(bk, []).append(i)

        merged_any = False
        for indices in buckets.values():
            m = len(indices)
            if m < 2:
                continue
            for a_pos in range(m):
                i = indices[a_pos]
                xi0, xi1 = xs0[i], xs1[i]
                yi0, yi1 = ys0[i], ys1[i]
                for b_pos in range(a_pos + 1, m):
                    j = indices[b_pos]
                    lo_x = xi0 if xi0 > xs0[j] else xs0[j]
                    hi_x = xi1 if xi1 < xs1[j] else xs1[j]
                    if hi_x - lo_x <= 0.05:
                        continue
                    lo_y = yi0 if yi0 > ys0[j] else ys0[j]
                    hi_y = yi1 if yi1 < ys1[j] else ys1[j]
                    if hi_y - lo_y <= 0.05:
                        continue
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri
                        merged_any = True

        if not merged_any:
            return groups

        grouped: dict[int, list[int]] = {}
        for i in range(n):
            grouped.setdefault(find(i), []).append(i)
        next_groups: list = []
        for members in grouped.values():
            if len(members) == 1:
                next_groups.append(groups[members[0]])
            else:
                x0 = min(xs0[i] for i in members)
                y0 = min(ys0[i] for i in members)
                x1 = max(xs1[i] for i in members)
                y1 = max(ys1[i] for i in members)
                next_groups.append(pymupdf.Rect(x0, y0, x1, y1))
        groups = next_groups


def _merge_rect_boxes_fast(padded: list) -> list:
    """Connected-overlap bounding-box closure equivalent to greedy repeated union, computed fast.

    Uses spatial y-buckets + union-find in passes until no pair of group bounding boxes overlaps by
    more than 0.05pt in both axes. Converges in a few passes and is mathematically equivalent to the
    previous O(N^2) restart cascade (including gap-bridging unions after bounding-box growth).
    """
    groups: list = [pymupdf.Rect(r) for r in padded]
    if len(groups) <= 1:
        return groups
    BUCKET = 16.0

    while True:
        n = len(groups)
        if n <= 1:
            return groups
        parent = list(range(n))

        def find(x: int) -> int:
            root = x
            while parent[root] != root:
                root = parent[root]
            while parent[x] != root:
                nxt = parent[x]
                parent[x] = root
                x = nxt
            return root

        xs0 = [float(r.x0) for r in groups]
        ys0 = [float(r.y0) for r in groups]
        xs1 = [float(r.x1) for r in groups]
        ys1 = [float(r.y1) for r in groups]

        buckets: dict[int, list[int]] = {}
        for i in range(n):
            b0 = int(ys0[i] // BUCKET)
            b1 = int(ys1[i] // BUCKET)
            for bk in range(b0, b1 + 1):
                buckets.setdefault(bk, []).append(i)

        merged_any = False
        for indices in buckets.values():
            m = len(indices)
            if m < 2:
                continue
            for a_pos in range(m):
                i = indices[a_pos]
                xi0, xi1 = xs0[i], xs1[i]
                yi0, yi1 = ys0[i], ys1[i]
                for b_pos in range(a_pos + 1, m):
                    j = indices[b_pos]
                    lo_x = xi0 if xi0 > xs0[j] else xs0[j]
                    hi_x = xi1 if xi1 < xs1[j] else xs1[j]
                    if hi_x - lo_x <= 0.05:
                        continue
                    lo_y = yi0 if yi0 > ys0[j] else ys0[j]
                    hi_y = yi1 if yi1 < ys1[j] else ys1[j]
                    if hi_y - lo_y <= 0.05:
                        continue
                    ri, rj = find(i), find(j)
                    if ri != rj:
                        parent[rj] = ri
                        merged_any = True

        if not merged_any:
            return groups

        grouped: dict[int, list[int]] = {}
        for i in range(n):
            grouped.setdefault(find(i), []).append(i)
        next_groups: list = []
        for members in grouped.values():
            if len(members) == 1:
                next_groups.append(groups[members[0]])
            else:
                x0 = min(xs0[i] for i in members)
                y0 = min(ys0[i] for i in members)
                x1 = max(xs1[i] for i in members)
                y1 = max(ys1[i] for i in members)
                next_groups.append(pymupdf.Rect(x0, y0, x1, y1))
        groups = next_groups

def _measure_font(style: str) -> pymupdf.Font:
    key = style if style in ("head", "label") else "body"
    if key not in _MEASURE_FONTS:
        _MEASURE_FONTS[key] = _load_measure_font(key)
    return _MEASURE_FONTS[key]


def _font_spec(style: str) -> tuple[str, str | None]:
    if style in ("head", "label"):
        if os.path.isfile(SANS_FONT_FILE):
            return "FHead", SANS_FONT_FILE
        if os.path.isfile(SERIF_FONT_FILE):
            return "FSerif", SERIF_FONT_FILE
        return "china-ss", None
    bf = _body_font_file()
    if bf == SANS_FONT_FILE and bf is not None:
        return "FHead", SANS_FONT_FILE
    if bf:
        return "FBody", bf
    return "china-ss", None


def _fast_cjk_codepoints() -> frozenset[int]:
    global _FAST_CJK_CODEPOINTS
    if _FAST_CJK_CODEPOINTS is not None:
        return _FAST_CJK_CODEPOINTS
    with _FAST_CJK_LOCK:
        if _FAST_CJK_CODEPOINTS is None:
            font = pymupdf.Font(fontfile=_FAST_CJK_FONT_FILE)
            cps = {cp for cp in range(32, 0x10000) if font.has_glyph(cp)}
            # Space is present via glyph 0 check fallback (has_glyph(' ') returns its glyph id or 0)
            _FAST_CJK_CODEPOINTS = frozenset(cps)
    return _FAST_CJK_CODEPOINTS


def _ensure_cjk_widths_cached(page, fname: str, ffile: str | None) -> None:
    """Attach the process-cached full BMP glyph table to this document's FontInfo entry.

    getTJstr only reads glyphs[ord(ch)][0] for CID fonts; PyMuPDF's insert_text also checks
    len(glyphs) >= maxcode+1 before skipping _get_char_widths. Sharing a precomputed 65,536-entry
    list across documents (read-only) produces byte-identical TJ strings with zero repeated scans.
    """
    if not ffile or fname not in ("FFast", "FHead", "FBody", "FSerif"):
        return
    doc = page.parent
    if doc is None:
        return
    try:
        xref = page.insert_font(fontname=fname, fontfile=ffile)
    except Exception:
        return
    if not xref:
        return
    fontinfo = next((f for f in doc.FontInfos if f[0] == xref), None)
    if fontinfo is None:
        return
    glyphs = fontinfo[1].get("glyphs")
    if glyphs is not None and len(glyphs) >= 65536:
        return
    key = os.path.realpath(ffile)
    with _CJK_WIDTHS_LOCK:
        shared = _CJK_WIDTHS_CACHE.get(key)
        if shared is None or len(shared) < 65536:
            doc.get_char_widths(xref, 65536)
            shared = fontinfo[1].get("glyphs")
            if shared is not None and len(shared) >= 65536:
                _CJK_WIDTHS_CACHE[key] = shared
        else:
            fontinfo[1]["glyphs"] = shared


def _draw_font_for_text(text: str, fname: str, ffile: str | None) -> tuple[str, str | None]:
    """Pick fast pre-subset CJK font when safe; fall back to full font per text unit otherwise.

    Uses a distinct font resource name (_FAST_CJK_FONT_NAME) so a rare-character unit falling back to the
    full TTC on the same page never reuses the subset font resource (which would render missing glyphs).
    """
    if not ffile or not text:
        return fname, ffile
    if not os.path.isfile(_FAST_CJK_FONT_FILE) or not os.path.isfile(SANS_FONT_FILE):
        return fname, ffile
    if os.path.realpath(ffile) != os.path.realpath(SANS_FONT_FILE):
        return fname, ffile
    allowed = _fast_cjk_codepoints()
    for ch in text:
        cp = ord(ch)
        if cp in (9, 10, 13):
            continue
        if cp not in allowed:
            return fname, ffile
    return _FAST_CJK_FONT_NAME, _FAST_CJK_FONT_FILE


def _int_to_rgb(c: int | None) -> tuple[float, float, float]:
    if c is None or not isinstance(c, int):
        return (0.0, 0.0, 0.0)
    return (((c >> 16) & 255) / 255.0, ((c >> 8) & 255) / 255.0, (c & 255) / 255.0)


def _rect_list(r: pymupdf.Rect) -> list[float]:
    return [round(float(r.x0), 2), round(float(r.y0), 2), round(float(r.x1), 2), round(float(r.y1), 2)]


def _to_rect(b: Any) -> pymupdf.Rect | None:
    if isinstance(b, (list, tuple)) and len(b) == 4:
        try:
            r = pymupdf.Rect(float(b[0]), float(b[1]), float(b[2]), float(b[3]))
            if r.width > 0.5 and r.height > 0.5:
                return r
        except Exception:
            return None
    return None


def _rect_overlap_of(a: pymupdf.Rect, b: pymupdf.Rect) -> float:
    inter = a & b
    if inter.is_empty or inter.width <= 0 or inter.height <= 0:
        return 0.0
    return (inter.width * inter.height) / max(1.0, min(a.width * a.height, 1e6))


def _is_email_url_line(text: str) -> bool:
    t = text.strip()
    if not t or "@" not in t:
        return False
    stripped = EMAIL_URL_RE.sub("", t)
    leftover = re.sub(r"[\s,;{}()<>·.。、\[\]\\]+", "", stripped)
    if len(leftover) <= 3:
        return True
    # Brace-group author emails such as '{a, b, c}@univ.edu, d@gmail.com' (regex misses local-part braces).
    if not re.search(r"[\u4e00-\u9fff]", t) and len(t) <= 220:
        emailish = len(re.findall(r"[A-Za-z0-9._%+{}<>(),;\s@\[\]\-']", t))
        if emailish >= len(t) * 0.97:
            return True
    return False


_AUTHOR_LOWER_OK = {"and", "de", "van", "von", "der", "del", "la", "di"}


def _looks_like_author_names(text: str) -> bool:
    """Heuristic single-line author list detector (e.g. 'Yao Yuan, Wutao Liu, ... and Jie Qin*').

    Excludes affiliations ('University of ...'), titles ('... via ...') and emails.
    """
    t = re.sub(r"\s+", " ", (text or "").strip())
    if not (6 <= len(t) <= 220) or "@" in t or "http" in t.lower():
        return False
    no_init = re.sub(r"\b[A-Z]\.(?=\s|$)", "", t)
    if "." in no_init:
        return False
    if not ("," in t or " and " in t.lower() or " & " in t):
        return False
    cleaned = re.sub(r"[*†‡§¶∗\d]+", " ", no_init)
    raw_words = [w for w in re.split(r"[\s,/&]+", cleaned) if w]
    cap_words = [w for w in raw_words if re.fullmatch(r"[A-Z][A-Za-z'’\-]*\.?", w)]
    lower_words = [w.lower() for w in raw_words if w not in cap_words]
    if len(cap_words) < 3:
        return False
    return all(w in _AUTHOR_LOWER_OK for w in lower_words)


def _is_math_line(text: str, font_name: str) -> bool:
    t = (text or "").strip()
    f = (font_name or "").lower()
    # Standalone equation numbers such as (12) stay original.
    if re.fullmatch(r"\(\d{1,3}\)", t):
        return True
    if has_prose_clause_markers(t):
        return False
    long_words = len(re.findall(r"[A-Za-z]{4,}", t))
    if is_dense_numeric_data(t):
        return True
    # Prose sentences with inline dimensions/symbols (e.g. 'Given an input image I in R^{3xHxW}, the backbone ...')
    # are body text, never standalone equations.
    alpha_words = len(re.findall(r"[A-Za-z]{4,}", t))
    has_prose_connector = bool(re.search(r"\b(?:the|and|with|for|from|each|into|where|which|that|given|using|are|is|of|to|our|we|this|these)\b", t, re.I))
    if alpha_words >= 6 or (alpha_words >= 3 and has_prose_connector and len(t) > 28):
        return False
    if long_words <= 6:
        if any(h in f for h in MATH_FONT_HINTS) and long_words <= 3:
            return True
        if len(MATH_SYMBOL_RE.findall(t)) >= 3 and len(re.findall(r"[A-Za-z]{3,}", t)) <= 8:
            return True
        if ("=" in t or MATH_SYMBOL_RE.search(t)) and re.search(r"\(\d{1,2}\)\s*$", t):
            return True
    # Inline display equation fragments / fraction numerator or denominator lines.
    if len(t) <= 30 and t.endswith("=") and re.search(r"[A-Za-zα-ωΑ-Ω]", t) and not re.search(r"\b(?:and|or|the|is|of|to)\b", t, re.I):
        return True
    if len(t) <= 52 and ("+" in t or "×" in t) and re.match(r"^\s*[\d(]*[β-ωα-ωΑ-Ω0-9]", t) and not re.search(r"\b(?:the|and|with|for|of|to|in)\b", t, re.I) and long_words <= 3:
        return True
    return False


def _clean_zh_text(text: str) -> str:
    # Strip C0/C1 control chars (e.g. U+001A occasionally emitted by LLM -> renders as tofu box),
    # and replace rare symbols some TTC sub-fonts render as missing boxes.
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", text or "")
    return t.replace("∗", "*").replace("⋆", "*").replace(" ", " ")



def _line_center_in_zones(l: dict, zones: list) -> bool:
    r = l["bbox"]
    return point_in_zone((r[0] + r[2]) / 2, (r[1] + r[3]) / 2, zones)

def point_in_zone(x: float, y: float, zones: list) -> bool:
    return any(z[0] <= x <= z[2] and z[1] <= y <= z[3] for z in zones)


def groups_kind(groups_present: list, item_by_id: dict) -> str:
    for g in groups_present:
        k = item_by_id[g].get("kind")
        if k == "caption":
            return "caption"
    return "paragraph"


def _token_set(text: str) -> set[str]:
    return {t.lower() for t in re.findall(r"[A-Za-z]{2,}|\d+", text or "") if len(t) >= 1}


def _balanced_label_lines(text: str, font: pymupdf.Font, fs: float, max_w: float, prefer_two: bool = False) -> list[str]:
    clean = re.sub(r"\s+", " ", text).strip()
    if prefer_two and len(clean) >= 4:
        best = None
        best_cost = float("inf")
        for k in range(1, len(clean)):
            a, b = clean[:k].strip(), clean[k:].strip()
            if not a or not b:
                continue
            wa, wb = font.text_length(a, fontsize=fs), font.text_length(b, fontsize=fs)
            if wa <= max_w * 1.03 and wb <= max_w * 1.03:
                cost = max(wa, wb) + abs(wa - wb) * 0.3
                if cost < best_cost:
                    best_cost = cost
                    best = [a, b]
        if best:
            return best
        return wrap_lines(clean, font, fs, max_w)
    if font.text_length(clean, fontsize=fs) <= max_w * 1.02:
        return [clean]
    lines = wrap_lines(clean, font, fs, max_w)
    if len(lines) <= 2 and 3 <= len(clean) <= 18 and any("\u4e00" <= ch <= "\u9fff" for ch in clean):
        best = None
        best_cost = float("inf")
        for k in range(1, len(clean)):
            a, b = clean[:k].strip(), clean[k:].strip()
            if not a or not b:
                continue
            wa, wb = font.text_length(a, fontsize=fs), font.text_length(b, fontsize=fs)
            if wa <= max_w * 1.04 and wb <= max_w * 1.04:
                cost = max(wa, wb) + abs(wa - wb) * 0.35
                if cost < best_cost:
                    best_cost = cost
                    best = [a, b]
        if best:
            return best
    return lines


_CHAR_UW_CACHE: dict[str, dict[str, float]] = {}
_TOK_UW_CACHE: dict[str, dict[str, float]] = {}


def _str_uw(font: pymupdf.Font, font_key: str, s: str) -> float:
    """Cached unit-size (fontsize=1) text width. text_length is exactly linear in fontsize for PyMuPDF fonts."""
    d = _TOK_UW_CACHE.get(font_key)
    if d is None:
        d = _TOK_UW_CACHE.setdefault(font_key, {})
    w = d.get(s)
    if w is not None:
        return w
    cd = _CHAR_UW_CACHE.get(font_key)
    if cd is None:
        cd = _CHAR_UW_CACHE.setdefault(font_key, {})
    total = 0.0
    for ch in s:
        cw = cd.get(ch)
        if cw is None:
            cw = float(font.text_length(ch, fontsize=100.0)) / 100.0
            cd[ch] = cw
        total += cw
    if len(d) > 60000:
        d.clear()
    d[s] = total
    return total


def _wrap_lines_fast(text: str, font: pymupdf.Font, font_key: str, fontsize: float, max_width: float) -> list[str]:
    """Exact replica of exporter.wrap_lines using cached unit widths (100x fewer MuPDF C calls)."""
    from .exporter import TOKEN_WRAP_RE, CLOSING_PUNCT

    lines: list[str] = []
    cur = ""
    cur_uw = 0.0
    fs = float(fontsize)
    for raw_tok in TOKEN_WRAP_RE.findall(text):
        tok = raw_tok
        if tok.isspace():
            if cur and not cur.endswith(" "):
                tok = " "
            else:
                continue
        tok_uw = _str_uw(font, font_key, tok)
        if tok_uw * fs > max_width:
            pieces: list[str] = []
            buf = ""
            buf_uw = 0.0
            for ch in tok:
                ch_uw = _str_uw(font, font_key, ch)
                if (buf_uw + ch_uw) * fs > max_width and buf:
                    pieces.append(buf)
                    buf = ch
                    buf_uw = ch_uw
                else:
                    buf += ch
                    buf_uw += ch_uw
            if buf:
                pieces.append(buf)
        else:
            pieces = [tok]

        for piece in pieces:
            cand_uw = cur_uw + _str_uw(font, font_key, piece)
            if not cur.strip() and piece == " ":
                continue
            if cand_uw * fs > max_width and cur.strip():
                if piece.strip() and piece[0] in CLOSING_PUNCT and cand_uw * fs <= max_width + fontsize * 1.5:
                    cur += piece
                    cur_uw = cand_uw
                    continue
                lines.append(cur.rstrip())
                cur = "" if piece.isspace() else piece.lstrip()
                cur_uw = _str_uw(font, font_key, cur)
            else:
                cur += piece
                cur_uw = cand_uw
    if cur.strip():
        lines.append(cur.rstrip())
    return lines or [""]


def _split_zh_proportional(zh_text: str, weights: list[float]) -> list[str]:
    """Split Chinese text into len(weights) clean pieces proportional to weights (punctuation-snapped)."""
    zh = (zh_text or "").strip()
    n = len(weights)
    if n <= 1:
        return [zh]
    total_w = sum(max(0.0, w) for w in weights) or 1.0
    L = len(zh)
    cuts = [0]
    cum = 0.0
    for w in weights[:-1]:
        cum += max(0.0, w)
        ideal = int(round(L * cum / total_w))
        best_j = None
        best_d = 999
        lo, hi = max(cuts[-1], ideal - 12), min(L, ideal + 12)
        for j in range(lo, hi + 1):
            if j == 0 or j == L or zh[j - 1] in "，。；、：,. ":
                d = abs(j - ideal)
                if d < best_d:
                    best_d = d
                    best_j = j
        c = best_j if best_j is not None else ideal
        c = max(cuts[-1], min(L, c))
        cuts.append(c)
    cuts.append(L)
    return [zh[cuts[i]:cuts[i + 1]].strip(" ，、,;；") for i in range(n)]


def _slice_zh_for_page(full_zh: str, segs: list[tuple[int, str]], target_page: int) -> str:
    """Split a cross-page sentence's Chinese translation across its pages without gaps or duplication."""
    zh = (full_zh or "").strip()
    if not zh or not segs:
        return zh
    page_lens: dict[int, int] = {}
    order_pages: list[int] = []
    for pg, t in segs:
        if pg not in page_lens:
            page_lens[pg] = 0
            order_pages.append(pg)
        page_lens[pg] += max(1, len((t or "").strip()))
    if len(order_pages) <= 1:
        return zh
    if target_page not in page_lens:
        return zh
    total = sum(page_lens[p] for p in order_pages)
    L = len(zh)
    cuts = [0]
    cum = 0
    for p in order_pages[:-1]:
        cum += page_lens[p]
        ideal = int(round(L * cum / total))
        best_j = None
        best_d = 999
        lo, hi = max(cuts[-1], ideal - 12), min(L, ideal + 12)
        for j in range(lo, hi + 1):
            if j == 0 or j == L or zh[j - 1] in "，。；、：,. ":
                d = abs(j - ideal)
                if d < best_d:
                    best_d = d
                    best_j = j
        c = best_j if best_j is not None else ideal
        c = max(cuts[-1], min(L, c))
        cuts.append(c)
    cuts.append(L)
    idx = order_pages.index(target_page)
    return zh[cuts[idx]:cuts[idx + 1]].strip(" ，、,;；")


class LayoutService:
    def __init__(self, db, paths, model_manager, reader_service, doc_service, ocr_service, broker=None):
        self.db = db
        self.paths = paths
        self.model_manager = model_manager
        self.reader_service = reader_service
        self.doc_service = doc_service
        self.ocr_service = ocr_service
        self.broker = broker
        from .ocr_runtime import OCRRuntimeService
        from .settings_service import SettingsService

        self.ocr_runtime = OCRRuntimeService(paths)
        self.settings_service = SettingsService(db)
        self.ocr_runtime.activate()  # Activate previously user-downloaded OCR runtime from data dir, if present
        self._ocr_loop: asyncio.AbstractEventLoop | None = None
        self._ocr_gate = threading.Lock()
        self._ocr_pending: set[str] = set()
        self._ocr_sem: asyncio.Semaphore | None = None
        from collections import OrderedDict

        self._geom_cache: OrderedDict = OrderedDict()
        self._geom_lock = threading.RLock()
        self._geom_order: list[str] = []
        self._prep_tasks: dict[str, asyncio.Task] = {}
        self._shutting_down = False
        self._vpdf_locks: dict[str, threading.Lock] = {}
        self._vpdf_locks_guard = threading.Lock()
        self._vpdf_bg_tasks: dict[str, asyncio.Task] = {}

    def rebind_paths(self, new_paths) -> None:
        self.paths = new_paths
        if hasattr(self, "ocr_runtime"):
            self.ocr_runtime.rebind_paths(new_paths)
            self.ocr_runtime.activate()
        with self._geom_lock:
            self._geom_cache.clear()
        self._geom_order.clear()
        with self._vpdf_locks_guard:
            self._vpdf_locks.clear()

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    # ---------- Signatures ----------

    def _parse_sig(self, doc_id: str) -> str:
        row = self.db.query_one("SELECT COUNT(*) AS pc, COALESCE(SUM(sentence_count),0) AS sc FROM pages WHERE document_id=?", (doc_id,))
        return f"{row['pc']}:{row['sc']}" if row else "0:0"

    def _page_text_sig(self, doc_id: str, page_number: int) -> str:
        s_rows = self.db.query_all(
            "SELECT final_translation, translation_status, is_manually_edited FROM sentences WHERE document_id=? AND page_number=? ORDER BY sentence_id",
            (doc_id, page_number),
        )
        g_rows = self.db.query_all(
            "SELECT custom_translation FROM alignment_groups WHERE document_id=? AND page_number=? ORDER BY id",
            (doc_id, page_number),
        )
        l_rows = self.db.query_all(
            "SELECT label_id, translation FROM figure_labels WHERE document_id=? AND page_number=? AND origin != 'marker' ORDER BY label_id",
            (doc_id, page_number),
        )
        payload = {
            "rev": LAYOUT_ENGINE_REV,
            "s": [[r["final_translation"], r["translation_status"], r["is_manually_edited"]] for r in s_rows],
            "g": [[g["custom_translation"]] for g in g_rows],
            "l": [[l["label_id"], l["translation"]] for l in l_rows],
        }
        return hashlib.sha1(json.dumps(payload, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]

    def _cache_dir(self, sub: str) -> Path:
        d = self.paths.root / "cache" / sub
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---------- Original block/line geometry + mapping to DB translations ----------

    def _raw_geometry(self, doc_id: str, page_number: int) -> dict[str, Any]:
        """Bounded thread-safe in-memory geometry cache keyed by content signatures.

        Geometry depends on sentence order/status/alignment groups and label positions; keying by
        parse_sig + _page_text_sig guarantees any text/status/label change invalidates instantly,
        while avoiding computing the same page geometry 7-8 times per image request.
        """
        key = (doc_id, int(page_number), self._parse_sig(doc_id), self._page_text_sig(doc_id, page_number), LAYOUT_ENGINE_REV)
        with self._geom_lock:
            hit = self._geom_cache.get(key)
            if hit is not None:
                self._geom_cache.move_to_end(key)
                return dict(hit)
            geom = self._compute_raw_geometry(doc_id, page_number)
            self._geom_cache[key] = geom
            while len(self._geom_cache) > 256:
                self._geom_cache.popitem(last=False)
            return dict(geom)

    def _cache_put(self, key: str, data: dict[str, Any]) -> None:
        self._geom_cache[key] = data
        self._geom_order.append(key)
        while len(self._geom_order) > 40:
            self._geom_cache.pop(self._geom_order.pop(0), None)

    def _compute_raw_geometry(self, doc_id: str, page_number: int) -> dict[str, Any]:
        page_data = self.reader_service.get_page(doc_id, page_number)
        items = page_data["items"]
        doc_row = self.doc_service.get_row(doc_id, include_deleted=True)
        sentence_bboxes = self.doc_service.page_sentence_bboxes(doc_id, page_number)
        pdf_path = self.doc_service.pdf_path_for(doc_row)
        doc_authors = (doc_row.get("authors") or "").strip()

        srows = self.db.query_all(
            "SELECT s.sentence_id, s.order_index, s.kind, s.translation_status, s.source_text, s.paragraph_id, "
            "COALESCE(s.bbox_json, p.bbox_json) AS block_bbox_json, "
            "r.segment_text FROM sentences s "
            "LEFT JOIN sentence_page_refs r ON r.sentence_id=s.sentence_id AND r.page_number=? "
            "LEFT JOIN paragraphs p ON p.paragraph_id=s.paragraph_id "
            "WHERE s.document_id=? AND (s.page_number=? OR r.page_number=?) ORDER BY s.order_index ASC",
            (page_number, doc_id, page_number, page_number),
        )
        # Use exact per-line formula sentence bboxes (never coarse paragraph bboxes that also span body lines).
        formula_rects: list[pymupdf.Rect] = []
        for sr_f in srows:
            if sr_f["kind"] != "formula":
                continue
            for bx_f in (sentence_bboxes.get(sr_f["sentence_id"]) or []):
                rf = _to_rect(bx_f)
                if rf is not None and rf.width > 2 and rf.height > 2:
                    formula_rects.append(rf)

        with pymupdf.open(str(pdf_path)) as pdf:
            page = pdf.load_page(page_number - 1)
            pw, ph = float(page.rect.width), float(page.rect.height)
            tdict = page.get_text("dict")
            try:
                img_infos = page.get_image_info()
            except Exception:
                img_infos = []

        from .pdf_parser import merge_visual_line_dicts

        all_lines: list[dict[str, Any]] = []
        blocks: list[dict[str, Any]] = []
        body_font_sizes = [l_size for b in tdict.get("blocks", []) if b.get("type") == 0 for l in b.get("lines", []) for sp in l.get("spans", []) for l_size in [float(sp.get("size", 10.0))] if len(sp.get("text", "").strip()) > 3]
        body_fs_med = float(statistics.median(body_font_sizes)) if body_font_sizes else 10.0

        indexed_lines: list[tuple[int, int, dict]] = []
        for bi, b in enumerate(tdict.get("blocks", [])):
            if b.get("type") != 0:
                continue
            for lno, l in enumerate(b.get("lines", [])):
                if abs(l.get("dir", (1, 0))[1]) > 0.05:
                    continue
                if any(s.get("text", "").strip() for s in l.get("spans", [])):
                    indexed_lines.append((bi, lno, l))
        img_bboxes_for_merge = [info.get("bbox") for info in img_infos if info.get("bbox")]
        mlines = merge_visual_line_dicts(indexed_lines, img_bboxes=img_bboxes_for_merge, page_width=pw)
        lines_by_bi: dict[int, list[dict]] = {}
        for ml in mlines:
            lines_by_bi.setdefault(ml["owner_bi"], []).append(ml)
        for bis in lines_by_bi:
            lines_by_bi[bis].sort(key=lambda m: (round(float(m.get("origin_y") or m["bbox"][1]), 1), m["bbox"][0]))

        for bi in sorted(lines_by_bi):
            m_ls = lines_by_bi[bi]
            bline_indices: list[int] = []
            for l in m_ls:
                spans = l.get("spans", [])
                txt = l["text"].strip()
                if not txt or not spans:
                    continue
                sp_main = max(spans, key=lambda s: (len(s.get("text", "").strip()), float(s.get("size", 10.0))))
                brect_l = pymupdf.Rect(l["bbox"])
                lcx, lcy = (brect_l.x0 + brect_l.x1) / 2.0, (brect_l.y0 + brect_l.y1) / 2.0
                in_formula = (
                    any(fr.x0 - 2 <= lcx <= fr.x1 + 2 and fr.y0 - 3 <= lcy <= fr.y1 + 3 for fr in formula_rects)
                    and not has_prose_clause_markers(txt)
                    and len(re.findall(r"[A-Za-z]{4,}", txt)) <= 4
                )
                sizes = [float(s.get("size", 10.0)) for s in spans]
                lo = {
                    "bbox": [float(v) for v in l["bbox"]],
                    "text": txt,
                    "origin_y": float(l.get("origin_y") or sp_main.get("origin", (0, l["bbox"][3]))[1]),
                    "size": float(statistics.median(sizes)) if sizes else 10.0,
                    "color": _int_to_rgb(int(sp_main.get("color") or 0)),
                    "is_math": (
                        in_formula
                        or _is_math_line(txt, str(sp_main.get("font") or ""))
                        or (
                            len(txt) <= 32
                            and len(re.findall(r"[A-Za-z]{2,}", txt)) == 0
                            and bool(re.search(r"\d|[=<>≤≥∑∫√±×÷⊙∥]|\([A-Za-z]\)|[A-Za-z]\([A-Za-z]", txt))
                        )
                    ),
                    "is_email": _is_email_url_line(txt),
                    "is_author": (
                        page_number == 1
                        and float(l["bbox"][1]) < ph * 0.34
                        and "@" not in txt
                        and _looks_like_author_names(re.sub(r"[∗*†‡†0-9]+", " ", txt))
                    ),
                    "block_bi": bi,
                    "member_boxes": l.get("member_bboxes") or [l["bbox"]],
                }
                all_lines.append(lo)
                bline_indices.append(len(all_lines) - 1)
            if not bline_indices:
                continue
            btext = " ".join(all_lines[i]["text"] for i in bline_indices)
            b_compact = "".join(ch.lower() for ch in btext if ch.isalnum())
            is_cap = bool(CAPTION_START_RE.match(all_lines[bline_indices[0]]["text"]))
            math_area = sum((all_lines[i]["bbox"][2] - all_lines[i]["bbox"][0]) * (all_lines[i]["bbox"][3] - all_lines[i]["bbox"][1]) for i in bline_indices if all_lines[i]["is_math"])
            all_area = sum((all_lines[i]["bbox"][2] - all_lines[i]["bbox"][0]) * (all_lines[i]["bbox"][3] - all_lines[i]["bbox"][1]) for i in bline_indices)
            is_math_block = (not is_cap) and sum(1 for i in bline_indices if all_lines[i]["is_math"]) >= 2 and (math_area / max(1.0, all_area)) >= 0.30
            bb_union = [
                min(all_lines[i]["bbox"][0] for i in bline_indices),
                min(all_lines[i]["bbox"][1] for i in bline_indices),
                max(all_lines[i]["bbox"][2] for i in bline_indices),
                max(all_lines[i]["bbox"][3] for i in bline_indices),
            ]
            blocks.append({
                "bi": bi, "lines": bline_indices, "text": btext, "b_compact": b_compact,
                "bbox": bb_union, "is_caption": is_cap, "is_math_block": is_math_block,
            })

        # Figure zones from embedded image tile clusters bounded by captions.
        img_rects = []
        for info in img_infos:
            r = _to_rect(info.get("bbox"))
            if r is not None and r.width >= 3 and r.height >= 3:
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

        caption_tops = [l["bbox"][1] for l in all_lines if CAPTION_START_RE.match(l["text"]) and l["size"] < 12]
        figure_zones: list[list[float]] = []
        for c in clusters:
            cap_below = [cy for cy in caption_tops if cy >= c.y1 - 10]
            z_bot = (min(cap_below) - 1.5) if cap_below else min(ph - 20, c.y1 + 36)
            xpad = 45.0 if c.width > 320 else 20.0
            zr = pymupdf.Rect(max(8.0, c.x0 - xpad), max(18.0, c.y0 - 42.0), min(pw - 8.0, c.x1 + xpad), max(c.y1 + 4, z_bot))
            for _ in range(2):
                for l in all_lines:
                    lr = pymupdf.Rect(l["bbox"])
                    if CAPTION_START_RE.match(l["text"]) or len(l["text"]) > 48 or l["is_math"] or l["size"] > 10.5:
                        continue
                    if (zr.x0 - 26 <= lr.x0 and lr.x1 <= zr.x1 + 26) and (zr.y0 - 14 <= lr.y0 and lr.y1 <= z_bot + 1.0):
                        zr = zr | lr
            cap_below2 = [cy for cy in caption_tops if cy >= zr.y0 + 10]
            zb = (min(cap_below2) - 1.5) if cap_below2 else z_bot
            zr.y1 = max(c.y1, min(zr.y1, zb))
            figure_zones.append(_rect_list(zr))

        body_sr_rects: list[pymupdf.Rect] = []
        for sr in srows:
            if sr["kind"] in ("formula", "reference") or sr["translation_status"] == "preserved" or is_dense_numeric_data(sr["source_text"]):
                continue
            for bx in (sentence_bboxes.get(sr["sentence_id"]) or []):
                rr = _to_rect(bx)
                if rr is not None and rr.width > 2 and rr.height > 2:
                    body_sr_rects.append(rr)

        def line_covered_by_body_sentence(li: int) -> bool:
            lr = pymupdf.Rect(all_lines[li]["bbox"])
            larea = max(1.0, lr.width * lr.height)
            ov = 0.0
            for br in body_sr_rects:
                if br.y1 < lr.y0 or br.y0 > lr.y1 or br.x1 < lr.x0 or br.x0 > lr.x1:
                    continue
                inter = br & lr
                if not inter.is_empty:
                    ov += inter.width * inter.height
            return ov / larea >= 0.25

        def line_in_figure(li: int) -> bool:
            l = all_lines[li]
            if b_is_caption(li):
                return False
            t = l["text"].strip()
            if len(t) > 110 or CAPTION_START_RE.match(t) or is_dense_numeric_data(t):
                return False
            r = pymupdf.Rect(l["bbox"])
            cx, cy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
            in_zone = any(z[0] <= cx <= z[2] and z[1] <= cy <= z[3] for z in figure_zones)
            if not in_zone:
                return False
            # Never steal a line owned by a body sentence; every remaining label inside a figure zone
            # (the same set parse_pdf skips as figure-internal) is translated inline by figure_labels.
            if line_covered_by_body_sentence(li):
                return False
            for ir in img_rects:
                if (ir.x0 - 14.0 <= cx <= ir.x1 + 14.0) and (ir.y0 - 26.0 <= cy <= ir.y1 + 26.0):
                    return True
            # Also handle vector-only figure sub-labels farther from embedded raster tiles (still in zone
            # and excluded from body sentences by parser's figure-zone rule).
            if len(t) <= 110 and len(t.split()) <= 16:
                return True
            return False

        bi_caption_map = {b["bi"]: b["is_caption"] for b in blocks}
        def b_is_caption(li: int) -> bool:
            return bool(bi_caption_map.get(all_lines[li]["block_bi"], False))

        # Figure vector label LINES: each original line drawn individually (no cross-word Chinese split).
        fig_lines_idx = [i for i in range(len(all_lines)) if line_in_figure(i) and not all_lines[i]["is_math"]]
        fig_line_idx_set = set(fig_lines_idx)
        figure_labels_geom: list[dict[str, Any]] = []
        for seq_i, li in enumerate(sorted(fig_lines_idx, key=lambda i: (all_lines[i]["bbox"][1], all_lines[i]["bbox"][0]))):
            l = all_lines[li]
            src_line = l["text"].strip()
            u = pymupdf.Rect(l["bbox"])
            norm_src = re.sub(r"\s+", " ", src_line).strip().lower()
            zh_from_db = None
            for it in items:
                norm_it = re.sub(r"\s+", " ", (it.get("source_text") or "")).strip().lower()
                if norm_it and norm_it == norm_src and it.get("is_manually_edited") and it.get("translation"):
                    zh_from_db = it["translation"]
                    break
            # Pure acronym/symbol strings (no lowercase word letters) stay verbatim.
            if not re.search(r"[a-z]", re.sub(r"[A-Z]+", "", src_line)) and not re.search(r"\s", src_line.strip()):
                zh_from_db = src_line
            lid = "vl3_" + hashlib.sha1(f"{doc_id}:{page_number}:{seq_i}:{json.dumps(_rect_list(u))}:{src_line}".encode()).hexdigest()[:20]
            figure_labels_geom.append({
                "label_id": lid,
                "bbox": _rect_list(u),
                "redact": [_rect_list(u)],
                "origin_y": round(l["origin_y"], 2),
                "orig_fs": round(l["size"], 2),
                "source_text": src_line,
                "origin": "vector",
                "zh_from_db": zh_from_db,
            })

        # Body units: one unit per sentence/group over its exact physical lines (multi-block aware),
        # plus cross-page continuation items for segments starting on earlier pages.
        sr_by_sid = {sr["sentence_id"]: sr for sr in srows}
        multi_page_segs: dict[str, list[tuple[int, str]]] = {}
        mp_rows = self.db.query_all(
            "SELECT r.sentence_id, r.page_number, r.segment_text FROM sentence_page_refs r "
            "JOIN sentences s ON s.sentence_id=r.sentence_id "
            "WHERE s.document_id=? AND s.end_page_number > s.page_number ORDER BY r.page_number ASC",
            (doc_id,),
        )
        for mr in mp_rows:
            multi_page_segs.setdefault(mr["sentence_id"], []).append((int(mr["page_number"]), mr["segment_text"] or ""))

        items_geom: list[dict[str, Any]] = []
        for it0 in items:
            it_c = dict(it0)
            sids0 = it0.get("sentence_ids") or []
            if len(sids0) == 1 and sids0[0] in multi_page_segs and (it0.get("translation") or "").strip():
                it_c["translation"] = _slice_zh_for_page(it0["translation"], multi_page_segs[sids0[0]], page_number)
            items_geom.append(it_c)

        cont_sid_map: dict[str, str] = {}
        for cont in (page_data.get("continuations") or []):
            csid = cont.get("sentence_id")
            sr_c = sr_by_sid.get(csid)
            if not csid or sr_c is None:
                continue
            if sr_c["kind"] in ("formula", "reference") or sr_c["translation_status"] == "preserved" or is_dense_numeric_data(sr_c["source_text"]):
                continue
            zh_full = (cont.get("translation") or "").strip()
            if not zh_full:
                continue
            segs_c = multi_page_segs.get(csid) or [(page_number, sr_c.get("segment_text") or sr_c["source_text"])]
            zh_seg = _slice_zh_for_page(zh_full, segs_c, page_number)
            if not zh_seg:
                continue
            cid = f"cont-{csid}"
            items_geom.append({
                "id": cid,
                "paragraph_id": sr_c["paragraph_id"],
                "sentence_ids": [csid],
                "kind": sr_c["kind"] or "paragraph",
                "translation": zh_seg,
                "source_text": sr_c.get("segment_text") or sr_c["source_text"],
                "translation_status": sr_c["translation_status"],
                "is_manually_edited": bool(sr_c.get("is_manually_edited") or 0),
                "is_continuation_item": True,
            })
            cont_sid_map[csid] = cid

        sid_to_gids: dict[str, list[str]] = {}
        for it in items:
            for sid in (it.get("sentence_ids") or []):
                sid_to_gids.setdefault(sid, []).append(it["id"])
        item_by_id = {it["id"]: it for it in items_geom}
        order_in_items = {it["id"]: idx for idx, it in enumerate(items_geom)}

        # Lines belonging to preserved / formula / reference / dense-numeric sentences are islands:
        # never redacted or drawn over by body units, and segments split cleanly around them.
        pres_sent_rects: list[pymupdf.Rect] = []
        for sr in srows:
            if sr["kind"] in ("formula", "reference") or sr["translation_status"] == "preserved" or is_dense_numeric_data(sr["source_text"]):
                # Only exact per-sentence line bboxes (never block_bbox_json, which also spans adjacent
                # body lines in the same PDF block and would wrongly mark them as untranslatable islands).
                for bx in (sentence_bboxes.get(sr["sentence_id"]) or []):
                    rr = _to_rect(bx)
                    if rr is not None:
                        pres_sent_rects.append(rr)
        pres_line_set: set[int] = set()
        for li, l in enumerate(all_lines):
            if l["is_math"] or l["is_email"] or l.get("is_author") or b_is_caption(li):
                continue
            lr = pymupdf.Rect(l["bbox"])
            lcx, lcy = (lr.x0 + lr.x1) / 2.0, (lr.y0 + lr.y1) / 2.0
            for pr in pres_sent_rects:
                if pr.x0 - 2 <= lcx <= pr.x1 + 2 and pr.y0 - 2 <= lcy <= pr.y1 + 2:
                    pres_line_set.add(li)
                    break

        # Experimental table zones: clusters of >=2 dense-numeric rows absorb their adjacent header/arrow rows so
        # the whole table (headers + metrics + numbers) stays in original layout and captions around it still translate.
        in_table_set: set[int] = set()
        num_lines_sorted = sorted(
            [li for li, l in enumerate(all_lines) if is_dense_numeric_data(l["text"]) and not b_is_caption(li) and not line_in_figure(li)],
            key=lambda li: (all_lines[li]["bbox"][1], all_lines[li]["bbox"][0]),
        )
        num_clusters: list[list[int]] = []
        for li in num_lines_sorted:
            lr = pymupdf.Rect(all_lines[li]["bbox"])
            placed = False
            for cl in num_clusters:
                cl_box = pymupdf.Rect(all_lines[cl[0]]["bbox"])
                for cj in cl[1:]:
                    cl_box = cl_box | pymupdf.Rect(all_lines[cj]["bbox"])
                x_ov = min(cl_box.x1, lr.x1) - max(cl_box.x0, lr.x0)
                y_gap = max(lr.y0 - cl_box.y1, cl_box.y0 - lr.y1)
                if x_ov > 15 and y_gap <= 18.0:
                    cl.append(li)
                    placed = True
                    break
            if not placed:
                num_clusters.append([li])
        for cl in num_clusters:
            if len(cl) < 2:
                continue
            cl_box = pymupdf.Rect(all_lines[cl[0]]["bbox"])
            for cj in cl[1:]:
                cl_box = cl_box | pymupdf.Rect(all_lines[cj]["bbox"])
            in_table_set.update(cl)
            # Absorb nearby header / metric-arrow rows directly above or below cluster (max 3 rows each side).
            for direction in (-1, 1):
                added = 0
                cur_top = cl_box.y0 if direction < 0 else cl_box.y1
                candidates = sorted(all_lines, key=lambda l: l["bbox"][1], reverse=(direction > 0))
                for l in candidates:
                    li2 = all_lines.index(l)
                    if li2 in in_table_set or b_is_caption(li2) or line_in_figure(li2) or l["is_email"]:
                        continue
                    lr = pymupdf.Rect(l["bbox"])
                    x_ov = min(cl_box.x1, lr.x1) - max(cl_box.x0, lr.x0)
                    if x_ov <= 10:
                        continue
                    gap = (cur_top - lr.y1) if direction < 0 else (lr.y0 - cur_top)
                    if gap < -8 or gap > 16:
                        continue
                    t = l["text"].strip()
                    is_hdr = (
                        is_non_sentence_label(t)
                        or ("↑" in t or "↓" in t)
                        or re.search(r"\d", t) and len(t) <= 45 and not t.endswith(".")
                        or t.lower() in ("dataset", "method", "year", "sup.", "sup", "settings", "loss settings", "refine settings")
                    )
                    if not is_hdr:
                        break
                    in_table_set.add(li2)
                    cl_box = cl_box | lr
                    cur_top = lr.y0 if direction < 0 else lr.y1
                    added += 1
                    if added >= 3:
                        break

        def line_translatable(li: int) -> bool:
            l = all_lines[li]
            # Strict partition: lines in fig_line_idx_set are translated by figure_labels; every other
            # non-preserved/non-math/non-table line MUST be handled by body units so no English orphans remain.
            if li in fig_line_idx_set or l["is_math"] or l["is_email"] or l.get("is_author") or li in pres_line_set or li in in_table_set:
                return False
            t = l["text"].strip()
            if not t or is_dense_numeric_data(t):
                return False
            return True

        # Precompute rect lists for translatable sentences on this page.
        sr_rects: list[tuple[str, int, list[pymupdf.Rect]]] = []
        for sr in srows:
            sid = sr["sentence_id"]
            if sr["kind"] in ("formula", "reference") or sr["translation_status"] == "preserved" or is_dense_numeric_data(sr["source_text"]):
                continue
            rs = [_to_rect(x) for x in (sentence_bboxes.get(sid) or [])]
            rs = [r for r in rs if r is not None]
            if rs:
                sr_rects.append((sid, int(sr["order_index"]), rs))

        # Assign each translatable physical line to the sentence whose exact word rects cover the largest
        # share of that line; then map to alignment group(s) (sibling gids from a user split share one unit).
        lines_by_gkey: dict[tuple[str, ...], list[int]] = {}
        sids_by_gkey: dict[tuple[str, ...], list[str]] = {}
        gkey_of_line: dict[int, tuple[str, ...] | None] = {}
        for li in range(len(all_lines)):
            if not line_translatable(li):
                gkey_of_line[li] = None
                continue
            lr = pymupdf.Rect(all_lines[li]["bbox"])
            larea = max(1.0, lr.width * lr.height)
            best_sid = None
            best_ov = 0.0
            for sid, _oi, rs in sr_rects:
                ov = 0.0
                for r in rs:
                    inter = r & lr
                    if not inter.is_empty:
                        ov += inter.width * inter.height
                if ov / larea > best_ov + 1e-6:
                    best_ov = ov / larea
                    best_sid = sid
            if best_sid is None or best_ov < 0.05:
                gkey_of_line[li] = None
                continue
            if best_sid in cont_sid_map and not sid_to_gids.get(best_sid):
                gkey: tuple[str, ...] = (cont_sid_map[best_sid],)
            else:
                gids = [g for g in sid_to_gids.get(best_sid, []) if g in item_by_id]
                if not gids:
                    if best_sid in cont_sid_map:
                        gkey = (cont_sid_map[best_sid],)
                    else:
                        continue
                else:
                    gkey = tuple(sorted(set(gids), key=lambda g: order_in_items.get(g, 0)))
            lines_by_gkey.setdefault(gkey, []).append(li)
            gkey_of_line[li] = gkey
            sids_list = sids_by_gkey.setdefault(gkey, [])
            if best_sid not in sids_list:
                sids_list.append(best_sid)

        # Completeness catch-all: any short line that is translatable (not formula/math/preserved/table/email)
        # yet not claimed by any DB body sentence group (e.g. parser skipped it inside a figure zone with a
        # slightly different zone boundary) must still be translated inline via figure_labels, never left
        # as unredacted English.
        existing_label_boxes = [pymupdf.Rect(v["bbox"]) for v in figure_labels_geom]
        extra_added = 0
        for li in range(len(all_lines)):
            if not line_translatable(li) or li in fig_line_idx_set or gkey_of_line.get(li) is not None:
                continue
            l = all_lines[li]
            t = l["text"].strip()
            if len(t) > 110 or not re.search(r"[A-Za-z]{3,}", t):
                continue
            u = pymupdf.Rect(l["bbox"])
            if any((ex & u).width * (ex & u).height > 0.5 * max(1.0, u.width * u.height) for ex in existing_label_boxes):
                continue
            extra_added += 1
            lid = "vl3x_" + hashlib.sha1(f"{doc_id}:{page_number}:{json.dumps(_rect_list(u))}:{t}".encode()).hexdigest()[:20]
            figure_labels_geom.append({
                "label_id": lid,
                "bbox": _rect_list(u),
                "redact": [_rect_list(u)],
                "origin_y": round(l["origin_y"], 2),
                "orig_fs": round(l["size"], 2),
                "source_text": t,
                "origin": "vector",
                "zh_from_db": None,
            })
            fig_line_idx_set.add(li)
            existing_label_boxes.append(u)

        def _make_unit_from_lines(gids_u: list[str], active_lis: list[int], unit_id: str, kind_hint: str | None = None) -> dict[str, Any]:
            lis = sorted(set(active_lis), key=lambda i: (round(float(all_lines[i]["origin_y"]), 1), all_lines[i]["bbox"][0]))
            kinds_present = [item_by_id[g]["kind"] for g in gids_u if g in item_by_id]
            kind0 = "heading" if ("heading" in kinds_present or "title" in kinds_present) and not any(k == "caption" for k in kinds_present) else groups_kind(groups_present=gids_u, item_by_id=item_by_id)
            if kind_hint:
                kind0 = kind_hint
            if all(b_is_caption(li) for li in lis):
                kind0 = "caption"
            fs_med = float(statistics.median([all_lines[i]["size"] for i in lis]))
            if kind0 == "paragraph" and fs_med >= body_fs_med * 1.28 and len(lis) <= 2:
                first_txt = all_lines[lis[0]]["text"].strip()
                if len(first_txt) < 90 and not re.match(r"^\d+\.\d+", first_txt):
                    kind0 = "heading"

            x0 = min(all_lines[i]["bbox"][0] for i in lis)
            x1 = max(all_lines[i]["bbox"][2] for i in lis)
            y0 = min(all_lines[i]["bbox"][1] for i in lis)
            y1 = max(all_lines[i]["bbox"][3] for i in lis)
            owner_bis = sorted({all_lines[i]["block_bi"] for i in lis})
            draw_x0, draw_x1 = x0, x1
            if kind0 in ("paragraph", "list_item"):
                bis_rects = [pymupdf.Rect(b["bbox"]) for b in blocks if b["bi"] in owner_bis]
                if bis_rects and len({0 if r.x0 < pw * 0.48 else 1 for r in bis_rects}) == 1:
                    br_u = bis_rects[0]
                    for r_extra in bis_rects[1:]:
                        br_u = br_u | r_extra
                    if (x1 - x0) >= (br_u.width * 0.65):
                        draw_x0 = min(x0, br_u.x0)
                        draw_x1 = max(x1, br_u.x1)

            style, align = "body", "left"
            if kind0 == "title":
                style, align = "head", "center"
            elif kind0 == "heading":
                style = "head"
                col_c = self._col_center(all_lines, pymupdf.Rect(draw_x0, y0, draw_x1, y1))
                align = "center" if ((x1 - x0) < 170 and abs((x0 + x1) / 2.0 - col_c) < 14) else "left"

            top_li = min(lis, key=lambda i: (all_lines[i]["bbox"][1], -all_lines[i]["origin_y"]))
            u_sids: list[str] = []
            for g in gids_u:
                for s_id in (item_by_id[g].get("sentence_ids") or []):
                    if s_id not in u_sids:
                        u_sids.append(s_id)
            unit_redacts: list[list[float]] = []
            seen_ur: set[tuple] = set()
            for i in lis:
                for bx in (all_lines[i].get("member_boxes") or [all_lines[i]["bbox"]]):
                    rk = tuple(round(float(v), 2) for v in bx)
                    if rk not in seen_ur:
                        seen_ur.add(rk)
                        unit_redacts.append(_rect_list(pymupdf.Rect(bx)))
            return {
                "unit_id": unit_id,
                "group_ids": list(gids_u),
                "sentence_ids": u_sids,
                "kind": kind0,
                "style": style,
                "align": align,
                "rect": _rect_list(pymupdf.Rect(draw_x0, y0, draw_x1, y1)),
                "orig_first_baseline": round(all_lines[top_li]["origin_y"], 2),
                "orig_fs": round(fs_med, 2),
                "orig_color": list(all_lines[top_li]["color"]),
                "redact": unit_redacts,
                "sort_y": y0,
                "sort_x": x0,
            }

        base_page_item_by_gid = {it["id"]: it for it in items_geom}
        cand_block_units: list[dict[str, Any]] = []
        handled_parent_gids: set[str] = set()
        for gkey, lis0 in sorted(
            lines_by_gkey.items(),
            key=lambda kv: min(all_lines[i]["bbox"][1] for i in kv[1]),
        ):
            valid_gids = [g for g in gkey if g in base_page_item_by_gid and item_by_id[g].get("kind") not in ("formula", "reference") and item_by_id[g].get("translation_status") != "preserved"]
            if not valid_gids or not lis0:
                continue
            # Split lines into strictly contiguous single-column runs: NEVER bridge across a preserved
            # formula/math/reference line or another sentence's lines (which would trap Chinese under avail_bottom).
            lis_sorted = sorted(lis0, key=lambda i: (round(float(all_lines[i]["origin_y"]), 1), all_lines[i]["bbox"][0]))
            runs: list[list[int]] = []

            def _can_extend(prev_li: int, next_li: int, target_gkey: tuple) -> bool:
                pb, cb = all_lines[prev_li]["bbox"], all_lines[next_li]["bbox"]
                gap_y = cb[1] - pb[3]
                x_ov = min(pb[2], cb[2]) - max(pb[0], cb[0])
                if not (-3.0 <= gap_y <= 16.0 and abs(cb[0] - pb[0]) <= 55.0 and x_ov > 5.0):
                    return False
                cya = (pb[1] + pb[3]) / 2.0
                cyb = (cb[1] + cb[3]) / 2.0
                for lx, lb in enumerate(all_lines):
                    if lx == prev_li or lx == next_li:
                        continue
                    bb = lb["bbox"]
                    cyx = (bb[1] + bb[3]) / 2.0
                    if cya + 0.5 < cyx < cyb - 0.5 and (min(bb[2], cb[2]) - max(bb[0], cb[0])) > 10.0:
                        if gkey_of_line.get(lx) != target_gkey:
                            return False
                return True

            for li in lis_sorted:
                if runs and _can_extend(runs[-1][-1], li, gkey):
                    runs[-1].append(li)
                else:
                    runs.append([li])
            weights = [float(sum(max(1, len(all_lines[li]["text"])) for li in run)) for run in runs]
            slices_per_g: dict[str, list[str]] = {}
            if len(runs) > 1:
                handled_parent_gids.update(valid_gids)
                for g in valid_gids:
                    zh_g = (base_page_item_by_gid[g].get("translation") or "").strip()
                    slices_per_g[g] = _split_zh_proportional(zh_g, weights)

            for ri, run_lis in enumerate(runs):
                run_src_text = " ".join(all_lines[i]["text"] for i in run_lis).strip()
                if len(runs) == 1:
                    run_gids = valid_gids
                else:
                    run_gids = []
                    for g in valid_gids:
                        rg = f"{g}__r{ri}"
                        item_by_id[rg] = dict(
                            base_page_item_by_gid[g],
                            id=rg,
                            translation=slices_per_g[g][ri],
                            source_text=run_src_text,
                        )
                        run_gids.append(rg)
                u0 = _make_unit_from_lines(run_gids, run_lis, f"u_{run_gids[0][:10]}_{ri}")
                joined_u = " ".join(all_lines[i]["text"] for i in run_lis).strip()
                if u0["kind"] == "paragraph" and page_number == 1 and u0["rect"][1] < ph * 0.3 and doc_authors:
                    atok, btok = _token_set(doc_authors), _token_set(joined_u)
                    if atok and len(atok & btok) / max(1, len(atok)) >= 0.55:
                        continue
                cand_block_units.append(u0)

        # Guarantee EVERY translatable group with page-local bboxes and translation is included in some
        # candidate unit's group_ids — especially inline lead-in sentences sharing a physical line with
        # the next sentence (their lines are owned by one unit, so that unit must draw BOTH translations).
        present_cand_gids = {g for u in cand_block_units for g in u["group_ids"]}

        def _g_sort_key(g: str) -> tuple:
            base = re.sub(r"__r\d+$", "", g)
            suffix_m = re.search(r"__r(\d+)$", g)
            return (order_in_items.get(base, 999999), int(suffix_m.group(1)) if suffix_m else 0)

        for it in items_geom:
            gid = it["id"]
            if gid in present_cand_gids or gid in handled_parent_gids:
                continue
            kind_it = it.get("kind") or "paragraph"
            if kind_it in ("formula", "reference") or it.get("translation_status") == "preserved":
                continue
            if not (it.get("translation") or "").strip():
                continue
            rs_it = [_to_rect(b) for s_id in (it.get("sentence_ids") or []) for b in (sentence_bboxes.get(s_id) or [])]
            rs_it = [r for r in rs_it if r is not None]
            if not rs_it:
                continue
            best_u = None
            best_score = -1.0
            for u in cand_block_units:
                if not u.get("redact"):
                    continue
                ur = pymupdf.Rect(u["rect"])
                cnt = 0
                for r in rs_it:
                    rcx, rcy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
                    if any(rr[0] - 2 <= rcx <= rr[2] + 2 and rr[1] - 1.5 <= rcy <= rr[3] + 1.5 for rr in u["redact"]):
                        cnt += 1
                if cnt <= 0:
                    continue
                cov_frac = cnt / max(1, len(rs_it))
                r0 = rs_it[0]
                rcx, rcy = (r0.x0 + r0.x1) / 2.0, (r0.y0 + r0.y1) / 2.0
                dx = max(0.0, ur.x0 - rcx, rcx - ur.x1)
                dy = max(0.0, ur.y0 - rcy, rcy - ur.y1)
                dist = (dx * dx + dy * dy) ** 0.5
                score = 10.0 + cov_frac - min(5.0, dist) * 1e-3
                if score > best_score:
                    best_score = score
                    best_u = u
            if best_u is not None:
                best_u["group_ids"] = sorted(set(best_u["group_ids"] + [gid]), key=_g_sort_key)
                for s_id in (it.get("sentence_ids") or []):
                    if s_id not in best_u["sentence_ids"]:
                        best_u["sentence_ids"].append(s_id)
                present_cand_gids.add(gid)

        # Units from disjoint physical-line runs already have pairwise-disjoint redact rects and
        # pairwise-disjoint group_ids (multi-run groups use __rN keys). No intermediate union/dedupe
        # merging is needed or safe here: direct list keeps every unit and its exact line ownership.
        final_units: list[dict[str, Any]] = list(cand_block_units)

        # Safety net: any non-preserved group that already has a translation in DB but wasn't assigned to a
        # geometry unit (e.g. long sentence spanning segments) gets its own unit from its exact line rects.
        present_gids_fb = {g for u in final_units for g in u["group_ids"]}
        used_redact_keys_fb = {tuple(round(float(v), 2) for v in rr) for u in final_units for rr in u["redact"]}
        for it in items_geom:
            gid = it["id"]
            if gid in present_gids_fb or gid in handled_parent_gids:
                continue
            kind_it = it.get("kind") or "paragraph"
            if kind_it in ("formula", "reference") or it.get("translation_status") == "preserved":
                continue
            if not (it.get("translation") or "").strip():
                continue
            rs_fb: list[pymupdf.Rect] = []
            for s_id in (it.get("sentence_ids") or []):
                for bx in (sentence_bboxes.get(s_id) or []):
                    r0 = _to_rect(bx)
                    if r0 is not None:
                        rs_fb.append(r0)
            if not rs_fb and it.get("bbox"):
                r0 = _to_rect(it["bbox"])
                if r0 is not None:
                    rs_fb.append(r0)
            if not rs_fb:
                continue
            u_rb = rs_fb[0]
            for r0 in rs_fb[1:]:
                u_rb = u_rb | r0
            fb_lis: list[int] = []
            for li, l in enumerate(all_lines):
                if not line_translatable(li):
                    continue
                if kind_it != "caption" and b_is_caption(li):
                    continue
                lr = pymupdf.Rect(l["bbox"])
                lcx, lcy = (lr.x0 + lr.x1) / 2.0, (lr.y0 + lr.y1) / 2.0
                key_lr = tuple(round(float(v), 2) for v in lr)
                if key_lr in used_redact_keys_fb:
                    continue
                if any(rf.x0 - 2 <= lcx <= rf.x1 + 2 and rf.y0 - 2 <= lcy <= rf.y1 + 2 for rf in rs_fb):
                    fb_lis.append(li)
            if not fb_lis:
                continue
            fb_lis.sort(key=lambda li: (all_lines[li]["bbox"][1], all_lines[li]["bbox"][0]))
            top_li = min(fb_lis, key=lambda i: (all_lines[i]["bbox"][1], -all_lines[i]["origin_y"]))
            y0f = min(all_lines[i]["bbox"][1] for i in fb_lis)
            y1f = max(all_lines[i]["bbox"][3] for i in fb_lis)
            x0f = min(all_lines[i]["bbox"][0] for i in fb_lis)
            x1f = max(all_lines[i]["bbox"][2] for i in fb_lis)
            if (x1f - x0f) < 8:
                continue
            fb_red_list: list[list[float]] = []
            seen_fb_r: set[tuple] = set()
            for li in fb_lis:
                for bx in (all_lines[li].get("member_boxes") or [all_lines[li]["bbox"]]):
                    rk = tuple(round(float(v), 2) for v in bx)
                    if rk not in seen_fb_r:
                        seen_fb_r.add(rk)
                        fb_red_list.append(_rect_list(pymupdf.Rect(bx)))
                used_redact_keys_fb.add(tuple(round(float(v), 2) for v in all_lines[li]["bbox"]))
            fs_med_fb = float(statistics.median([all_lines[i]["size"] for i in fb_lis]))
            kind_fb = kind_it if kind_it in ("title", "heading", "caption", "list_item", "footnote") else "paragraph"
            final_units.append({
                "unit_id": f"fb_{gid[:10]}",
                "group_ids": [gid],
                "sentence_ids": list(it.get("sentence_ids") or []),
                "kind": kind_fb,
                "style": "head" if kind_fb in ("title", "heading") else "body",
                "align": "center" if kind_fb == "title" else "left",
                "rect": _rect_list(pymupdf.Rect(x0f, y0f, x1f, y1f)),
                "orig_first_baseline": round(all_lines[top_li]["origin_y"], 2),
                "orig_fs": round(fs_med_fb, 2),
                "orig_color": list(all_lines[top_li]["color"]),
                "redact": fb_red_list,
                "sort_y": y0f,
                "sort_x": x0f,
            })

        # Pre-filter units that actually have drawable text BEFORE redaction dedupe so dropped units
        # can never "claim" redact rects and starve surviving units of their original lines.
        pres_emails_sim0 = sorted({m.group(0) for l in all_lines if l["is_email"] for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", l["text"])})
        cands_text: list[tuple[dict, str, str | None]] = []
        for u in sorted(final_units, key=lambda x: (x["rect"][1], x["rect"][0])):
            t_u, _s_u, so_u = self._unit_text_and_spans(u, item_by_id, pres_emails_sim0)
            if t_u.strip():
                cands_text.append((u, t_u, so_u))

        # Global redact-line dedupe ONLY among surviving units (plus vector figure labels).
        fig_red_keys = {tuple(round(float(x), 2) for x in rr) for v in figure_labels_geom for rr in v["redact"]}
        claimed_redacts: set[tuple] = set(fig_red_keys)
        for u, _t, _so in cands_text:
            kept_r = []
            for rr in u["redact"]:
                t = tuple(round(float(v), 2) for v in rr)
                if t not in claimed_redacts:
                    claimed_redacts.add(t)
                    kept_r.append(rr)
            u["redact"] = kept_r

        # Slot-based deterministic typesetting: every unit owns disjoint original line slots (already
        # redacted on the page), so its Chinese lines sit on those exact original line baselines. This
        # NEVER drops a translated unit, never draws onto unredacted original lines, and never truncates text.
        oy_by_rect: dict[tuple, float] = {}
        for l in all_lines:
            k = tuple(round(float(v), 2) for v in l["bbox"])
            oy_by_rect[k] = float(l["origin_y"])
        pres_emails_sim = sorted({m.group(0) for l in all_lines if l["is_email"] for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", l["text"])})

        def _attach_slots(u: dict[str, Any]) -> bool:
            kept_r = sorted(u["redact"], key=lambda rr: (round(rr[1], 1), rr[0]))
            if not kept_r:
                return False
            u["redact"] = [_rect_list(pymupdf.Rect(rr)) for rr in kept_r]
            u["rect"] = [
                round(min(rr[0] for rr in kept_r), 2), round(min(rr[1] for rr in kept_r), 2),
                round(max(rr[2] for rr in kept_r), 2), round(max(rr[3] for rr in kept_r), 2),
            ]
            # Anchor slots: cluster near-identical baselines (within 4.5pt with horizontal overlap) into
            # one anchor so intra-unit slot baselines never stack on top of each other.
            raw_s = []
            for rr in kept_r:
                k = tuple(round(float(v), 2) for v in rr)
                oy = oy_by_rect.get(k, round(rr[1] + (rr[3] - rr[1]) * 0.80, 2))
                raw_s.append((float(rr[0]), float(oy), max(4.0, float(rr[2]) - float(rr[0]))))
            slot_info: list[tuple[float, float, float]] = []
            for s in sorted(raw_s, key=lambda t: (t[1], t[0])):
                if slot_info and abs(s[1] - slot_info[-1][1]) < 4.5:
                    prev = slot_info[-1]
                    nx0 = min(prev[0], s[0])
                    nw = max(prev[0] + prev[2], s[0] + s[2]) - nx0
                    slot_info[-1] = (nx0, max(prev[1], s[1]), nw)
                else:
                    slot_info.append(s)
            slot_info.sort(key=lambda t: t[1])
            u["slot_info"] = slot_info
            u["slot_left"] = float(u["rect"][0])
            max_slot_w = max(s[2] for s in slot_info)
            u["slot_wrap_w"] = round(min(pw * 0.62, max(max_slot_w, u["rect"][2] - u["rect"][0] if u["kind"] in ("paragraph", "list_item") else max_slot_w)), 2)
            u["orig_first_baseline"] = round(slot_info[0][1], 2)
            return True

        slot_units: list[dict[str, Any]] = []
        empty_slot_units: list[dict[str, Any]] = []
        for u, _t, _so in cands_text:
            u_text = u["redact"]
            u_copy = dict(u, redact=list(u_text))
            if _attach_slots(u_copy):
                slot_units.append(u_copy)
            else:
                empty_slot_units.append(u)

        # Any candidate whose slots were all claimed by earlier surviving units transfers its group_ids
        # to the surviving unit(s) that actually hold those redacted lines (guaranteed to exist).
        for u in empty_slot_units:
            orig_r = []  # lines covered by u originally came from its rect/sentence_bboxes
            rs_u = [_to_rect(b) for s_id in (u.get("sentence_ids") or []) for b in (sentence_bboxes.get(s_id) or [])]
            rs_u = [r for r in rs_u if r is not None]
            target_holder = None
            best_c = 0
            for holder in slot_units:
                cnt = 0
                for rr in holder["redact"]:
                    hcy = (rr[1] + rr[3]) / 2.0
                    if u["rect"][1] - 1.0 <= hcy <= u["rect"][3] + 1.0 and min(rr[2], u["rect"][2]) - max(rr[0], u["rect"][0]) > 10.0:
                        cnt += 1
                if rs_u:
                    cnt = 0
                    for r in rs_u:
                        rcx, rcy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
                        if any(rr[0] - 2 <= rcx <= rr[2] + 2 and rr[1] - 1.5 <= rr[3] + 1.5 for rr in holder["redact"]):
                            cnt += 1
                if cnt > best_c:
                    best_c = cnt
                    target_holder = holder
            if target_holder is None and slot_units:
                # Nearest holder in same column.
                ux0 = (u["rect"][0] + u["rect"][2]) / 2.0
                uy0 = (u["rect"][1] + u["rect"][3]) / 2.0
                target_holder = min(
                    slot_units,
                    key=lambda h: (max(0.0, h["rect"][0] - ux0, ux0 - h["rect"][2]) ** 2 + (h["rect"][1] - uy0) ** 2),
                )
            if target_holder is not None:
                target_holder["group_ids"] = sorted(
                    {g for g in (target_holder["group_ids"] + list(u["group_ids"]))},
                    key=_g_sort_key,
                )
                for s_id in (u.get("sentence_ids") or []):
                    if s_id not in target_holder["sentence_ids"]:
                        target_holder["sentence_ids"].append(s_id)

        # Merge-based polish: any rare pair of units with colliding drawn boxes merges into ONE unit
        # (disjoint combined slots, combined group_ids, internally non-overlapping layout). Unit count
        # strictly decreases on every merge so this converges deterministically to zero overlaps.
        def _unit_rds(u: dict) -> list[pymupdf.Rect]:
            t_u, _s_u, so_u = self._unit_text_and_spans(u, item_by_id, pres_emails_sim)
            lay_u = self._compute_unit_layout(u, t_u, font_style_override=so_u, page_w=pw)
            fsz = lay_u["fs"]
            return [pymupdf.Rect(d["x"], d["y"] - fsz * 0.86, d["x"] + d["w"], d["y"] + fsz * 0.22) for d in lay_u["lines"]]

        slot_rds = [_unit_rds(u) for u in slot_units]
        for _polish in range(min(60, len(slot_units) + 2)):
            merged_once = False
            for i in range(len(slot_units)):
                if merged_once:
                    break
                ui, rds_i = slot_units[i], slot_rds[i]
                for j in range(i + 1, len(slot_units)):
                    uj, rds_j = slot_units[j], slot_rds[j]
                    hit = any(not (a & b).is_empty and (a & b).height >= 2.0 and (a & b).width >= 3.0 for a in rds_i for b in rds_j)
                    if not hit:
                        continue
                    comb_g = sorted(set(ui["group_ids"] + uj["group_ids"]), key=_g_sort_key)
                    comb_s = list(dict.fromkeys(ui["sentence_ids"] + uj["sentence_ids"]))
                    seen_r = {tuple(round(float(v), 2) for v in rr) for rr in ui["redact"]}
                    comb_r = list(ui["redact"])
                    for rr in uj["redact"]:
                        rk = tuple(round(float(v), 2) for v in rr)
                        if rk not in seen_r:
                            comb_r.append(rr)
                            seen_r.add(rk)
                    ui["group_ids"] = comb_g
                    ui["sentence_ids"] = comb_s
                    ui["redact"] = comb_r
                    slot_units.pop(j)
                    slot_rds.pop(j)
                    if _attach_slots(ui):
                        slot_rds[i] = _unit_rds(ui)
                    merged_once = True
                    break
            if not merged_once:
                break
        # Final reconciliation pass on finalized units: canonical group IDs (stripping __rN run suffixes)
        # must appear exactly once across all units. Any group whose candidate units all lost their slots
        # to redaction dedupe gets attached to the unit(s) that actually redacted its sentence lines.
        present_canon = {re.sub(r"__r\d+$", "", g) for u in slot_units for g in u["group_ids"]}
        for it in items_geom:
            gid = it["id"]
            if gid in present_canon:
                continue
            kind_it = it.get("kind") or "paragraph"
            if kind_it in ("formula", "reference") or it.get("translation_status") == "preserved":
                continue
            if not (it.get("translation") or "").strip():
                continue
            rs_it = [_to_rect(b) for s_id in (it.get("sentence_ids") or []) for b in (sentence_bboxes.get(s_id) or [])]
            rs_it = [r for r in rs_it if r is not None]
            if not rs_it:
                continue
            best_u = None
            best_cnt = 0
            for u in slot_units:
                cnt = 0
                for r in rs_it:
                    rcx, rcy = (r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0
                    if any(rr[0] - 2 <= rcx <= rr[2] + 2 and rr[1] - 1.5 <= rcy <= rr[3] + 1.5 for rr in u["redact"]):
                        cnt += 1
                if cnt > best_cnt:
                    best_cnt = cnt
                    best_u = u
            if best_u is not None and best_cnt > 0:
                best_u["group_ids"] = sorted(set(best_u["group_ids"] + [gid]), key=_g_sort_key)
                for s_id in (it.get("sentence_ids") or []):
                    if s_id not in best_u["sentence_ids"]:
                        best_u["sentence_ids"].append(s_id)
                present_canon.add(gid)

        for u in slot_units:
            t_u, _s_u, so_u = self._unit_text_and_spans(u, item_by_id, pres_emails_sim)
            lay_u = self._compute_unit_layout(u, t_u, font_style_override=so_u, page_w=pw)
            u["exact_fs"] = round(float(lay_u["fs"]), 2)
        final_units = slot_units

        raster_regions = [{"index": i, "bbox": z} for i, z in enumerate(figure_zones)]
        vector_line_rects = [l["bbox"] for l in all_lines]
        return {
            "width": round(pw, 2),
            "height": round(ph, 2),
            "units": final_units,
            "items_by_id": item_by_id,
            "figure_labels_geom": figure_labels_geom,
            "raster_regions": raster_regions,
            "vector_lines": vector_line_rects,
            "figure_zones": figure_zones,
            "preserved_emails": sorted({m.group(0) for l in all_lines if l["is_email"] for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", l["text"])}),
        }

    def _unit_para_id(self, doc_id: str, sid: str) -> str | None:
        row = self.db.query_one("SELECT paragraph_id FROM sentences WHERE sentence_id=?", (sid,))
        return row["paragraph_id"] if row else None

    @staticmethod
    def _col_center(lines: list[dict[str, Any]], br: pymupdf.Rect) -> float:
        bxc = (br.x0 + br.x1) / 2.0
        cs = []
        for l in lines:
            r = pymupdf.Rect(l["bbox"])
            if r.width > 120 and (0 if (r.x0 + r.x1) / 2 < 306 else 1) == (0 if bxc < 306 else 1) and abs(r.y0 - br.y0) < 260:
                cs.append((r.x0 + r.x1) / 2.0)
        return statistics.median(cs) if cs else bxc

    # ---------- Figure label persistence & OCR preparation ----------

    def is_ocr_preparing(self, doc_id: str, page_number: int) -> bool:
        key0 = f"{doc_id}:{page_number}"
        if key0 in self._ocr_pending:
            return True
        for key in (key0, f"label-tr:{doc_id}:{page_number}"):
            t = self._prep_tasks.get(key)
            if t is not None and not t.done():
                return True
        return False

    def _is_ocr_done(self, doc_id: str, page_number: int) -> bool:
        row = self.db.query_one("SELECT value_json FROM app_settings WHERE key=?", (f"ocr_done:{doc_id}:{page_number}",))
        if not row:
            return False
        val = json_loads(row["value_json"], {})
        return val.get("sig") == self._parse_sig(doc_id)

    def _mark_ocr_done(self, doc_id: str, page_number: int) -> None:
        with self.db.connect(write=True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, updated_at) VALUES (?, ?, ?)",
                (f"ocr_done:{doc_id}:{page_number}", json_dumps({"sig": self._parse_sig(doc_id), "at": utc_now()}), utc_now()),
            )

    def _sync_vector_labels_to_db(self, doc_id: str, page_number: int, geom: dict[str, Any] | None = None) -> None:
        """Non-destructive, PK-safe sync of vector labels for this page.

        label_id includes doc_id + page_number + seq, and INSERT OR IGNORE plus per-batch dedupe guarantee
        a single label collision can never raise UNIQUE constraint failure (409) for the whole page.
        """
        if geom is None:
            geom = self._raw_geometry(doc_id, page_number)
        vgeom: list[dict[str, Any]] = []
        seen_lids: set[str] = set()
        for v in geom["figure_labels_geom"]:
            lid = v["label_id"]
            if lid in seen_lids:
                continue
            seen_lids.add(lid)
            vgeom.append(v)
        keep = {v["label_id"] for v in vgeom}
        now = utc_now()
        with self.db.connect(write=True) as conn:
            rows = conn.execute(
                "SELECT label_id, source_text, translation, is_manually_edited FROM figure_labels WHERE document_id=? AND page_number=? AND origin='vector'",
                (doc_id, page_number),
            ).fetchall()
            existing_map = {r["label_id"]: r for r in rows}
            prev_zh_by_src: dict[str, str] = {}
            for r in rows:
                if r["translation"] and not r["is_manually_edited"]:
                    prev_zh_by_src.setdefault(re.sub(r"\s+", " ", r["source_text"]).strip(), r["translation"])
            for lid in existing_map:
                if lid not in keep and not existing_map[lid]["is_manually_edited"]:
                    conn.execute("DELETE FROM figure_labels WHERE label_id=? AND document_id=? AND page_number=? AND is_manually_edited=0", (lid, doc_id, page_number))
            for v in vgeom:
                lid = v["label_id"]
                ex = existing_map.get(lid)
                if ex is None:
                    zh_init = v.get("zh_from_db") or prev_zh_by_src.get(re.sub(r"\s+", " ", v["source_text"]).strip())
                    conn.execute(
                        "INSERT OR IGNORE INTO figure_labels(label_id, document_id, page_number, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json, updated_at) "
                        "VALUES (?, ?, ?, ?, 'vector', ?, ?, 0, NULL, ?)",
                        (lid, doc_id, page_number, json.dumps(v["bbox"]), v["source_text"], zh_init, now),
                    )
                elif not ex["is_manually_edited"]:
                    zh_fill = v.get("zh_from_db")
                    if (ex["translation"] is None or ex["translation"] == "") and zh_fill:
                        conn.execute("UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=?", (zh_fill, now, lid))

    def get_page_meta(self, doc_id: str, page_number: int, sync_labels: bool = True) -> dict[str, Any]:
        geom = self._raw_geometry(doc_id, page_number)
        if sync_labels:
            want_lids = {v["label_id"] for v in geom["figure_labels_geom"]}
            have_rows = self.db.query_all(
                "SELECT label_id FROM figure_labels WHERE document_id=? AND page_number=? AND origin='vector'",
                (doc_id, page_number),
            )
            have_lids = {r["label_id"] for r in have_rows}
            if want_lids != have_lids:
                self._sync_vector_labels_to_db(doc_id, page_number, geom)
            else:
                # Sync translations for non-manual vector labels in case body item got translated later.
                self._sync_vector_label_translations(doc_id, geom)

        page_data = self.reader_service.get_page(doc_id, page_number)
        items_by_id = {it["id"]: it for it in page_data["items"]}
        if geom.get("items_by_id"):
            items_by_id.update(geom["items_by_id"])
        boxes: dict[str, list[list[float]]] = self._compute_group_boxes(geom, items_by_id)

        labels = self.db.query_all(
            "SELECT label_id, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json FROM figure_labels "
            "WHERE document_id=? AND page_number=? AND origin != 'marker'",
            (doc_id, page_number),
        )
        if not sync_labels:
            known_lids = {l["label_id"] for l in labels}
            for g in geom.get("figure_labels_geom") or []:
                if g["label_id"] not in known_lids:
                    labels.append({
                        "label_id": g["label_id"],
                        "bbox_json": json_dumps(g["bbox"]),
                        "origin": g.get("origin") or "vector",
                        "source_text": g["source_text"],
                        "translation": g.get("zh_from_db") or g["source_text"],
                        "is_manually_edited": False,
                    })
        fig_labels_out = []
        for l in labels:
            b = json_loads(l["bbox_json"], None)
            r = _to_rect(b)
            if r is None:
                continue
            zh = l["translation"] or l["source_text"]
            fig_labels_out.append({
                "label_id": l["label_id"],
                "bbox": _rect_list(r),
                "origin": l["origin"],
                "source_text": l["source_text"],
                "translation": zh,
                "is_manually_edited": bool(l["is_manually_edited"]),
                "manual_target": l["translation"],
            })
            boxes[f"fl:{l['label_id']}"] = [_rect_list(r)]

        self.schedule_ocr_for_page(doc_id, page_number)  # Self-guarded: policy + user-downloaded runtime + dedup
        ocr_done = self._is_ocr_done(doc_id, page_number) or not bool(geom["raster_regions"])
        policy_on = bool(self.effective_ocr_policy()["enabled"])
        return {
            "page_number": page_number,
            "width": geom["width"],
            "height": geom["height"],
            "boxes": boxes,
            "figure_labels": fig_labels_out,
            "ocr_needed": (not ocr_done) and policy_on and (not self.is_ocr_preparing(doc_id, page_number)),
            "ocr_running": self.is_ocr_preparing(doc_id, page_number),
            "ocr_done": ocr_done,
        }

    def _sync_vector_label_translations(self, doc_id: str, geom: dict[str, Any]) -> None:
        with self.db.connect(write=True) as conn:
            for v in geom["figure_labels_geom"]:
                zh = v.get("zh_from_db")
                if zh and zh != v.get("source_text"):
                    conn.execute(
                        "UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=? AND is_manually_edited=0 AND translation IS NULL",
                        (zh, utc_now(), v["label_id"]),
                    )

    def effective_ocr_policy(self) -> dict[str, Any]:
        """Resolve per-route bitmap OCR policy: three independent flags, ALL default False (no OCR by default).

        Each provider route (ct2_nmt / llama_cpp / external_api) has its own boolean in translation settings:
        ocr_enabled_nmt, ocr_enabled_llama, ocr_enabled_api. Only the active provider's own flag applies.
        When enabled, recognition uses the single OCR model (GLM-OCR) after RapidOCR box detection; labels are
        translated by the active provider's text translator. Native vector labels never enter OCR.
        """
        from ..config import supports_local_llama

        tr = self.settings_service.get_group("translation")

        mm = self.model_manager
        if getattr(mm, "provider_override", None) is not None:
            provider = "ct2_nmt" if getattr(mm.provider_override, "kind", None) == "ct2_nmt" else "llama_cpp"
        else:
            provider = str(self.settings_service.get_group("model").get("provider") or "ct2_nmt")

        if not supports_local_llama():
            return {
                "enabled": False, "recognizer": "", "provider": provider,
                "prerequisites_ready": False, "missing": "intel_build",
                "reason": "当前版本直接翻译正文与原生标签。",
            }

        flag_key = (
            "ocr_enabled_nmt" if provider == "ct2_nmt"
            else ("ocr_enabled_api" if provider == "external_api" else "ocr_enabled_llama")
        )
        flag_on = bool(tr.get(flag_key, False))
        base = {"provider": provider, "flag_key": flag_key, "flag_on": flag_on}

        if not flag_on:
            return {**base, "enabled": False, "recognizer": "", "prerequisites_ready": False, "missing": "disabled_for_route",
                    "reason": "当前路线未开启图内文字识别（高级设置中可独立开启）；正文与原生矢量标签直接翻译。"}

        runtime_ready = self.ocr_runtime.is_installed()
        glm_ready = self.ocr_service.resolve_files() is not None
        if not runtime_ready:
            return {**base, "enabled": True, "recognizer": "glm", "prerequisites_ready": False, "missing": "ocr_runtime",
                    "reason": "本路线已开启图内识别，但组件尚未下载（在本页「高级设置」中下载后自动生效）。"}
        if not glm_ready:
            return {**base, "enabled": True, "recognizer": "glm", "prerequisites_ready": False, "missing": "glm_weights",
                    "reason": "本路线已开启图内识别，还需下载识别模型（在本页「高级设置」中下载后自动生效）。"}
        return {**base, "enabled": True, "recognizer": "glm", "prerequisites_ready": True, "missing": "",
                "reason": "本路线图内文字识别已生效：仅处理位图内像素文字，翻译由当前正文翻译引擎完成。"}

    def schedule_ocr_for_page(self, doc_id: str, page_number: int) -> bool:
        """Thread-safe OCR scheduler (safe to call from asyncio loop or to_thread worker threads)."""
        if self._shutting_down or self._is_ocr_done(doc_id, page_number):
            return False
        key = f"{doc_id}:{page_number}"
        with self._ocr_gate:
            if key in self._ocr_pending:
                return False
        policy = self.effective_ocr_policy()
        if not policy["enabled"] or not policy["prerequisites_ready"]:
            return False
        if not self.ocr_runtime.is_installed():
            return False
        self.ocr_runtime.activate()
        if self.is_ocr_preparing(doc_id, page_number):
            return False
        geom = self._raw_geometry(doc_id, page_number)
        if not geom["raster_regions"]:
            return False

        loop = self._ocr_loop
        if loop is None or loop.is_closed():
            try:
                loop = asyncio.get_running_loop()
                self._ocr_loop = loop
            except RuntimeError:
                return False

        with self._ocr_gate:
            if key in self._ocr_pending:
                return False
            self._ocr_pending.add(key)

        def _launch() -> None:
            with self._ocr_gate:
                self._ocr_pending.discard(key)
            if self._shutting_down:
                return
            existing = self._prep_tasks.get(key)
            if existing is not None and not existing.done():
                return
            t = asyncio.create_task(self._prepare_page_ocr_async(doc_id, page_number), name=f"fig-ocr-{doc_id[:6]}-{page_number}")
            self._prep_tasks[key] = t
            t.add_done_callback(lambda task: self._on_ocr_task_done(key, doc_id, page_number, task))

        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            _launch()
        else:
            loop.call_soon_threadsafe(_launch)
        return True

    def _on_ocr_task_done(self, key: str, doc_id: str, page_number: int, task: asyncio.Task) -> None:
        with self._ocr_gate:
            self._ocr_pending.discard(key)
        self._on_prep_done(doc_id, page_number, task)

    @staticmethod
    def _rapid_full_threadsafe(arr) -> list:
        """Run full RapidOCR pipeline (det + cls + rec) on a numpy BGR/RGB image; returns list of [box, text, score]."""
        ocr = _get_rapid_ocr()
        with _DET_RUN_LOCK:
            out, _ = ocr(arr)
            return list(out) if out else []

    def _on_prep_done(self, doc_id: str, page_number: int, t: asyncio.Task) -> None:
        try:
            exc = t.exception() if not t.cancelled() else None
            if exc:
                logger.warning("Figure OCR task exception on %s p%s: %s", doc_id[:8], page_number, exc)
        except Exception:
            pass
        self._emit("page.layout_updated", {"document_id": doc_id, "page_number": page_number, "reason": "figure_ocr_done"})

    async def _prepare_page_ocr_async(self, doc_id: str, page_number: int) -> None:
        import numpy as np

        policy = self.effective_ocr_policy()
        if not policy["enabled"] or not policy["prerequisites_ready"]:
            return
        recognizer_kind = str(policy.get("recognizer") or "")

        # Serialize whole-page OCR passes (max 1 page in flight) so prefetching many pages never piles up models/CPU.
        if self._ocr_sem is None:
            self._ocr_sem = asyncio.Semaphore(1)
        async with self._ocr_sem:
            if self._shutting_down:
                return
            policy2 = self.effective_ocr_policy()
            if not policy2["enabled"] or not policy2["prerequisites_ready"]:
                return
            recognizer_kind = str(policy2.get("recognizer") or recognizer_kind)

            try:
                geom = self._raw_geometry(doc_id, page_number)
                regions = list(geom["raster_regions"])
                pdf_path = self.doc_service.pdf_path_for(self.doc_service.get_row(doc_id, include_deleted=True))

                if recognizer_kind == "rapid":
                    # Pure CPU RapidOCR full pipeline (det + cls + rec), zero llama / GLM-OCR process involved.
                    for rr in regions:
                        if self._shutting_down:
                            break
                        r_img = _to_rect(rr["bbox"])
                        if r_img is None or r_img.width < 50 or r_img.height < 30:
                            continue
                        dpi_det = 170
                        with pymupdf.open(str(pdf_path)) as pdf:
                            page = pdf.load_page(page_number - 1)
                            pix = page.get_pixmap(dpi=dpi_det, clip=r_img, alpha=False)
                            full_pix = page.get_pixmap(dpi=100, alpha=False)
                        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3].copy()
                        try:
                            full_out = await asyncio.wait_for(asyncio.to_thread(self._rapid_full_threadsafe, arr), timeout=25.0)
                        except Exception as exc:
                            logger.info("RapidOCR full recognition skipped on p%s: %s", page_number, exc)
                            continue
                        scale = dpi_det / 72.0
                        for entry in full_out[:40]:
                            try:
                                box, text, score = entry[0], str(entry[1] or ""), float(entry[2] or 0.0)
                            except Exception:
                                continue
                            if score < 0.45:
                                continue
                            clean = re.sub(r"\s+", " ", text).strip(" \t\r\n•·-—")
                            if len(clean) < 2 or not re.search(r"[A-Za-z]", clean):
                                continue
                            pts = np.array(box).reshape(-1, 2)
                            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
                            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
                            pr = pymupdf.Rect(r_img.x0 + x0 / scale, r_img.y0 + y0 / scale, r_img.x0 + x1 / scale, r_img.y0 + y1 / scale)
                            if pr.width < 10 or pr.height < 4:
                                continue
                            if any(_rect_overlap_of(pr, pymupdf.Rect(vl[0] - 2.0, vl[1] - 1.5, vl[2] + 2.0, vl[3] + 1.5)) > 0.05 for vl in geom["vector_lines"]):
                                continue
                            bg = self._sample_bg_color(full_pix, pr)
                            self._save_ocr_label(doc_id, page_number, pr, clean, list(bg))
                else:
                    # GLM-OCR visual recognition (llama default route): RapidOCR det boxes -> GLM-OCR crop recognition.
                    for rr in regions:
                        if self._shutting_down:
                            break
                        r_img = _to_rect(rr["bbox"])
                        if r_img is None or r_img.width < 50 or r_img.height < 30:
                            continue
                        dpi_det = 170
                        with pymupdf.open(str(pdf_path)) as pdf:
                            page = pdf.load_page(page_number - 1)
                            pix = page.get_pixmap(dpi=dpi_det, clip=r_img, alpha=False)
                            full_pix = page.get_pixmap(dpi=100, alpha=False)
                        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
                        try:
                            det_out = await asyncio.wait_for(asyncio.to_thread(self._detect_boxes_threadsafe, arr), timeout=25.0)
                        except Exception as exc:
                            logger.info("RapidOCR detection timeout/error on p%s: %s", page_number, exc)
                            continue

                        scale = dpi_det / 72.0
                        raw_boxes: list[pymupdf.Rect] = []
                        for box in det_out:
                            pts = np.array(box).reshape(-1, 2)
                            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
                            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
                            pr = pymupdf.Rect(r_img.x0 + x0 / scale, r_img.y0 + y0 / scale, r_img.x0 + x1 / scale, r_img.y0 + y1 / scale)
                            if pr.width < 12 or pr.height < 5:
                                continue
                            if any(_rect_overlap_of(pr, pymupdf.Rect(vl[0] - 2.0, vl[1] - 1.5, vl[2] + 2.0, vl[3] + 1.5)) > 0.05 for vl in geom["vector_lines"]):
                                continue
                            raw_boxes.append(pr)

                        groups = self._group_ocr_boxes(raw_boxes)
                        with pymupdf.open(str(pdf_path)) as pdf:
                            page = pdf.load_page(page_number - 1)
                            for grect in groups[:40]:
                                crop = pymupdf.Rect(grect.x0 - 2.5, grect.y0 - 1.5, grect.x1 + 2.5, grect.y1 + 1.5) & page.rect
                                if crop.width < 6 or crop.height < 4:
                                    continue
                                cpix = page.get_pixmap(dpi=220, clip=crop, alpha=False)
                                png_bytes = cpix.tobytes("png")
                                try:
                                    text = await asyncio.wait_for(self.ocr_service.recognize_text(png_bytes), timeout=45.0)
                                except Exception as exc:
                                    logger.info("GLM-OCR recognition skipped on p%s: %s", page_number, exc)
                                    continue
                                clean = re.sub(r"\s+", " ", text).strip(" \t\r\n•·-—")
                                if len(clean) < 2 or not re.search(r"[A-Za-z\u4e00-\u9fff]", clean):
                                    continue
                                bg = self._sample_bg_color(full_pix, grect)
                                self._save_ocr_label(doc_id, page_number, grect, clean, list(bg))

                # Translate new OCR labels (+ untranslated vector labels) via active provider (NMT direct / LLM prompt).
                await self._translate_pending_figure_labels(doc_id, page_number)
                self._mark_ocr_done(doc_id, page_number)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Figure OCR preparation error on page %s: %s", page_number, exc)
                self._mark_ocr_done(doc_id, page_number)
            finally:
                self._emit("page.layout_updated", {"document_id": doc_id, "page_number": page_number, "reason": "figure_ocr_finished"})

    def _detect_boxes_threadsafe(self, arr) -> list:
        ocr = _get_rapid_ocr()  # Uses separate _DET_INIT_LOCK -> never nested deadlock with _DET_RUN_LOCK.
        with _DET_RUN_LOCK:
            out = ocr.text_det(arr)
            boxes = out[0] if isinstance(out, tuple) else out
            return list(boxes) if boxes is not None else []

    @staticmethod
    def _group_ocr_boxes(boxes: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
        if not boxes:
            return []
        ordered = sorted(boxes, key=lambda r: (round(r.y0, 1), r.x0))
        groups: list[list[pymupdf.Rect]] = [[ordered[0]]]
        for b in ordered[1:]:
            placed = False
            for g in groups:
                gu = g[0]
                for x in g[1:]:
                    gu = gu | x
                gh = gu.height / max(1, len(g))
                gap = b.y0 - gu.y1
                xov = min(gu.x1, b.x1) - max(gu.x0, b.x0)
                minw = max(1.0, min(gu.width, b.width))
                if -1.5 <= gap <= max(4.5, gh * 0.55) and xov >= 0.40 * minw:
                    g.append(b)
                    placed = True
                    break
            if not placed:
                groups.append([b])
        out = []
        for g in groups:
            u = g[0]
            for x in g[1:]:
                u = u | x
            out.append(u)
        return sorted(out, key=lambda r: (round(r.y0, 1), r.x0))

    @staticmethod
    def _sample_bg_color(pix, rect: pymupdf.Rect) -> tuple[float, float, float]:
        import numpy as np

        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        s = 100.0 / 72.0
        x0, x1 = max(0, int((rect.x0 - 5) * s)), min(pix.width, int((rect.x1 + 5) * s))
        y0, y1 = max(0, int((rect.y0 - 5) * s)), min(pix.height, int((rect.y1 + 5) * s))
        ix0, ix1 = max(0, int((rect.x0 - 0.5) * s)), min(pix.width, int((rect.x1 + 0.5) * s))
        iy0, iy1 = max(0, int((rect.y0 - 0.5) * s)), min(pix.height, int((rect.y1 + 0.5) * s))
        if x1 <= x0 or y1 <= y0:
            return (1.0, 1.0, 1.0)
        patch = arr[y0:y1, x0:x1, :3].astype(np.int32)
        mask = np.ones((y1 - y0, x1 - x0), dtype=bool)
        yy0, yy1 = max(0, iy0 - y0), min(y1 - y0, iy1 - y0)
        xx0, xx1 = max(0, ix0 - x0), min(x1 - x0, ix1 - x0)
        if yy1 > yy0 and xx1 > xx0:
            mask[yy0:yy1, xx0:xx1] = False
        ring = patch[mask]
        if len(ring) < 6:
            return (1.0, 1.0, 1.0)
        med = np.median(ring, axis=0) / 255.0
        return (float(med[0]), float(med[1]), float(med[2]))

    def _save_ocr_label(self, doc_id: str, page_number: int, bbox: pymupdf.Rect, text: str, bg: list[float]) -> None:
        bkey = json.dumps(_rect_list(bbox))
        lid = "fl" + hashlib.sha1(f"{doc_id}:{page_number}:{bkey}".encode()).hexdigest()[:16]
        with self.db.connect(write=True) as conn:
            existing = conn.execute("SELECT label_id, is_manually_edited FROM figure_labels WHERE label_id=?", (lid,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE figure_labels SET source_text=?, translation=CASE WHEN COALESCE(source_text,'') != ? THEN NULL ELSE translation END, bg_color_json=?, updated_at=? WHERE label_id=? AND is_manually_edited=0",
                    (text, text, json_dumps(bg), utc_now(), lid),
                )
            else:
                conn.execute(
                    "INSERT INTO figure_labels(label_id, document_id, page_number, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json, updated_at) "
                    "VALUES (?, ?, ?, ?, 'ocr', ?, NULL, 0, ?, ?)",
                    (lid, doc_id, page_number, bkey, text, json_dumps(bg), utc_now()),
                )

    async def _translate_pending_figure_labels(self, doc_id: str, page_number: int | None = None) -> None:
        from .protection import protect_text, restore_text

        sql = "SELECT label_id, source_text FROM figure_labels WHERE document_id=? AND (translation IS NULL OR translation='') AND is_manually_edited=0"
        args: tuple = (doc_id,)
        if page_number is not None:
            sql += " AND page_number=?"
            args = (doc_id, page_number)
        rows = self.db.query_all(sql, args)
        if not rows:
            return

        # Filter rows that are pure acronyms/digits/symbols with no lowercase English word -> keep original verbatim immediately.
        immediate: dict[str, str] = {}
        todo_rows = []
        for r in rows:
            src = r["source_text"].strip()
            if not re.search(r"[a-z]{2,}", src):
                # Pure uppercase acronyms / symbol codes (PCL-SD, SOD, RGB/D/T) stay verbatim.
                immediate[r["label_id"]] = src
            else:
                todo_rows.append(r)
        if immediate:
            with self.db.connect(write=True) as conn:
                for lid, txt in immediate.items():
                    conn.execute("UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=? AND is_manually_edited=0", (txt, utc_now(), lid))

        if not todo_rows:
            return
        provider = None
        try:
            provider = self.model_manager.get_translation_provider()
        except Exception:
            provider = None
        if provider is None:
            try:
                ok, _ = await self.model_manager.ensure_available_for_worker()
                if ok:
                    provider = self.model_manager.get_translation_provider()
            except Exception:
                provider = None
        if provider is None:
            return

        async def _run_batch_once(rows_sub: list[dict]) -> None:
            if not rows_sub:
                return
            # NMT path: direct label translation with literal segmentation — never send Chinese JSON prompts
            # to a seq2seq model (it cannot follow prompt instructions and would output non-JSON gibberish).
            if getattr(provider, "kind", None) == "ct2_nmt":
                from .translator import BatchItem, TranslationEngine

                engine = TranslationEngine(provider)
                for chunk_start in range(0, len(rows_sub), 32):
                    chunk = rows_sub[chunk_start : chunk_start + 32]
                    try:
                        items = [BatchItem(sentence_id=r["label_id"], source_text=r["source_text"], kind="label") for r in chunk]
                        outs, _ = await engine.translate_batch(items)
                        by_id = {o.sentence_id: o.translation for o in outs}
                        with self.db.connect(write=True) as conn:
                            for r in chunk:
                                z_clean = _clean_zh_text((by_id.get(r["label_id"]) or "").strip())
                                if z_clean and "__AC" not in z_clean:
                                    conn.execute(
                                        "UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=? AND is_manually_edited=0",
                                        (z_clean, utc_now(), r["label_id"]),
                                    )
                    except Exception as exc:
                        logger.info("NMT figure label batch failed: %s", exc)
                return
            # PLaMo PFML3 path: labels are translated one-by-one in PFML3 (never via JSON prompt chat).
            if getattr(provider, "model_profile", None) == "plamo_pfml3" and getattr(provider, "complete_text", None) is not None:
                from .translator import BatchItem, TranslationEngine

                engine = TranslationEngine(provider, prompt_profile="plamo_pfml3")
                conc = 4 if getattr(provider, "model_profile", None) == "plamo_pfml3" else 2
                for chunk_start in range(0, len(rows_sub), 16):
                    chunk = rows_sub[chunk_start : chunk_start + 16]
                    try:
                        items = [BatchItem(sentence_id=r["label_id"], source_text=r["source_text"], kind="label") for r in chunk]
                        outs, _ = await engine.translate_batch(items, provider_settings={"plamo_parallelism": conc})
                        by_id = {o.sentence_id: o.translation for o in outs}
                        with self.db.connect(write=True) as conn:
                            for r in chunk:
                                z_clean = _clean_zh_text((by_id.get(r["label_id"]) or "").strip())
                                if z_clean and "<|plamo" not in z_clean and "__AC" not in z_clean:
                                    conn.execute(
                                        "UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=? AND is_manually_edited=0",
                                        (z_clean, utc_now(), r["label_id"]),
                                    )
                    except Exception as exc:
                        logger.info("PLaMo figure label batch failed: %s", exc)
                return
            for chunk_start in range(0, len(rows_sub), 10):
                chunk = rows_sub[chunk_start : chunk_start + 10]
                prots = [protect_text(r["source_text"]) for r in chunk]
                items_text = "\n".join(f"{i+1}. {prots[i].text}" for i in range(len(chunk)))
                prompt = (
                    "你是学术图表标签翻译器。把下面编号列表中的英文图表标签逐项翻译成简洁、自然的学术中文短标签。\n"
                    "规则：1) 形如 __AC0__、__AC1__ 的占位符代表不可翻译的缩写或模型名，必须在译文中各原样出现一次；\n"
                    "2) 只翻译普通英文单词，中文标签要简短（例如 Deep Network -> 深度网络，Pre-trained -> 预训练，Knowledge Transfer -> 知识迁移，Saliency Cue -> 显著线索，Extractor -> 提取器，Learnable -> 可学习的，Frozen -> 冻结）；\n"
                    f'3) 严格输出 JSON：{{"translations":[{{"id":"1","text":"中文标签"}}]}}，必须包含全部 {len(chunk)} 项（id 为 "1" 到 "{len(chunk)}"），不要遗漏任何一项，不要多余解释。\n\n'
                    + items_text
                )
                try:
                    raw = await provider.chat(
                        [{"role": "user", "content": prompt}],
                        max_tokens=max(800, len(chunk) * 100),
                        temperature=0.2,
                        json_mode=True,
                    )
                    from .translator import parse_model_payload

                    zh_map = parse_model_payload(raw, [str(i) for i in range(1, len(chunk) + 1)])
                    with self.db.connect(write=True) as conn:
                        for idx, r in enumerate(chunk, start=1):
                            z_raw = zh_map.get(str(idx))
                            if z_raw:
                                z_restored, _ = restore_text(z_raw, prots[idx - 1], strict=False)
                                z_clean = _clean_zh_text(z_restored)
                                if z_clean and "__AC" not in z_clean:
                                    conn.execute(
                                        "UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=? AND is_manually_edited=0",
                                        (z_clean, utc_now(), r["label_id"]),
                                    )
                except Exception as exc:
                    logger.info("Figure label batch chunk failed: %s", exc)

        # Up to 3 batch passes on remaining NULL labels (recovers IDs omitted by model in previous JSON).
        remaining = todo_rows
        for _pass in range(3):
            ids = [r["label_id"] for r in remaining]
            if not ids:
                break
            ph = ",".join("?" for _ in ids)
            remaining = self.db.query_all(
                f"SELECT label_id, source_text FROM figure_labels WHERE label_id IN ({ph}) AND (translation IS NULL OR translation='')",
                tuple(ids),
            )
            if not remaining:
                break
            await _run_batch_once(remaining)

        # Final single-string plain fallback for stubborn missing rows (never leave NULL due to batch omission).
        ids = [r["label_id"] for r in todo_rows]
        if ids and not (getattr(provider, "model_profile", None) == "plamo_pfml3"):
            ph = ",".join("?" for _ in ids)
            stragglers = self.db.query_all(
                f"SELECT label_id, source_text FROM figure_labels WHERE label_id IN ({ph}) AND (translation IS NULL OR translation='') AND is_manually_edited=0",
                tuple(ids),
            )
            for r in stragglers[:24]:
                src = r["source_text"]
                acrs = re.findall(r"\b[A-Z]{2,}(?:-[A-Z0-9]+)*\b", src)
                acr_note = f"以下缩写必须原样保留：{'、'.join(acrs)}。" if acrs else ""
                try:
                    raw = await provider.chat(
                        [{"role": "user", "content": f"把图表标签「{src}」翻译成简洁中文短标签（10个汉字以内）。{acr_note}只输出译文，不要标点解释。"}],
                        max_tokens=80,
                        temperature=0.1,
                        json_mode=False,
                    )
                    z = (raw or "").strip().strip('"“”。.\n')
                    if z and len(z) <= 40:
                        with self.db.connect(write=True) as conn:
                            conn.execute("UPDATE figure_labels SET translation=?, updated_at=? WHERE label_id=? AND is_manually_edited=0", (_clean_zh_text(z), utc_now(), r["label_id"]))
                except Exception as exc:
                    logger.info("Figure label single fallback failed: %s", exc)

    def update_figure_label(self, label_id: str, text: str) -> dict[str, Any]:
        cleaned = (text or "").strip()
        if not cleaned:
            raise AppError(400, "标签译文不能为空。", "EMPTY_TRANSLATION")
        row = self.db.query_one("SELECT * FROM figure_labels WHERE label_id=?", (label_id,))
        if not row:
            raise AppError(404, "图内标签不存在。", "FIGURE_LABEL_NOT_FOUND")
        now = utc_now()
        with self.db.connect(write=True) as conn:
            conn.execute(
                "UPDATE figure_labels SET translation=?, is_manually_edited=1, updated_at=? WHERE label_id=?",
                (cleaned, now, label_id),
            )
        self._emit("page.layout_updated", {"document_id": row["document_id"], "page_number": row["page_number"], "reason": "label_edit"})
        self._emit("sentence.updated", {"document_id": row["document_id"], "page_number": row["page_number"], "sentence_id": label_id})
        return {"label_id": label_id, "translation": cleaned, "revision": 1, "updated_at": now}

    # ---------- Translated page rendering ----------

    async def render_translated_page_image(self, doc_id: str, page_number: int, dpi: int = 160) -> tuple[bytes, str, bool]:
        dpi = max(72, min(int(dpi or 160), 320))
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        sha8 = (row.get("sha256") or "nohash")[:12]
        # Sync vector labels first so their translations are included in text signature.
        geom = self._raw_geometry(doc_id, page_number)
        self._sync_vector_labels_to_db(doc_id, page_number, geom)
        self._sync_vector_label_translations(doc_id, geom)

        psig = self._page_text_sig(doc_id, page_number)
        etag = f'"{doc_id[:10]}-{sha8}-{page_number}-{dpi}-{psig}"'
        cache_dir = self._cache_dir("translated_pages")
        target = cache_dir / f"{doc_id}-{sha8}-{page_number}-{dpi}-{psig}.jpg"
        if target.is_file() and target.stat().st_size > 500:
            return target.read_bytes(), etag, True

        # Cheap ocr_needed evaluation without running full get_page_meta layout pass.
        ocr_done = self._is_ocr_done(doc_id, page_number) or not bool(geom["raster_regions"])
        ocr_needed = (not ocr_done) and (not self.is_ocr_preparing(doc_id, page_number))
        if ocr_needed:
            self.schedule_ocr_for_page(doc_id, page_number)
        untrans_n = self.db.query_one(
            "SELECT COUNT(*) AS c FROM figure_labels WHERE document_id=? AND page_number=? AND (translation IS NULL OR translation='') AND is_manually_edited=0",
            (doc_id, page_number),
        )["c"]
        if untrans_n and not self.is_ocr_preparing(doc_id, page_number) and self.model_manager.provider_configured():
            ltask_key = f"label-tr:{doc_id}:{page_number}"
            lt = self._prep_tasks.get(ltask_key)
            if lt is None or lt.done():
                self._prep_tasks[ltask_key] = asyncio.create_task(self._label_translate_then_emit(doc_id, page_number))

        data = await asyncio.to_thread(self._render_sync, doc_id, page_number, dpi, cache_dir, sha8)
        return data, etag, True

    def _render_sync(self, doc_id: str, page_number: int, dpi: int, cache_dir: Path, sha8: str) -> bytes:
        with _RENDER_SEMAPHORE:
            # Double-checked cache + compute geometry once and psig inside lock to keep file name & bytes coherent.
            psig = self._page_text_sig(doc_id, page_number)
            target = cache_dir / f"{doc_id}-{sha8}-{page_number}-{dpi}-{psig}.jpg"
            if target.is_file() and target.stat().st_size > 500:
                return target.read_bytes()
            geom = self._raw_geometry(doc_id, page_number)
            self._sync_vector_labels_to_db(doc_id, page_number, geom)
            self._sync_vector_label_translations(doc_id, geom)
            psig = self._page_text_sig(doc_id, page_number)
            target = cache_dir / f"{doc_id}-{sha8}-{page_number}-{dpi}-{psig}.jpg"
            if target.is_file() and target.stat().st_size > 500:
                return target.read_bytes()
            page_data = self.reader_service.get_page(doc_id, page_number)
            items_by_id = {it["id"]: it for it in page_data["items"]}
            if geom.get("items_by_id"):
                items_by_id.update(geom["items_by_id"])
            db_labels = self.db.query_all(
                "SELECT label_id, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json FROM figure_labels WHERE document_id=? AND page_number=? AND origin != 'marker'",
                (doc_id, page_number),
            )
            geom_vlabels = {v["label_id"]: v for v in geom["figure_labels_geom"]}

            pdf_path = self.doc_service.pdf_path_for(self.doc_service.get_row(doc_id, include_deleted=True))
            with pymupdf.open(str(pdf_path)) as pdf:
                page = pdf.load_page(page_number - 1)
                self._apply_translations_to_page(page, geom, items_by_id, db_labels, geom_vlabels)
                pix = page.get_pixmap(dpi=dpi, alpha=False)
                jpeg = pix.tobytes("jpeg", jpg_quality=92)

            tmp = target.with_suffix(f".tmp-{os.getpid()}-{threading.get_ident()}.jpg")
            tmp.write_bytes(jpeg)
            os.replace(tmp, target)
            return jpeg

    def _apply_translations_to_page(self, page, geom: dict, items_by_id: dict, db_labels: list, geom_vlabels: dict) -> None:
        # Filter out narrow/skinny strip artifacts so their original lines are left untouched.
        usable_units = self._usable_units(geom)
        geom = {**geom, "units": usable_units}

        # 1. Compute content-stream redaction quads (padded for italic containment, fill=False -> no cover).
        redacts: set[tuple] = set()
        for u in usable_units:
            for rr in u["redact"]:
                redacts.add(tuple(rr))
        for v in geom_vlabels.values():
            for rr in v["redact"]:
                redacts.add(tuple(rr))
        for rkey in redacts:
            base_r = pymupdf.Rect(rkey)
            page.add_redact_annot(pymupdf.Rect(base_r.x0 - 2.4, base_r.y0 - 0.6, base_r.x1 + 2.4, base_r.y1 + 0.6), fill=False, cross_out=False)
        if redacts:
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)

            # Pass 2: MuPDF occasionally skips glyphs touching overlapping redaction quads. Find remaining
            # characters whose center still lies inside target line rects and redact in tight disjoint runs.
            target_line_rects = [pymupdf.Rect(rkey) for rkey in redacts]
            y_buckets: dict[int, list[pymupdf.Rect]] = {}
            for tr in target_line_rects:
                for bk in range(int(tr.y0 // 12) - 1, int(tr.y1 // 12) + 2):
                    y_buckets.setdefault(bk, []).append(tr)

            def _in_target(cb: pymupdf.Rect) -> bool:
                cx, cy = (cb.x0 + cb.x1) / 2.0, (cb.y0 + cb.y1) / 2.0
                for tr in y_buckets.get(int(cy // 12), []):
                    if tr.x0 <= cx <= tr.x1 and tr.y0 <= cy <= tr.y1:
                        return True
                return False

            def _flush_run(buf: list[pymupdf.Rect], out: list[pymupdf.Rect]) -> None:
                if not buf:
                    return
                u = buf[0]
                for r2 in buf[1:]:
                    u = u | r2
                out.append(u)
                buf.clear()

            run_boxes: list[pymupdf.Rect] = []
            for b in page.get_text("rawdict")["blocks"]:
                for l in b.get("lines", []):
                    for s in l.get("spans", []):
                        cur_run: list[pymupdf.Rect] = []
                        prev_end_x: float | None = None
                        for ch in s.get("chars", []):
                            cb = pymupdf.Rect(ch["bbox"])
                            if cb.width <= 0 or cb.height <= 0:
                                continue
                            if _in_target(cb):
                                if prev_end_x is not None and cb.x0 - prev_end_x > 3.0:
                                    _flush_run(cur_run, run_boxes)
                                cur_run.append(cb)
                                prev_end_x = cb.x1
                            else:
                                _flush_run(cur_run, run_boxes)
                                prev_end_x = None
                        _flush_run(cur_run, run_boxes)

            padded_boxes = [pymupdf.Rect(rb.x0 - 0.9, rb.y0 - 0.7, rb.x1 + 0.9, rb.y1 + 0.7) for rb in run_boxes]
            merged_boxes = _merge_rect_boxes_fast(padded_boxes)

            if merged_boxes:
                for rb in merged_boxes:
                    page.add_redact_annot(rb, fill=False, cross_out=False)
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE, text=pymupdf.PDF_REDACT_TEXT_REMOVE)

        # 2. Decide which labels to draw with non-overlap priority (vector labels first, then OCR labels).
        label_rows_by_id = {l["label_id"]: l for l in db_labels}
        label_draw_list: list[tuple[str, pymupdf.Rect, str, dict, float | None]] = []
        occupied: list[pymupdf.Rect] = []

        def overlaps_occupied(r: pymupdf.Rect) -> bool:
            area = max(1.0, r.width * r.height)
            for o in occupied:
                inter = o & r
                if not inter.is_empty and (inter.width * inter.height) / area > 0.06:
                    return True
            return False

        for lid, vg in geom_vlabels.items():
            rect = _to_rect(vg["bbox"])
            if rect is None:
                continue
            lr = label_rows_by_id.get(lid)
            zh = (lr["translation"] if lr and lr["translation"] else None) or vg.get("zh_from_db") or ""
            # If translation not ready yet or equals English source on real English word, leave original clean? It was redacted,
            # so draw source only if still untranslated; once translated it will swap via SSE.
            if not zh:
                zh = vg["source_text"]
            zh = _clean_zh_text(zh).strip()
            inner = pymupdf.Rect(rect.x0 - 3.0, rect.y0 - 0.5, rect.x1 + 3.0, rect.y1 + 0.5)
            if not overlaps_occupied(inner):
                occupied.append(inner)
                label_draw_list.append(("baseline", inner, zh, vg, None))

        ocr_rows = [l for l in db_labels if l["origin"] == "ocr"]
        for l in ocr_rows:
            r = _to_rect(json_loads(l["bbox_json"], None))
            if r is None:
                continue
            bg = json_loads(l.get("bg_color_json"), None) or [1.0, 1.0, 1.0]
            zh = _clean_zh_text((l["translation"] or l["source_text"] or "").strip())
            if r.width < 14 or (r.height / max(1.0, r.width)) > 4.5:
                continue
            inner = pymupdf.Rect(r.x0 - 1.0, r.y0 - 0.5, r.x1 + 1.0, r.y1 + 0.5)
            if overlaps_occupied(inner):
                continue
            occupied.append(inner)
            # Cover baked English pixels only for non-overlapping OCR labels.
            page.draw_rect(pymupdf.Rect(r.x0 - 1.2, r.y0 - 0.9, r.x1 + 1.2, r.y1 + 0.9), color=None, fill=tuple(bg), overlay=True)
            label_draw_list.append(("patch", inner, zh, l, tuple(bg)))

        # 3. Draw body Chinese text at original block baselines (exact same text builder as hit-box computation).
        for u in geom["units"]:
            text, _spans, style_override = self._unit_text_and_spans(u, items_by_id, geom.get("preserved_emails") or [])
            if text:
                self._draw_fitted(page, u, text, font_style_override=style_override)

        # 4. Draw figure labels at their chosen positions.
        for kind_d, inner, zh, meta, _bg in label_draw_list:
            if not zh:
                continue
            if kind_d == "baseline":
                pseudo = {
                    "prefer_two": False,
                    "use_baseline": True,
                    "rect": _rect_list(inner),
                    "orig_first_baseline": meta.get("origin_y") or (inner.y0 + inner.height * 0.8),
                    "orig_fs": float(meta.get("orig_fs") or 7.5),
                    "orig_color": (0.06, 0.06, 0.06),
                    "style": "label",
                    "align": "center",
                    "kind": "label",
                }
            else:
                r0 = _to_rect(json_loads(meta["bbox_json"], None)) or inner
                pseudo = {
                    "prefer_two": False,
                    "rect": _rect_list(inner),
                    "orig_first_baseline": None,
                    "orig_fs": max(4.5, min(10.5, r0.height * 0.80)),
                    "orig_color": (0.06, 0.06, 0.06),
                    "style": "label",
                    "align": "center",
                    "kind": "label",
                }
            self._draw_fitted(page, pseudo, zh, is_label=True)

    @staticmethod
    def _join_zh(parts: list[str]) -> str:
        return LayoutService._join_zh_units(parts)

    @staticmethod
    def _join_zh_units(parts: list[str]) -> str:
        out = ""
        for p in parts:
            p = p.strip()
            if not p:
                continue
            if not out:
                out = p
            elif (out[-1].isascii() and out[-1].isalnum() and p[0].isascii() and p[0].isalnum()) or out[-1] in "])":
                out += " " + p
            else:
                out += p
        return out

    def _compute_unit_layout(
        self,
        u: dict[str, Any],
        text: str,
        font_style_override: str | None = None,
        is_label: bool = False,
        page_w: float = 612.0,
    ) -> dict[str, Any]:
        """Single source of truth for fitted font size, baselines and per-line x positions.

        Used by both actual PDF drawing (`_draw_fitted`) and per-group hit-box computation so
        hover/click rectangles always match the rendered pixels on the translated page image.
        """
        style = font_style_override or u.get("style") or "body"
        measure_style = "body" if style == "source" else style
        font = pymupdf.Font("Times-Roman") if style == "source" else _measure_font(measure_style)
        font_key_tl = "source" if style == "source" else measure_style
        fname, ffile = ("tiro", None) if style == "source" else _font_spec(measure_style)

        r = pymupdf.Rect(u["rect"])
        base_fs = float(u.get("orig_fs") or 10.0)
        kind = u.get("kind") or "paragraph"
        if style == "source":
            max_fs = base_fs * 0.92
            lh_ratio = 1.22
        elif kind == "title":
            max_fs = min(base_fs * 1.02, 18.0)
            lh_ratio = 1.24
        elif kind == "heading":
            max_fs = base_fs * 0.98
            lh_ratio = 1.28
        elif is_label or style == "label":
            max_fs = base_fs * (1.0 if u.get("use_baseline") else 0.96)
            if not u.get("use_baseline"):
                max_fs = min(max_fs, r.height * 0.62)
            lh_ratio = 1.16
        else:
            max_fs = base_fs * 0.95
            lh_ratio = 1.32

        # Slot-based layout for body units: map wrapped Chinese lines onto this unit's own redacted
        # original line baselines. Every drawn line sits on a distinct original slot, never truncates,
        # and consecutive slot baselines constrain font size so glyph boxes never overlap.
        if not is_label and style != "label" and not u.get("use_baseline") and u.get("slot_info"):
            slot_info = u["slot_info"]
            m = len(slot_info)
            w_wrap = max(12.0, float(u.get("slot_wrap_w") or slot_info[0][2]))
            fs_min_try = max(3.0, max_fs * 0.30)

            font_key_tl = "source" if style == "source" else measure_style

            def _wrap_fs(fv: float) -> list[str]:
                c = [ln.strip() for ln in _wrap_lines_fast(text, font, font_key_tl, round(fv, 2), w_wrap) if ln.strip()]
                return c or [re.sub(r"\s+", " ", text).strip()]

            # Binary search largest fs whose wrapped line count fits slot count m (monotonic in fs).
            lo_f, hi_f = fs_min_try, max_fs
            best_f = fs_min_try
            while lo_f <= hi_f + 1e-6:
                mid_f = (lo_f + hi_f) / 2.0
                if len(_wrap_fs(mid_f)) <= m:
                    best_f = mid_f
                    lo_f = mid_f + 0.15
                else:
                    hi_f = mid_f - 0.15
            chosen_fs = round(best_f, 2)
            lines = _wrap_fs(chosen_fs)

            def _assign_k(fs_val: float, k: int) -> tuple[list[int], float]:
                if k <= m:
                    # Place wrapped Chinese lines on a TIGHT, contiguous window of original slots so
                    # lines of one unit keep natural paragraph spacing instead of being stretched apart
                    # (e.g. 2 lines spread across slots 0 and m-1 leaving double/triple line gaps).
                    pitches = [
                        slot_info[t + 1][1] - slot_info[t][1]
                        for t in range(m - 1)
                        if slot_info[t + 1][1] - slot_info[t][1] > 0.5
                    ]
                    pitch_ref = float(statistics.median(pitches)) if pitches else max(6.0, base_fs * 1.2)
                    best_w = 0
                    best_cost: float | None = None
                    for s0 in range(0, m - k + 1):
                        w_b = [slot_info[s0 + j][1] for j in range(k)]
                        d_sp = [w_b[j + 1] - w_b[j] for j in range(k - 1)]
                        cost = sum(abs(dv - pitch_ref) for dv in d_sp) + 0.02 * s0
                        if best_cost is None or cost < best_cost:
                            best_cost = cost
                            best_w = s0
                    idxs = [best_w + j for j in range(k)]
                    bas = [slot_info[idx][1] for idx in idxs]
                    min_dy = min((bas[j + 1] - bas[j]) for j in range(k - 1)) if k > 1 else 999.0
                    return idxs, min_dy
                # More wrapped lines than slots (rare narrow fragment): spread evenly across slot baselines.
                bas_all = [s[1] for s in slot_info]
                span = max(4.0, bas_all[-1] - bas_all[0])
                fs_fit = min(fs_val, span / max(1.0, (k - 1) * 1.08))
                return [-1 - j for j in range(k)], fs_fit

            idxs, dy_info = _assign_k(chosen_fs, len(lines))
            for _ in range(3):
                if idxs and idxs[0] < 0:
                    chosen_fs = round(max(2.4, min(chosen_fs, dy_info)), 2)
                    break
                if len(lines) <= 1:
                    break
                dy = dy_info
                fs_capped = min(chosen_fs, max(2.8, (dy - 0.25) / 1.08))
                if fs_capped >= chosen_fs - 0.01:
                    break
                chosen_fs = round(fs_capped, 2)
                lines = [ln.strip() for ln in _wrap_lines_fast(text, font, font_key_tl, chosen_fs, w_wrap) if ln.strip()] or [text.strip()]
                idxs, dy_info = _assign_k(chosen_fs, len(lines))

            lh = chosen_fs * lh_ratio
            align = u.get("align") or "left"
            color = tuple(u.get("orig_color") or (0.0, 0.0, 0.0))
            bas_all = [s[1] for s in slot_info]
            pitch_fb = ((bas_all[-1] - bas_all[0]) / max(1, m - 1)) if m > 1 and bas_all[-1] > bas_all[0] else max(2.8, chosen_fs * 1.1)
            bas_sel = (
                [slot_info[idx][1] for idx in idxs]
                if idxs and idxs[0] >= 0
                else [bas_all[0] + j * pitch_fb for j in range(len(lines))]
            )
            left_x = float(u.get("slot_left", r.x0))
            drawn: list[dict[str, Any]] = []
            for j, ln_raw in enumerate(lines):
                ln = ln_raw.strip()
                if not ln:
                    continue
                w = font.text_length(ln, fontsize=chosen_fs)
                if align == "center":
                    x = left_x + max(0.0, (w_wrap - w) / 2.0)
                else:
                    x = left_x
                x = max(2.0, min(x, float(page_w) - w - 2.0))
                drawn.append({"text": ln, "x": x, "y": float(bas_sel[j]), "w": w})
            return {
                "font": font, "fs": chosen_fs, "lh": lh, "color": color,
                "fname": fname, "ffile": ffile, "lines": drawn, "rect": r,
            }

        min_fs = max(3.8 if (is_label or style == 'label') else 4.5, max_fs * (0.52 if (is_label or style == 'label') else 0.60))
        if is_label or style == "label":
            avail_h = r.height * 1.3 if u.get("use_baseline") else r.height
        else:
            avail_h = max(8.0, (u.get("avail_bottom") or r.y1) - float(u.get("orig_first_baseline") or r.y0))

        def _wrap_at(fs_val: float) -> list[str]:
            if u.get("use_baseline"):
                return [re.sub(r"\s+", " ", text).strip()]
            if is_label or style == "label":
                return _balanced_label_lines(text, font, fs_val, r.width, prefer_two=bool(u.get("prefer_two")))
            return _wrap_lines_fast(text, font, font_key_tl, fs_val, r.width)

        if u.get("exact_fs"):
            chosen_fs = float(u["exact_fs"])
            lines = _wrap_at(chosen_fs)
        else:
            chosen_fs = max_fs
            lines: list[str] = [text]
            while chosen_fs >= min_fs - 1e-6:
                lines = _wrap_at(chosen_fs)
                lh = chosen_fs * lh_ratio
                block_span = (len(lines) - 1) * lh
                width_ok = all(font.text_length(ln, fontsize=chosen_fs) <= r.width * 1.02 for ln in lines)
                fits = (block_span <= avail_h and width_ok) if (is_label or style == "label") else (block_span <= max(chosen_fs * 1.1, avail_h))
                if fits:
                    break
                chosen_fs = round(chosen_fs - 0.2, 2)

        if u.get("use_baseline") and lines:
            longest_w = max((font.text_length(ln.strip(), fontsize=chosen_fs) for ln in lines if ln.strip()), default=0.0)
            if longest_w > r.width * 0.98 and longest_w > 0:
                chosen_fs = max(3.4, round(chosen_fs * (r.width * 0.98 / longest_w), 2))

        lh = chosen_fs * lh_ratio
        align = u.get("align") or "left"
        color = tuple(u.get("orig_color") or (0.0, 0.0, 0.0))
        if is_label or style == "label":
            color = (0.06, 0.06, 0.06)

        if u.get("use_baseline") and u.get("orig_first_baseline") is not None:
            y = float(u["orig_first_baseline"])
        elif is_label or style == "label" or u.get("orig_first_baseline") is None:
            total_span = (len(lines) - 1) * lh
            y = r.y0 + (r.height - total_span) / 2.0 + chosen_fs * 0.84
        else:
            y = float(u["orig_first_baseline"])

        hard_max_baseline = None
        if not u.get("exact_fs") and not (is_label or style == "label" or u.get("use_baseline")) and u.get("orig_first_baseline") is not None:
            hard_max_baseline = float(u.get("avail_bottom") or r.y1) - 1.5

        drawn: list[dict[str, Any]] = []
        y_cur = y
        for ln_raw in lines:
            ln = ln_raw.strip()
            if not ln:
                continue
            if hard_max_baseline is not None and y_cur > hard_max_baseline:
                break
            w = font.text_length(ln, fontsize=chosen_fs)
            x = r.x0 + max(0.0, (r.width - w) / 2.0) if align == "center" else r.x0
            x = max(2.0, min(x, float(page_w) - w - 2.0))
            drawn.append({"text": ln, "x": x, "y": y_cur, "w": w})
            y_cur += lh

        return {
            "font": font, "fs": chosen_fs, "lh": lh, "color": color,
            "fname": fname, "ffile": ffile, "lines": drawn, "rect": r,
        }

    @staticmethod
    def _usable_units(geom: dict[str, Any]) -> list[dict[str, Any]]:
        pw_page = float(geom.get("width") or 612.0)
        out = []
        for u in geom["units"]:
            if u.get("slot_info"):
                out.append(u)
                continue
            ur_chk = pymupdf.Rect(u["rect"])
            is_body_para = u.get("kind") in ("paragraph", "list_item", "reference")
            if (is_body_para and (ur_chk.width < 52 or (ur_chk.height / max(1.0, ur_chk.width)) > 3.5)) or ur_chk.x0 > pw_page - 62 or ur_chk.x1 > pw_page - 10:
                continue
            # Skip units with no safe vertical space so original text is left untouched rather than erased without replacement.
            if float(u.get("avail_bottom") or 0.0) < float(u.get("orig_first_baseline") or 0.0) + 1.5:
                continue
            out.append(u)
        return out

    @staticmethod
    def _unit_text_and_spans(u: dict[str, Any], items_by_id: dict[str, dict], preserved_emails: list[str]) -> tuple[str, list[tuple[str, int, int]], str | None]:
        """Return (final drawn text, [(gid, start_char, end_char)], font_style_override) for a unit."""
        pairs: list[tuple[str, str]] = []
        for gid in u["group_ids"]:
            it = items_by_id.get(gid)
            t = (it.get("translation") or "").strip() if it else ""
            if t:
                pairs.append((gid, t))
        if preserved_emails and pairs:
            cleaned_pairs: list[tuple[str, str]] = []
            for gid, zp in pairs:
                for em in preserved_emails:
                    zp = zp.replace(em, "")
                zp = re.sub(r"[{}]", "", zp)
                zp = re.sub(r"\s*,\s*,", "，", zp).strip(" ，、,；;")
                if zp:
                    cleaned_pairs.append((gid, zp))
            pairs = cleaned_pairs or pairs

        if pairs:
            parts = [_clean_zh_text(p) for _, p in pairs]
            out = ""
            spans: list[tuple[str, int, int]] = []
            for (gid, _), p in zip(pairs, parts):
                if not p:
                    continue
                if not out:
                    out = p
                    spans.append((gid, 0, len(p)))
                else:
                    sep = " " if ((out[-1].isascii() and out[-1].isalnum() and p[0].isascii() and p[0].isalnum()) or out[-1] in "])") else ""
                    start = len(out) + len(sep)
                    out += sep + p
                    spans.append((gid, start, start + len(p)))
            return out, spans, None

        src_pairs = [(gid, _clean_zh_text(items_by_id[gid]["source_text"].strip())) for gid in u["group_ids"] if gid in items_by_id and items_by_id[gid].get("source_text", "").strip()]
        text = " ".join(p for _, p in src_pairs)
        spans: list[tuple[str, int, int]] = []
        cur = 0
        for gid, p in src_pairs:
            spans.append((gid, cur, cur + len(p)))
            cur += len(p) + 1
        return text, spans, "source"

    def _compute_group_boxes(self, geom: dict[str, Any], items_by_id: dict[str, dict]) -> dict[str, list[list[float]]]:
        """Exact per-group drawn sub-line rectangles on the translated page (never whole-block rects)."""
        boxes: dict[str, list[list[float]]] = {}
        preserved = geom.get("preserved_emails") or []
        pw = float(geom.get("width") or 612.0)
        eff_items = dict(items_by_id)
        if geom.get("items_by_id"):
            eff_items.update(geom["items_by_id"])
        for u in self._usable_units(geom):
            text, spans, style_override = self._unit_text_and_spans(u, eff_items, preserved)
            if not text.strip() or not spans:
                continue
            lay = self._compute_unit_layout(u, text, font_style_override=style_override, page_w=pw)
            font = lay["font"]
            fs = lay["fs"]
            r = lay["rect"]

            # Non-whitespace character stream mapping (wrap_lines never reorders/drops non-space chars).
            ns_text_indices: list[int] = [i for i, ch in enumerate(text) if not ch.isspace()]
            ns_total = len(ns_text_indices)
            # Map each group's character span [c0, c1) to non-space index range [ns0, ns1).
            ns_bounds: list[tuple[str, int, int]] = []
            for gid, c0, c1 in spans:
                ns0 = sum(1 for ti in ns_text_indices if ti < c0)
                ns1 = sum(1 for ti in ns_text_indices if ti < c1)
                ns_bounds.append((gid, ns0, ns1))

            ns_pos = 0
            for ln_item in lay["lines"]:
                ln = ln_item["text"]
                ln_ns = "".join(ch for ch in ln if not ch.isspace())
                ln_ns_len = len(ln_ns)
                ln_ns0, ln_ns1 = ns_pos, ns_pos + ln_ns_len
                ns_pos = ln_ns1
                if ln_ns_len == 0:
                    continue
                x_base = ln_item["x"]
                y_base = ln_item["y"]
                y_top = max(0.0, y_base - fs * 0.86)
                y_bot = min(float(geom.get("height") or 792.0), y_base + fs * 0.22)
                for gid, g_ns0, g_ns1 in ns_bounds:
                    lo = max(ln_ns0, g_ns0)
                    hi = min(ln_ns1, g_ns1)
                    if hi <= lo:
                        continue
                    local_a = lo - ln_ns0
                    local_b = hi - ln_ns0
                    sx0 = x_base + font.text_length(ln_ns[:local_a], fontsize=fs)
                    sx1 = x_base + font.text_length(ln_ns[:local_b], fontsize=fs)
                    rx0 = max(r.x0, min(sx0, sx1))
                    rx1 = min(r.x1 + 0.5, max(sx0, sx1))
                    if rx1 - rx0 < 1.5:
                        rx1 = rx0 + 1.5
                    canonical_gid = re.sub(r"__r\d+$", "", gid)
                    boxes.setdefault(canonical_gid, []).append([round(rx0, 2), round(y_top, 2), round(rx1, 2), round(y_bot, 2)])
            _ = ns_total
        return boxes

    def _draw_fitted(self, page: pymupdf.Page, u: dict[str, Any], text: str, font_style_override: str | None = None, is_label: bool = False) -> None:
        lay = self._compute_unit_layout(u, text, font_style_override=font_style_override, is_label=is_label, page_w=float(page.rect.width))
        fname, ffile = _draw_font_for_text(text, lay["fname"], lay["ffile"])
        _ensure_cjk_widths_cached(page, fname, ffile)
        for item in lay["lines"]:
            page.insert_text(
                (item["x"], item["y"]), item["text"],
                fontname=fname, fontfile=ffile, fontsize=lay["fs"], color=lay["color"], overlay=True,
            )

    # ---------- Export full layout-preserved dual PDF (图1原页+译文页并排) ----------

    def build_dual_layout_pdf(self, doc_id: str, start_page: int = 1, end_page: int | None = None) -> bytes:
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        pdf_path = self.doc_service.pdf_path_for(row)
        src = pymupdf.open(str(pdf_path))
        n = len(src)
        s = max(1, min(start_page, n))
        e = min(n, end_page or n)
        out = pymupdf.open()
        try:
            for pn in range(s, e + 1):
                tmp_doc = pymupdf.open()
                tmp_doc.insert_pdf(src, from_page=pn - 1, to_page=pn - 1)
                geom = self._raw_geometry(doc_id, pn)
                page_data = self.reader_service.get_page(doc_id, pn)
                items_by_id = {it["id"]: it for it in page_data["items"]}
                if geom.get("items_by_id"):
                    items_by_id.update(geom["items_by_id"])
                db_labels = self.db.query_all(
                    "SELECT label_id, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json FROM figure_labels WHERE document_id=? AND page_number=? AND origin != 'marker'",
                    (doc_id, pn),
                )
                geom_vlabels = {v["label_id"]: v for v in geom["figure_labels_geom"]}
                self._apply_translations_to_page(tmp_doc[0], geom, items_by_id, db_labels, geom_vlabels)

                r0 = src[pn - 1].rect
                sheet = out.new_page(width=r0.width * 2 + 28, height=r0.height)
                sheet.draw_rect(sheet.rect, color=None, fill=(0.95, 0.95, 0.96))
                sheet.show_pdf_page(pymupdf.Rect(8, 0, 8 + r0.width, r0.height), src, pn - 1)
                sheet.show_pdf_page(pymupdf.Rect(20 + r0.width, 0, 20 + 2 * r0.width, r0.height), tmp_doc, 0)
                tmp_doc.close()
            out.set_metadata({"title": (row.get("title") or "Bilingual") + "（原页+译文页版式对照）", "creator": "Academic Translator"})
            out.subset_fonts(verbose=False)
            return out.tobytes(garbage=3, deflate=True)
        finally:
            out.close()
            src.close()

    def _vector_pdf_sig(self, doc_id: str, row: dict[str, Any]) -> str:
        h = hashlib.sha1()
        h.update(f"vpdf3:{LAYOUT_ENGINE_REV}:{self._parse_sig(doc_id)}:{str(row.get('sha256') or '')[:16]}\n".encode("utf-8"))
        for s in self.db.query_all(
            "SELECT sentence_id, revision, final_translation, translation_status FROM sentences WHERE document_id=? ORDER BY sentence_id",
            (doc_id,),
        ):
            h.update(f"s:{s['sentence_id']}:{s['revision']}:{s['translation_status']}:{s['final_translation'] or ''}\n".encode("utf-8"))
        for g in self.db.query_all(
            "SELECT id, custom_translation FROM alignment_groups WHERE document_id=? ORDER BY id",
            (doc_id,),
        ):
            h.update(f"g:{g['id']}:{g['custom_translation'] or ''}\n".encode("utf-8"))
        for l in self.db.query_all(
            "SELECT label_id, translation, is_manually_edited FROM figure_labels WHERE document_id=? AND origin != 'marker' ORDER BY label_id",
            (doc_id,),
        ):
            h.update(f"l:{l['label_id']}:{l['translation'] or ''}:{l['is_manually_edited']}\n".encode("utf-8"))
        return h.hexdigest()[:20]

    def has_full_translated_vector_pdf(self, doc_id: str) -> dict[str, Any]:
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        sha8 = (row.get("sha256") or "nohash")[:12]
        sig = self._vector_pdf_sig(doc_id, row)
        target = self._cache_dir("translated_vector_pdf") / f"{doc_id}-{sha8}-{sig}.pdf"
        ready = target.is_file() and target.stat().st_size > 200
        return {"cached_full": ready, "page_count": int(row.get("page_count") or 0)}

    def build_translated_vector_pdf_preview(self, doc_id: str) -> tuple[Path, str, int, int, bool]:
        """Fast first-chunk vector PDF: full page count preserved, first 3 pages translated immediately.

        Returns (path, etag, page_count, preview_pages, is_full). If the full cached PDF already exists,
        returns the full PDF directly with is_full=True.
        """
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        pdf_path = self.doc_service.pdf_path_for(row)
        sha8 = (row.get("sha256") or "nohash")[:12]
        sig = self._vector_pdf_sig(doc_id, row)
        cache_dir = self._cache_dir("translated_vector_pdf")
        full_target = cache_dir / f"{doc_id}-{sha8}-{sig}.pdf"
        page_count = int(row.get("page_count") or 0) or 1
        if full_target.is_file() and full_target.stat().st_size > 200:
            return full_target, f'"{doc_id[:12]}-{sha8}-{sig}"', page_count, page_count, True

        preview_n = max(1, min(2, page_count))
        etag = f'"preview-{doc_id[:12]}-{sha8}-{sig}"'
        ptarget = cache_dir / f"{doc_id}-{sha8}-preview-{sig}.pdf"
        if ptarget.is_file() and ptarget.stat().st_size > 200:
            return ptarget, etag, page_count, preview_n, False

        work = pymupdf.open(str(pdf_path))
        tmp_p = ptarget.with_name(f".{ptarget.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            page_count = len(work)
            preview_n = max(1, min(2, page_count))
            for pn in range(1, preview_n + 1):
                geom = self._raw_geometry(doc_id, pn)
                page_data = self.reader_service.get_page(doc_id, pn)
                items_by_id = {it["id"]: it for it in page_data["items"]}
                if geom.get("items_by_id"):
                    items_by_id.update(geom["items_by_id"])
                db_labels = self.db.query_all(
                    "SELECT label_id, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json FROM figure_labels WHERE document_id=? AND page_number=? AND origin != 'marker'",
                    (doc_id, pn),
                )
                geom_vlabels = {v["label_id"]: v for v in geom["figure_labels_geom"]}
                self._apply_translations_to_page(work[pn - 1], geom, items_by_id, db_labels, geom_vlabels)
            work.set_metadata({"title": (row.get("title") or "Translex"), "creator": "Translex"})
            try:
                work.subset_fonts(verbose=False)
            except Exception:
                pass
            if tmp_p.exists():
                tmp_p.unlink()
            work.save(str(tmp_p), garbage=4, deflate=True)
        except Exception:
            try:
                if tmp_p.exists():
                    tmp_p.unlink()
            except OSError:
                pass
            raise
        finally:
            work.close()
        os.replace(tmp_p, ptarget)
        return ptarget, etag, page_count, preview_n, False

    async def ensure_full_vector_pdf_async(self, doc_id: str) -> None:
        """Schedule the full vector PDF build on the event loop (deduplicated) and emit SSE when done."""
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        sig = self._vector_pdf_sig(doc_id, row)
        key = f"{doc_id}:{sig}"
        existing = self._vpdf_bg_tasks.get(key)
        if existing is not None and not existing.done():
            return

        async def runner():
            try:
                await asyncio.to_thread(self.build_translated_vector_pdf, doc_id)
                if not self._shutting_down:
                    self._emit("vector_pdf.ready", {"document_id": doc_id})
            except Exception:
                logger.exception("Background full vector PDF build failed for %s", doc_id)
            finally:
                self._vpdf_bg_tasks.pop(key, None)

        self._vpdf_bg_tasks[key] = asyncio.create_task(runner())

    def build_translated_vector_pdf(self, doc_id: str) -> tuple[Path, str, int, bool]:
        """Build and cache an on-disk single-page-per-original-page vector translated PDF.

        Modifies one working copy of the source PDF in place so page mediaboxes stay exact,
        fonts are shared once (no per-page duplication) and no Form XObject wrapper is introduced.
        Output PDFs are content-addressed and atomically written to disk.
        """
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        pdf_path = self.doc_service.pdf_path_for(row)
        sha8 = (row.get("sha256") or "nohash")[:12]
        sig = self._vector_pdf_sig(doc_id, row)
        etag = f'"{doc_id[:12]}-{sha8}-{sig}"'
        cache_dir = self._cache_dir("translated_vector_pdf")
        target = cache_dir / f"{doc_id}-{sha8}-{sig}.pdf"
        if target.is_file() and target.stat().st_size > 200:
            return target, etag, int(row.get("page_count") or 0), True

        key = f"{doc_id}:{sha8}:{sig}"
        with self._vpdf_locks_guard:
            if len(self._vpdf_locks) > 64:
                self._vpdf_locks.clear()
            lock = self._vpdf_locks.setdefault(key, threading.Lock())

        with lock:
            if target.is_file() and target.stat().st_size > 200:
                return target, etag, int(row.get("page_count") or 0), True

            work = pymupdf.open(str(pdf_path))
            tmp_target = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            page_count = 0
            try:
                page_count = len(work)
                for pn in range(1, page_count + 1):
                    geom = self._raw_geometry(doc_id, pn)
                    page_data = self.reader_service.get_page(doc_id, pn)
                    items_by_id = {it["id"]: it for it in page_data["items"]}
                    if geom.get("items_by_id"):
                        items_by_id.update(geom["items_by_id"])
                    db_labels = self.db.query_all(
                        "SELECT label_id, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json FROM figure_labels WHERE document_id=? AND page_number=? AND origin != 'marker'",
                        (doc_id, pn),
                    )
                    geom_vlabels = {v["label_id"]: v for v in geom["figure_labels_geom"]}
                    self._apply_translations_to_page(work[pn - 1], geom, items_by_id, db_labels, geom_vlabels)
                work.set_metadata({
                    "title": (row.get("title") or "Translex") + "（译文矢量页）",
                    "creator": "Translex",
                })
                try:
                    work.subset_fonts(verbose=False)
                except Exception:
                    pass
                if tmp_target.exists():
                    tmp_target.unlink()
                work.save(str(tmp_target), garbage=4, deflate=True, clean=True)
            except Exception:
                try:
                    if tmp_target.exists():
                        tmp_target.unlink()
                except OSError:
                    pass
                raise
            finally:
                work.close()

            os.replace(tmp_target, target)

        # Keep only the newest 3 cached versions per document to bound disk usage.
        try:
            peers = sorted(
                (p for p in cache_dir.glob(f"{doc_id}-*.pdf") if not p.name.startswith(".")),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for stale in peers[3:]:
                try:
                    stale.unlink()
                except OSError:
                    pass
        except Exception:
            pass

        return target, etag, page_count, False

    def build_translated_vector_page(self, doc_id: str, page_number: int) -> tuple[bytes, str]:
        """Render one translated vector PDF page in memory for instant per-page updates.

        Uses the exact same geometry and drawing pipeline as build_translated_vector_pdf, but only
        processes the requested page and never writes to disk, avoiding full-document rebuild latency.
        """
        row = self.doc_service.get_row(doc_id, include_deleted=False)
        page_count = int(row.get("page_count") or 0)
        pn = int(page_number)
        if pn < 1 or (page_count > 0 and pn > page_count):
            raise AppError(404, "页码超出范围。", "PAGE_OUT_OF_RANGE")

        pdf_path = self.doc_service.pdf_path_for(row)
        sha8 = (row.get("sha256") or "nohash")[:12]
        geom = self._raw_geometry(doc_id, pn)
        psig = self._page_text_sig(doc_id, pn)
        etag = f'"vp1-{doc_id[:10]}-{sha8}-{pn}-{psig}"'

        page_data = self.reader_service.get_page(doc_id, pn)
        items_by_id = {it["id"]: it for it in page_data["items"]}
        if geom.get("items_by_id"):
            items_by_id.update(geom["items_by_id"])
        db_labels = self.db.query_all(
            "SELECT label_id, bbox_json, origin, source_text, translation, is_manually_edited, bg_color_json FROM figure_labels WHERE document_id=? AND page_number=? AND origin != 'marker'",
            (doc_id, pn),
        )
        geom_vlabels = {v["label_id"]: v for v in geom["figure_labels_geom"]}

        work = pymupdf.open(str(pdf_path))
        try:
            page_count = len(work)
            if pn > page_count:
                raise AppError(404, "页码超出范围。", "PAGE_OUT_OF_RANGE")
            work.select([pn - 1])
            self._apply_translations_to_page(work[0], geom, items_by_id, db_labels, geom_vlabels)
            work.set_metadata({"title": (row.get("title") or "Translex"), "creator": "Translex"})
            try:
                work.subset_fonts(verbose=False)
            except Exception:
                pass
            data = work.tobytes(garbage=3, deflate=True)
        finally:
            work.close()
        return data, etag

    async def _label_translate_then_emit(self, doc_id: str, page_number: int) -> None:
        try:
            await self._translate_pending_figure_labels(doc_id, page_number)
        except Exception:
            pass
        finally:
            self._emit("page.layout_updated", {"document_id": doc_id, "page_number": page_number, "reason": "labels_translated"})

    async def shutdown(self) -> None:
        self._shutting_down = True
        try:
            await self.ocr_runtime.shutdown()
        except Exception:
            pass
        for t in list(self._vpdf_bg_tasks.values()):
            t.cancel()
        self._vpdf_bg_tasks.clear()
        for t in list(self._prep_tasks.values()):
            if not t.done():
                t.cancel()
        self._prep_tasks.clear()
