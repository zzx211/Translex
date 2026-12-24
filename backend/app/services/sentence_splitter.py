from __future__ import annotations

import re

SENTINEL_DOT = "\ue000"

ABBREVIATIONS = {
    "et al", "e.g", "i.e", "cf", "vs", "fig", "figs", "eq", "eqs", "no", "nos",
    "vol", "vols", "pp", "p", "dr", "prof", "mr", "mrs", "ms", "st", "jr", "sr",
    "inc", "ltd", "corp", "approx", "ca", "dept", "univ", "ed", "eds", "trans",
    "tech", "rep", "ser", "ch", "sec", "pt",
}

URL_DOI_RE = re.compile(
    r"(?:https?://|www\.)[^\s<>\"']+|\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+",
    re.IGNORECASE,
)


def _build_masked(original: str) -> str:
    masked_chars = list(original)
    for m in URL_DOI_RE.finditer(original):
        e = m.end()
        while e > m.start() and original[e - 1] in ".,;":
            e -= 1
        for i in range(m.start(), e):
            masked_chars[i] = "x"

    for abbr in sorted(ABBREVIATIONS, key=len, reverse=True):
        pattern = re.compile(r"(?<![A-Za-z])" + re.escape(abbr) + r"\.(?![A-Za-z])", re.IGNORECASE)
        for m in pattern.finditer(original):
            dot = original.rfind(".", m.start(), m.end())
            if dot >= m.start():
                masked_chars[dot] = SENTINEL_DOT

    for m in re.finditer(r"\b[A-Z]\.(?=\s+(?:[A-Z]\.|[A-Z][a-z]))", original):
        masked_chars[m.end() - 1] = SENTINEL_DOT
    for m in re.finditer(r"\.\.\.", original):
        for i in range(m.start(), m.end()):
            masked_chars[i] = SENTINEL_DOT
    for m in re.finditer(r"(?<=\d)\.(?=\d)", original):
        masked_chars[m.start()] = SENTINEL_DOT
    return "".join(masked_chars)


def _split_clause_if_long(sentence: str, max_chars: int) -> list[tuple[int, int, str]]:
    if len(sentence) <= max_chars:
        return [(0, len(sentence), sentence)]
    pieces: list[str] = []
    rest = sentence
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = max(
            window.rfind("; "),
            window.rfind(" — "),
            window.rfind(", which "),
            window.rfind(" and "),
        )
        if cut < max_chars // 3:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = max_chars
        piece = rest[:cut].strip()
        pieces.append(piece)
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)

    result: list[tuple[int, int, str]] = []
    cursor = 0
    for piece in pieces:
        idx = sentence.find(piece, cursor)
        if idx < 0:
            idx = cursor
        result.append((idx, idx + len(piece), piece))
        cursor = idx + len(piece)
    return result


def _scan_spans(original: str, max_chars: int) -> list[tuple[int, int, str]]:
    masked = _build_masked(original)
    spans: list[tuple[int, int, str]] = []
    seg_start = 0
    i = 0
    n = len(masked)
    closers = "\"'”’)]}"

    def emit_range(s: int, e: int) -> None:
        while s < e and original[s].isspace():
            s += 1
        while e > s and original[e - 1].isspace():
            e -= 1
        if e <= s:
            return
        raw_sentence = original[s:e]
        for ls, le, piece in _split_clause_if_long(raw_sentence, max_chars):
            spans.append((s + ls, s + le, piece))

    while i < n:
        ch = masked[i]
        if ch in ".!?":
            j = i + 1
            while j < n and masked[j] in ".!?":
                j += 1
            while j < n and masked[j] in closers:
                j += 1
            if j >= n:
                raw_end = j
            elif masked[j].isspace():
                raw_end = j
            else:
                i = j
                continue

            k = j
            while k < n and masked[k].isspace():
                k += 1
            should_split = False
            if k >= n:
                should_split = True
            else:
                nc = masked[k]
                if ch != "." or any(c in ".?" for c in masked[i:j]):
                    should_split = True
                elif nc == "[" and re.match(r"\[\d[\d\s,;–—-]*\](?=\s|[.,;]|$)", original[k:]):
                    # Trailing numeric citation such as "... results. [2]." belongs to prior sentence.
                    should_split = False
                elif nc.isupper() or nc.isdigit() or nc in "([" or nc in "\"'“‘•-":
                    should_split = True

            if should_split:
                emit_range(seg_start, raw_end)
                seg_start = k
                i = k
                continue
            i = j
            continue
        i += 1

    emit_range(seg_start, n)
    return spans


def split_sentences_with_spans(
    text: str, kind: str = "paragraph", max_chars: int = 1600
) -> list[tuple[int, int, str]]:
    """Split text into sentences with offsets relative to the original `text` string."""
    stripped = text.strip()
    if not stripped:
        return []
    leading = len(text) - len(text.lstrip())
    if kind in ("reference", "formula", "title", "heading", "caption"):
        return [(leading, leading + len(stripped), stripped)]
    spans = _scan_spans(stripped, max_chars)
    if not spans:
        return [(leading, leading + len(stripped), stripped)]
    return [(s + leading, e + leading, p) for s, e, p in spans]


def split_sentences(text: str, kind: str = "paragraph", max_chars: int = 1600) -> list[str]:
    return [p[2] for p in split_sentences_with_spans(text, kind=kind, max_chars=max_chars)]
