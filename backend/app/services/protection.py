from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class ProtectedText:
    text: str
    tokens: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)


# Priority order: earlier patterns claim their spans first; overlapping lower-priority
# patterns are skipped so nested matches (e.g. numbers inside citations) stay intact.
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("code", re.compile(r"`[^`\n]+`")),
    ("url", re.compile(r"(?:https?://|www\.)[^\s<>\"'\]]+", re.IGNORECASE)),
    ("doi", re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+", re.IGNORECASE)),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("latex_display", re.compile(r"\$\$.*?\$\$|\\\[[\s\S]*?\\\]", re.DOTALL)),
    ("latex_inline", re.compile(r"\$[^$\n]+\$|\\\(.+?\\\)", re.DOTALL)),
    ("cite_numeric", re.compile(r"\[(?:\s*\d+\s*(?:[-–—,;]\s*\d+\s*)*)\]")),
    (
        "cite_author_year_paren",
        re.compile(
            r"\((?:[^()\n]{0,140}?,\s*(?:18|19|20)\d{2}[a-z]?"
            r"(?:\s*;\s*[^()\n]{1,90}?,\s*(?:18|19|20)\d{2}[a-z]?)*)\)"
        ),
    ),
    (
        "cite_narrative",
        re.compile(
            r"\b[A-Z][A-Za-z'’\-]+(?:\s+(?:et\s+al\.|and\s+[A-Z][A-Za-z'’\-]+))?"
            r"\s*\((?:18|19|20)\d{2}[a-z]?\)"
        ),
    ),
    (
        "path",
        re.compile(
            r'(?<![A-Za-z0-9])(?:[A-Za-z]:\\(?:[^\s\\/:*?"<>|]+\\?)+|(?:~|\.\.?)?/(?:[A-Za-z0-9_.+-]+/)+[A-Za-z0-9_.+-]+|/[A-Za-z0-9_.-]{2,}/[A-Za-z0-9_.-]+)'
        ),
    ),
    # Only multi-letter acronyms/product codes with digits/hyphens; single numbers stay in natural context.
    ("abbr", re.compile(r"\b[A-Z]{2,}[A-Z0-9]*(?:-[A-Z0-9]{1,10})*\b")),
]

PLACEHOLDER_TEMPLATE = "__AC{index}__"


def select_protected_spans(text: str, allowed_labels: set[str] | None = None) -> list[tuple[int, int, str, str]]:
    """Return sorted non-overlapping (start, end, raw, label) protected spans.

    Priority order follows PATTERNS. `allowed_labels` optionally restricts to a subset of labels
    (used by traditional NMT segmentation where splitting on tiny acronyms would hurt fluency).
    """
    chosen: list[tuple[int, int, str, str]] = []
    for label, pattern in PATTERNS:
        if allowed_labels is not None and label not in allowed_labels:
            continue
        for m in pattern.finditer(text):
            s, e = m.span()
            raw = m.group(0)
            if label in ("url", "doi"):
                stripped = raw.rstrip(".,;:")
                e = s + len(stripped)
                raw = stripped
            if e <= s:
                continue
            if label == "cite_author_year_paren" and not re.search(r"[A-Za-z]{2,}", raw):
                continue
            if label == "path" and raw.startswith("/") and all(len(seg) < 2 for seg in raw.split("/") if seg):
                # Reject modality/shorthand slash chains like /D/T rather than filesystem paths.
                continue
            if any(not (e <= s0 or s >= e0) for s0, e0, _, _ in chosen):
                continue
            chosen.append((s, e, raw, label))

    chosen.sort(key=lambda item: item[0])
    return chosen


def protect_text(text: str) -> ProtectedText:
    chosen = select_protected_spans(text)
    out: list[str] = []
    tokens: list[str] = []
    labels: list[str] = []
    pos = 0
    for s, e, raw, label in chosen:
        out.append(text[pos:s])
        tokens.append(raw)
        labels.append(label)
        out.append(PLACEHOLDER_TEMPLATE.format(index=len(tokens) - 1))
        pos = e
    out.append(text[pos:])
    return ProtectedText(text="".join(out), tokens=tokens, labels=labels)


def find_placeholder_matches(text: str, token_count: int) -> dict[int, int]:
    counts = {i: 0 for i in range(token_count)}
    for m in re.finditer(r"_+\s*AC\s*(\d+)\s*_+", text, re.IGNORECASE):
        try:
            idx = int(m.group(1))
        except ValueError:
            continue
        if 0 <= idx < token_count:
            counts[idx] += 1
    return counts


