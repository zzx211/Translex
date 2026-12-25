"""Traditional local NMT engine: CTranslate2 (int8) + OPUS-MT (Helsinki-NLP).

Why a dedicated path instead of prompt-based LLM translation:
- OPUS-MT is a sequence-to-sequence model trained for direct source→target translation, not instruction chat.
- Placeholder strings (e.g. __AC0__) get mangled by SentencePiece/BPE tokenization, and raw NMT corrupts URLs,
  DOIs and LaTeX formulas. So we SEGMENT around protected literals, translate ONLY prose spans with
  CTranslate2 batches, and splice the original literals back verbatim — citations, URLs, DOIs and formulas
  never pass through the model and can never be dropped or altered.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
from pathlib import Path
from typing import Any

import sentencepiece as spm

import ctranslate2

from .protection import select_protected_spans
from .providers import BaseModelProvider, ModelError

logger = logging.getLogger(__name__)

NMT_PROVIDER = "ct2_nmt"
NMT_MODEL_ID = "opus-mt-en-zh-ct2-int8"
NMT_REPO = "Zoowr/opus-mt-en-zh-ct2-int8"
NMT_REVISION = "ab1bacf09e2b2666025328d0dbf109503df2cf95"
NMT_MIRROR = "https://hf-mirror.com"
NMT_TARGET_TOKEN = ">>cmn_Hans<<"
NMT_SUBDIR = Path("ct2") / NMT_MODEL_ID
NMT_MARKER_NAME = ".verified.json"

# Pinned immutable file hashes from the repo's manifest.json at NMT_REVISION.
NMT_FILES: list[dict[str, Any]] = [
    {"name": "config.json", "size": 233, "sha256": "72901fbd8abd89fb5cf4a388f26fc681f5c4c58a1e1a88b30b879f107270e7ee"},
    {"name": "model.bin", "size": 79567635, "sha256": "327584c20bb83c7e89d595bcfa30b6ef3771c10816f707e892c4bbb1f808a8fb"},
    {"name": "shared_vocabulary.json", "size": 1368888, "sha256": "4821251fdc0a6c9e889837b42427a90cb3240f71aef89681a5a6de525182a634"},
    {"name": "source.spm", "size": 806435, "sha256": "5775ddc9e3ff2fae91554da56468ad35ff56edaba870fea74447bc7234bfdaa8"},
    {"name": "target.spm", "size": 804600, "sha256": "81dc94efa84e4025ef38d25d5d07429fe41e3eb29d44003f1db6fe98487b0052"},
    {"name": "vocab.json", "size": 1617791, "sha256": "f1832ca38f7aa158b9a944ff583e4901e6b37d9d4ad9241f03838e636e9cfb03"},
]
NMT_TOTAL_BYTES = sum(int(f["size"]) for f in NMT_FILES)
NMT_REQUIRED_NAMES = {f["name"] for f in NMT_FILES if f["name"] != "vocab.json"} | {"vocab.json"}

# Hard-delimited literals kept verbatim via segmentation. Acronyms and author-year mentions stay inside
# prose so sentences are not chopped into ungrammatical tiny fragments.
NMT_PROTECTED_LABELS: set[str] = {
    "code",
    "url",
    "doi",
    "email",
    "latex_display",
    "latex_inline",
    "cite_numeric",
    "path",
}

_LATIN_LETTER_RE = re.compile(r"[A-Za-z]")
_CJK_RE = re.compile(r"[一-鿿]")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


def nmt_model_dir(models_dir: Path) -> Path:
    return Path(models_dir) / NMT_SUBDIR


def nmt_files_present(target_dir: Path) -> bool:
    for f in NMT_FILES:
        p = target_dir / f["name"]
        try:
            if not p.is_file() or p.stat().st_size != int(f["size"]):
                return False
        except OSError:
            return False
    return True


def nmt_model_installed(models_dir: Path) -> bool:
    target = nmt_model_dir(models_dir)
    if not nmt_files_present(target):
        return False
    marker = target / NMT_MARKER_NAME
    if not marker.is_file():
        # Files present with exact sizes (e.g. pre-seeded copy): accept as installed.
        return True
    try:
        import json

        meta = json.loads(marker.read_text(encoding="utf-8"))
        return meta.get("revision") == NMT_REVISION
    except Exception:
        return False


def nmt_download_urls(filename: str) -> tuple[str, list[str]]:
    mirror = f"{NMT_MIRROR}/{NMT_REPO}/resolve/{NMT_REVISION}/{filename}"
    primary = f"https://huggingface.co/{NMT_REPO}/resolve/{NMT_REVISION}/{filename}"
    return mirror, [primary]


def segment_text_for_nmt(text: str) -> list[tuple[bool, str]]:
    """Split source text into [(is_literal, content), ...] preserving order and exact literal substrings."""
    spans = select_protected_spans(text or "", NMT_PROTECTED_LABELS)
    pieces: list[tuple[bool, str]] = []
    pos = 0
    for s, e, raw, _label in spans:
        if s > pos:
            pieces.append((False, text[pos:s]))
        pieces.append((True, text[s:e]))
        pos = e
    if pos < len(text):
        pieces.append((False, text[pos:]))
    if not pieces:
        pieces.append((False, text or ""))
    return pieces


def _clean_nmt_text_segment(s: str) -> str:
    t = _MULTI_SPACE_RE.sub(" ", (s or "").strip())
    # Drop stray SentencePiece unknown glyph markers if a rare token survived.
    t = t.replace("⁇", "").strip()
    t = re.sub(r"\s+([，。！？；：、）】》」])", r"\1", t)
    t = re.sub(r"([（【《「])\s+", r"\1", t)
    t = re.sub(r"。\s*。", "。", t)
    # Chinese comma normalization ONLY on model-produced text (never on verbatim literals/URLs).
    t = re.sub(r"(?<=[一-鿿]),\s*", "，", t)
    if t.startswith(",") and _CJK_RE.search(t):
        t = "，" + t[1:].lstrip()
    return t


def join_nmt_pieces(pieces: list[tuple[bool, str]]) -> str:
    """Splice translated prose and verbatim literals into natural-looking Chinese with clean spacing."""
    cleaned: list[tuple[bool, str]] = []
    for is_lit, raw in pieces:
        if is_lit:
            # Preserve literal string verbatim except pure surrounding whitespace padding.
            v = raw.strip()
            if v:
                cleaned.append((True, v))
        else:
            c = _clean_nmt_text_segment(raw)
            if c:
                cleaned.append((False, c))
    if not cleaned:
        return ""

    # Strip fragment-final Chinese periods added by NMT to non-final prose segments (e.g. "……。[1]，……"
    # or "……。 $x$ ……"), because Chinese periods belong after trailing citations/formulas, not before them.
    normalized: list[tuple[bool, str]] = []
    for idx, (is_lit, val) in enumerate(cleaned):
        if not is_lit and idx < len(cleaned) - 1:
            val = re.sub(r"[。．]+$", "", val)
        if is_lit and val == "." and idx == len(cleaned) - 1 and any(_CJK_RE.search(v) for _l, v in cleaned):
            val = "。"
        normalized.append((is_lit, val))
    cleaned = normalized

    out = cleaned[0][1]
    for idx in range(1, len(cleaned)):
        _is_lit, b = cleaned[idx]
        a_last = out[-1]
        b_first = b[0]
        _prev_is_url = _is_lit and (out.rsplit(" ", 1)[-1].startswith(("http", "www.")) or "http" in out[max(0, len(out) - 60):])
        _b_is_url = _is_lit and b.startswith(("http", "www."))
        if a_last.isspace() or b_first.isspace():
            sep = ""
        elif b_first in "，。！？；：、,.!?;:%）】》」)]":
            sep = ""
        elif a_last in "（【《「([“\"":
            sep = ""
        elif _b_is_url or (_is_lit and _prev_is_url and _CJK_RE.match(b_first)):
            sep = " "
        elif _CJK_RE.match(a_last) or _CJK_RE.match(b_first):
            sep = ""
        elif (a_last.isascii() and a_last.isalnum()) or (b_first.isascii() and b_first.isalnum()):
            sep = " "
        else:
            sep = ""
        out = out + sep + b

    # Normalize final sentence punctuation cleanly (after all literals are placed).
    out = re.sub(r"。\s*\.", "。", out)
    out = re.sub(r"\.\s*。", "。", out)
    if _CJK_RE.search(out):
        out = re.sub(r"(?<!\.)\.\.(?!\.)", "。", out)
    if out.endswith(".") and _CJK_RE.search(out) and not out.lower().endswith(("al.", "etc.", "fig.", "eq.")):
        out = out[:-1] + "。"
    return out.strip()


def _split_long_prose_segment(text: str, max_chars: int = 850) -> list[str]:
    """Split very long prose segments (>~600 tokens) at clause punctuation so CT2 never truncates them."""
    s = text.strip()
    if len(s) <= max_chars:
        return [s] if s else []
    parts: list[str] = []
    cur = ""
    tokens = re.split(r"([,;:!?]\s+|\s+(?:and|which|whereas|while|because)\s+)", s, flags=re.IGNORECASE)
    for tok in tokens:
        if cur and len(cur) + len(tok) > max_chars:
            if cur.strip():
                parts.append(cur.strip())
            cur = tok.lstrip()
        else:
            cur += tok
    if cur.strip():
        parts.append(cur.strip())
    if not parts:
        return [s]
    return parts


class CTranslate2NMTProvider(BaseModelProvider):
    """In-process CTranslate2 CPU int8 provider for OPUS-MT Marian models (no server subprocess)."""

    kind = "ct2_nmt"

    def __init__(
        self,
        model_dir: Path,
        beam_size: int = 2,
        threads: int = 6,
        repetition_penalty: float = 1.05,
        batch_max_size: int = 32,
        target_token: str = NMT_TARGET_TOKEN,
    ):
        self.model_dir = Path(model_dir)
        self.beam_size = int(beam_size) if int(beam_size) in (1, 2, 4) else 2
        self.threads = max(1, min(16, int(threads)))
        self.repetition_penalty = float(repetition_penalty)
        self.batch_max_size = max(8, min(128, int(batch_max_size)))
        self.target_token = target_token
        self._tr: ctranslate2.Translator | None = None
        self._tr_lock = threading.Lock()
        self._infer_sem = threading.BoundedSemaphore(2)
        self._tls = threading.local()

    def _get_spm(self) -> tuple[spm.SentencePieceProcessor, spm.SentencePieceProcessor]:
        pair = getattr(self._tls, "spm", None)
        if pair is None:
            src = spm.SentencePieceProcessor()
            tgt = spm.SentencePieceProcessor()
            if not src.load(str(self.model_dir / "source.spm")):
                raise ModelError("offline", "本地机翻分词模型 source.spm 无法加载，请重新下载机翻模型。")
            if not tgt.load(str(self.model_dir / "target.spm")):
                raise ModelError("offline", "本地机翻分词模型 target.spm 无法加载，请重新下载机翻模型。")
            pair = (src, tgt)
            self._tls.spm = pair
        return pair

    def _ensure_translator(self) -> ctranslate2.Translator:
        if self._tr is not None:
            return self._tr
        with self._tr_lock:
            if self._tr is None:
                if not (self.model_dir / "model.bin").is_file():
                    raise ModelError("offline", "CTranslate2 + OPUS-MT 本地机翻模型尚未下载，请在设置 → 本地机翻中点击下载。")
                try:
                    intra = max(1, min(4, self.threads // 2))
                    self._tr = ctranslate2.Translator(
                        str(self.model_dir),
                        device="cpu",
                        compute_type="int8",
                        inter_threads=2,
                        intra_threads=intra,
                    )
                except Exception as exc:
                    raise ModelError("crash", f"加载 CTranslate2 机翻模型失败：{str(exc)[:140]}") from exc
        return self._tr

    def _translate_chunk_sync(self, chunk: list[str], beam_size: int, repetition_penalty: float) -> list[str]:
        self._ensure_translator()
        src_sp, tgt_sp = self._get_spm()
        # Flatten over-long segments into sub-chunks and track mapping back.
        expanded: list[str] = []
        mapping: list[tuple[int, int]] = []  # (orig_idx, piece_idx)
        piece_counts: list[int] = []
        for i, txt in enumerate(chunk):
            subs = _split_long_prose_segment(txt)
            piece_counts.append(len(subs))
            for j, sub in enumerate(subs):
                expanded.append(sub)
                mapping.append((i, j))

        encoded = [[self.target_token] + src_sp.encode(t, out_type=str) for t in expanded]
        with self._infer_sem:
            results = self._tr.translate_batch(  # type: ignore[union-attr]
                encoded,
                max_batch_size=self.batch_max_size,
                beam_size=beam_size,
                repetition_penalty=repetition_penalty,
                no_repeat_ngram_size=3,
                max_decoding_length=512,
                max_input_length=1024,
            )
        decoded_flat = [tgt_sp.decode(r.hypotheses[0]).strip() for r in results]

        # Reassemble any over-long split segments (preserving punctuation order).
        grouped: dict[int, list[str]] = {}
        for (orig_idx, _j), text_out in zip(mapping, decoded_flat):
            grouped.setdefault(orig_idx, []).append(text_out)
        out: list[str] = []
        for i in range(len(chunk)):
            parts = grouped.get(i, [])
            joined = " ".join(p for p in parts if p).strip()
            # Collapse space before Chinese punctuation produced across sub-chunk joins.
            joined = re.sub(r"\s+([，。！？；：、])", r"\1", joined)
            out.append(joined)
        return out

    def translate_texts_sync(self, texts: list[str], beam_size: int | None = None) -> list[str]:
        clean_in = [(t or "").strip() for t in texts]
        non_empty = [t for t in clean_in if t]
        if not non_empty:
            return ["" for _ in texts]
        bs = self.beam_size if beam_size is None else (int(beam_size) if int(beam_size) in (1, 2, 4) else self.beam_size)
        all_out: list[str] = []
        # Outer batches of 64 sentences bound peak memory and allow cooperative cancellation between batches.
        for start in range(0, len(non_empty), 64):
            sub = non_empty[start:start + 64]
            res = self._translate_chunk_sync(sub, bs, self.repetition_penalty)
            # Guarantee 1:1 alignment & non-empty results (never drop a sentence).
            for i, src in enumerate(sub):
                val = res[i] if i < len(res) else ""
                all_out.append(val if val else src)
        it = iter(all_out)
        return [next(it) if t else "" for t in clean_in]

    async def translate_texts(self, texts: list[str], beam_size: int | None = None) -> list[str]:
        return await asyncio.to_thread(self.translate_texts_sync, texts, beam_size)

    async def health_check(self) -> dict[str, Any]:
        try:
            def _probe() -> dict[str, Any]:
                out = self.translate_texts_sync(["This is a local translation test."])
                zh = out[0] if out else ""
                return {"reachable": bool(_CJK_RE.search(zh)), "models": [NMT_MODEL_ID], "detail": "" if _CJK_RE.search(zh) else f"自检返回非中文：{zh[:40]}"}

            return await asyncio.to_thread(_probe)
        except ModelError as exc:
            return {"reachable": False, "models": [], "detail": exc.message}
        except Exception as exc:
            return {"reachable": False, "models": [], "detail": str(exc)[:160]}

    async def chat(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.1,
        json_mode: bool = True,
        top_p: float | None = None,
        top_k: int | None = None,
        repeat_penalty: float | None = None,
    ) -> str:
        """Compatibility fallback: translate last user message text directly (no prompt templates)."""
        text = ""
        for m in reversed(messages or []):
            if m.get("role") == "user":
                text = str(m.get("content") or "").strip()
                break
        out = await self.translate_texts([text]) if text else [""]
        return out[0]

    async def close(self) -> None:
        # Translator has no explicit close in CTranslate2; release reference so native memory is freed.
        self._tr = None
