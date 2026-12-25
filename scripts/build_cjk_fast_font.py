#!/usr/bin/env python3
"""Rebuild backend/app/assets/cjk_fast_base.ttf (dev-time asset generator).

Why this asset exists:
- macOS CJK system fonts (e.g. /System/Library/Fonts/STHeiti Medium.ttc, 55 MB, ~51,835 glyphs)
  cause MuPDF `pdf_add_cid_font` to spend ~500 ms scanning glyph widths on EVERY new PDF page.
- This script pre-subsets face 0 of STHeiti Medium to ALL of GB2312 (Level-1 + Level-2 hanzi and
  GB2312 symbol rows, ~7,445 characters) + ASCII + Latin/Greek + extra math & fullwidth symbols
  (~8,000 glyphs, ~6.4 MB). This covers academic Chinese characters like 渲/阈/熵/幂 without fallback.
  Glyph outlines and advance widths are IDENTICAL to the original font.
- At runtime `layout_service._draw_font_for_text` uses this compact font (resource name `FFast`)
  whenever a text unit only contains characters present in it, and falls back per-unit to the full
  system font (resource name `FHead`/`FBody`/`FSerif`) for rare characters outside the set.

Runtime never needs fontTools — the generated `.ttf` is shipped inside `backend/app/assets/`.

Usage (requires fontTools only for this offline generation step):
    uv run --with fonttools --with pymupdf python scripts/build_cjk_fast_font.py
"""
from __future__ import annotations

import os
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

SRC_FONT = os.environ.get("TRANSLEX_SANS_FONT", "/System/Library/Fonts/STHeiti Medium.ttc")
OUT_PATH = Path(__file__).resolve().parents[1] / "backend" / "app" / "assets" / "cjk_fast_base.ttf"


def build_charset() -> set[str]:
    chars: set[str] = set()
    for cp in range(0x20, 0x7F):  # printable ASCII
        chars.add(chr(cp))
    for cp in range(0xA0, 0x180):  # Latin-1 supplement & Latin Extended-A
        chars.add(chr(cp))
    for cp in range(0x370, 0x400):  # Greek & Coptic
        chars.add(chr(cp))
    for cp in range(0x2000, 0x2070):  # general punctuation
        chars.add(chr(cp))
    for cp in range(0x2190, 0x22C0):  # arrows & mathematical operators
        chars.add(chr(cp))
    for cp in range(0x25A0, 0x2600):  # geometric shapes
        chars.add(chr(cp))
    for cp in range(0x3000, 0x3100):  # CJK symbols and punctuation
        chars.add(chr(cp))
    for cp in range(0xFF00, 0xFF65):  # fullwidth ASCII variants & punctuation
        chars.add(chr(cp))
    # Full GB2312 (symbol rows 0xA1..0xAF + Level-1 & Level-2 hanzi rows 0xB0..0xF7), positions 1..94
    for b1 in range(0xA1, 0xF8):
        for b2 in range(0xA1, 0xFF):
            try:
                chars.add(bytes([b1, b2]).decode("gb2312"))
            except UnicodeDecodeError:
                pass
    return chars


def main() -> None:
    if not os.path.isfile(SRC_FONT):
        raise SystemExit(f"Source font not found: {SRC_FONT}")
    tt = TTFont(SRC_FONT, fontNumber=0)
    opts = subset.Options()
    opts.retain_gids = False  # compact GIDs so maxp.numGlyphs shrinks to real glyph count
    opts.notdef_outline = True
    opts.drop_tables += ["DSIG"]
    sub = subset.Subsetter(options=opts)
    sub.populate(text="".join(sorted(build_charset())))
    sub.subset(tt)
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tt.save(str(OUT_PATH))
    tt.close()
    size_mb = OUT_PATH.stat().st_size / 1e6
    print(f"Saved {OUT_PATH} ({size_mb:.2f} MB)")


if __name__ == "__main__":
    main()