def restore_text(text: str, protected: ProtectedText, strict: bool = True) -> tuple[str, list[int]]:
    counts = find_placeholder_matches(text, len(protected.tokens))
    missing = [idx for idx in range(len(protected.tokens)) if counts.get(idx, 0) != 1]
    if strict and missing:
        return text, missing

    def repl(match: re.Match) -> str:
        try:
            idx = int(match.group(1))
        except ValueError:
            return match.group(0)
        if 0 <= idx < len(protected.tokens):
            return protected.tokens[idx]
        return match.group(0)

    restored = re.sub(r"_+\s*AC\s*(\d+)\s*_+", repl, text, flags=re.IGNORECASE)
    if missing:
        absent = [
            protected.tokens[i]
            for i in missing
            if i < len(protected.tokens) and protected.tokens[i] not in restored
        ]
        if absent:
            restored = restored.rstrip() + " " + " ".join(absent)
    return restored, missing


import re as _re

_NUM_TOKEN_RE = _re.compile(r"\d+(?:\.\d+)?")
_LOWER_WORD_RE = _re.compile(r"(?<!\w)[a-z]{2,}(?!\w)")
_REF_AUTHOR_LABEL_RE = _re.compile(
    r"^\s*\[[^\]\n]{1,80}?(?:18|19|20)\d{2}[a-z]?\]\s+[A-Z][A-Za-z.\-]+(?:\s+[A-Z][A-Za-z.\-]+)*,"
)
_REF_NUM_LABEL_RE = _re.compile(r"^\s*\[\d{1,3}\]\s+.+", _re.DOTALL)


def is_dense_numeric_data(text: str) -> bool:
    """Pure numeric/experimental table rows (e.g. 'M F E ... MINet 2020 .055 .756 ...').

    Sending these to an LLM only produces 'untranslated' false failures and huge retry stalls.
    """
    t = (text or "").strip()
    if len(t) < 40:
        return False
    nums = _NUM_TOKEN_RE.findall(t)
    lower_words = _LOWER_WORD_RE.findall(t)
    return len(nums) >= 8 and len(lower_words) <= 4


def looks_like_reference_entry(text: str) -> bool:
    """Bibliographic entries such as '[Houlsby et al., 2019] Neil Houlsby, ...' or '[12] J. Smith...'."""
    t = (text or "").strip()
    if len(t) < 20:
        return False
    if _REF_AUTHOR_LABEL_RE.match(t):
        return True
    if _REF_NUM_LABEL_RE.match(t) and _re.search(r"\b(?:18|19|20)\d{2}\b", t):
        return True
    return False


_LABEL_STOPWORDS_RE = _re.compile(
    r"\b(?:the|a|an|of|and|or|to|in|on|for|with|by|from|at|is|are|was|were|be|as|that|this|these|those|via|between|under|over|into|through|without)\b",
    _re.IGNORECASE,
)


_LABEL_STOP_WORDS_SET = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "by", "from", "at",
    "is", "are", "was", "were", "be", "as", "that", "this", "these", "those", "via", "between",
    "under", "over", "into", "through", "without", "its", "their", "which", "where",
}


def _has_stop_word_token(tokens: list[str]) -> bool:
    for tk in tokens:
        clean = tk.strip(".,;:!?()[]{}'\"").lower()
        if clean in _LABEL_STOP_WORDS_SET:
            return True
    return False


_HEADING_SECTION_WORDS = {
    "abstract", "introduction", "background", "related", "work", "works", "method", "methods",
    "methodology", "materials", "result", "results", "discussion", "conclusion", "conclusions",
    "experiment", "experiments", "experimental", "evaluation", "analysis", "application", "applications",
    "limitation", "limitations", "reference", "references", "acknowledgement", "acknowledgements",
    "acknowledgment", "acknowledgments", "appendix", "dataset", "datasets", "implementation", "details",
    "setting", "settings", "training", "inference", "overview", "biography", "biographies",
}


def is_non_sentence_label(text: str) -> bool:
    """Short technical table column headers / module label sequences (e.g. 'GAP Sigmoid Conv Conv')."""
    t = (text or "").strip()
    tokens = [tk for tk in t.split() if tk]
    if not (3 <= len(t) <= 64) or len(tokens) < 2:
        return False
    if _re.search(r"[.!?。！？]$", t) or _has_stop_word_token(tokens):
        return False
    if any(tk.strip(".,;:!?()[]{}'\"").lower() in _HEADING_SECTION_WORDS for tk in tokens):
        return False
    alpha_lens = [len(_re.sub(r"[^A-Za-z]", "", tk)) for tk in tokens if _re.search(r"[A-Za-z]", tk)]
    if not alpha_lens or any(al >= 8 for al in alpha_lens):
        return False
    avg_alpha = sum(alpha_lens) / len(alpha_lens)
    has_acronym_or_digit = bool(_re.search(r"\b[A-Z]{2,}\b", t) or _re.search(r"\d", t))
    return has_acronym_or_digit and avg_alpha <= 6.8


def is_table_header_list_row(text: str) -> bool:
    """Short dataset/model/metric list header row (no verbs/prepositions), e.g. 'Methods TR DAVIS-S (92) ...'."""
    t = (text or "").strip()
    toks = [tk for tk in t.split() if tk]
    if not (6 <= len(t) <= 180) or len(toks) < 3:
        return False
    if _re.search(r"[.!?。！？]$", t) or _has_stop_word_token(toks):
        return False

    def _is_code_tok(tk: str) -> bool:
        if "-" in tk or "_" in tk:
            return True
        digits = _re.findall(r"\d+", tk)
        if digits and max(len(d) for d in digits) >= 2:
            return True
        return bool(_re.fullmatch(r"[A-Z]{2,}", tk))

    code_tokens = [tk for tk in toks if _is_code_tok(tk)]
    return len(code_tokens) >= 2 and len(code_tokens) / len(toks) >= 0.5


def _unstick_math_prose(text: str) -> str:
    """Insert spaces at glued boundaries for PROBE ONLY (never mutates stored/source text)."""
    s = text or ""
    s = _re.sub(r"([a-z])([A-Z])", r"\1 \2", s)       # whereCr -> where Cr
    s = _re.sub(r"(\d)([A-Za-z]{2,})", r"\1 \2", s)     # 96for -> 96 for
    s = _re.sub(r"([A-Za-z]{3,})(\d)", r"\1 \2", s)     # stages2 -> stages 2
    return s


_CLAUSE_CONNECTIVE_RE = _re.compile(
    r"\b(?:where|when|which|denotes?|represents?|such\s+that|in\s+which|for\s+all|with\s+the|in\s+the)\b",
    _re.I,
)


def has_prose_clause_markers(text: str) -> bool:
    """Detect English prose clauses (e.g. '... where Cr = 96 for all stages.') vs standalone equations.

    PDF atom concatenation often glues math symbols to nearby words ('whereCr', '96for'), defeating
    plain word-boundary regexes. Clause-marked fragments ending in a period (or with >=2 connectives)
    are sentence fragments that MUST be translated, never preserved as display formulas.
    """
    s = (text or "").strip()
    if not s or len(s) < 12:
        return False
    p = _unstick_math_prose(s)
    hits = _CLAUSE_CONNECTIVE_RE.findall(p)
    if not hits:
        return False
    return bool(_re.search(r"[.。]\s*$", p) or len(hits) >= 2)


_CODE_RUNTIME_WORDS = {
    "torch", "eager", "compile", "triton", "minitriton", "cuda", "cudagraph", "cudagraphs",
    "python", "jax", "jaxlib", "xla", "mlir", "llvm", "matmul", "flash_attn", "cudnn", "cutlass",
}
_CODE_STRONG_WORDS = {"torch", "triton", "cuda", "eager", "jax", "cutlass"}


def _is_code_label_token(tk: str) -> bool:
    raw = tk.strip("()[]{}:,;'\"")
    low = raw.lower()
    if not raw or _has_stop_word_token([raw]):
        return False
    # Dimension tokens like 1024×1024, 512x512, 128×128
    if _re.fullmatch(r"\d+(?:\.\d+)?[×x]\d+(?:\.\d+)?", low):
        return True
    # Numeric tokens or alphanumeric codes like gpt50m_step, 512, BT=32
    if _re.fullmatch(r"[A-Za-z0-9_.=+\-×]+", raw) and _re.search(r"\d", raw):
        return True
    # Code paths / identifiers with '.' or '_' such as torch.compile, flash_attn, solve_tril
    if _re.fullmatch(r"[A-Za-z_][A-Za-z0-9]*(?:[._][A-Za-z0-9_]+)+", raw):
        return True
    if low in _CODE_RUNTIME_WORDS:
        return True
    if _re.fullmatch(r"[A-Z]{2,}\d*", raw):
        return True
    return False


def is_code_config_label(text: str) -> bool:
    """Short code/runtime configuration or kernel-legend label (e.g. 'torch.compile flash_attn',
    '1024×1024 torch eager torch.compile', 'torch eager').

    These strings are API names / execution modes / dimensions whose faithful representation is
    verbatim (or equivalent code tokens), so sending them to a prose translator only triggers
    'untranslated English' retry storms. Strictly rejects sentences (stopwords, terminal '.', heading
    words) and requires EVERY token to be code/dimension/runtime-like plus at least one strong marker.
    """
    t = (text or "").strip()
    toks = [tk for tk in t.split() if tk]
    if not (3 <= len(t) <= 90) or not (1 <= len(toks) <= 8):
        return False
    if _re.search(r"[.!?。！？]$", t) or _has_stop_word_token(toks):
        return False
    if any(tk.strip(".,;:!?()[]{}'\"").lower() in _HEADING_SECTION_WORDS for tk in toks):
        return False
    if not all(_is_code_label_token(tk) for tk in toks):
        return False
    for tk in toks:
        raw = tk.strip("()[]{}:,;'\"")
        low = raw.lower()
        if "_" in raw or "." in raw or low in _CODE_STRONG_WORDS or _re.fullmatch(r"\d+(?:\.\d+)?[×x]\d+(?:\.\d+)?", low):
            return True
    return False


_NAME_TOKEN_RE = _re.compile(r"^(?:[A-Z][a-zA-Z'’\-]*|[A-Z]\.|[A-Z])$")
_NAME_PARTICLES = {"van", "der", "den", "de", "la", "del", "von", "di", "le", "du", "da", "bin", "al"}


def is_person_name_list(text: str) -> bool:
    """Line consisting solely of person names / initials (contributor or author name lists).

    Author and contributor names are proper nouns and stay in their original spelling rather than
    being phonetically transliterated or triggering 'untranslated' retries when returned verbatim.
    Requires >=4 name tokens (or >=3 with a middle initial) and NO lowercase ordinary words outside
    standard name particles, so real English prose sentences never match. Callers exclude headings.
    """
    t = (text or "").strip()
    if not (6 <= len(t) <= 320):
        return False
    if _re.search(r"[.!?。！？]$", t) and not _re.search(r"(?:\b[A-Z]\.)+$", t):
        return False
    raw_toks = [tk for tk in t.split() if tk]
    if not (3 <= len(raw_toks) <= 60):
        return False
    # Middle initials may end with '.', strip trailing '.' ONLY if token is like 'B.' or 'J.H.'
    cleaned_toks: list[str] = []
    initials = 0
    for tk in raw_toks:
        core = tk.rstrip(",")
        if _re.fullmatch(r"(?:[A-Z]\.){1,3}", core):
            initials += 1
            cleaned_toks.append(core)
            continue
        if tk.endswith("."):
            return False  # Sentence-ending period on a normal word -> prose
        if tk.lower() in _NAME_PARTICLES:
            cleaned_toks.append(tk)
            continue
        if not _NAME_TOKEN_RE.match(tk) or len(tk) < 1:
            return False
        cleaned_toks.append(tk)
    n_words = len(cleaned_toks)
    if n_words < 4 and not (n_words >= 3 and initials >= 1):
        return False
    # At least 3 actual name words (not just initials).
    alpha_words = sum(1 for c in cleaned_toks if _re.search(r"[A-Za-z]{2,}", c))
    return alpha_words >= 3


_PSEUDO_PROSE_WORDS_RE = _re.compile(
    r"\b(?:the|this|that|these|those|our|we|is|are|was|were|be|been|have|has|and|or|with|from|by|"
    r"which|where|there|denotes?|means?|given|suppose)\b",
    _re.IGNORECASE,
)


def is_pseudocode_statement(text: str) -> bool:
    """Pure algorithm pseudocode assignment lines (e.g. '3 α ← desc_sort(...) 5 end').

    Contain explicit assignment arrow '←' and indexing/call brackets and no English prose function words.
    Such lines are algorithm content kept verbatim like surrounding formula lines.
    """
    t = (text or "").strip()
    if not (8 <= len(t) <= 260):
        return False
    if "←" not in t:
        return False
    if not ("(" in t or "[" in t):
        return False
    if _PSEUDO_PROSE_WORDS_RE.search(t):
        return False
    # Must not be an ordinary natural-language sentence ending with '.' (equation punctuation allowed only if code-like)
    if _re.search(r"[a-z]{3,}\.$", t):
        return False
    return True
