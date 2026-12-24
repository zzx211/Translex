from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from ..db import Database
from ..utils import AppError, new_id, utc_now

STOPWORDS = {
    "the", "a", "an", "of", "and", "or", "to", "in", "on", "for", "with", "by", "as",
    "is", "are", "was", "were", "be", "been", "being", "that", "this", "these", "those",
    "it", "its", "from", "at", "we", "our", "their", "which", "can", "may", "not", "than",
    "into", "using", "use", "used", "based", "also", "such", "more", "most", "between",
}

GENERIC_CN_PARTS = (
    "的", "了", "是", "在", "与", "和", "及", "或", "对", "中", "为", "以", "其", "该",
)


def _normalize_term(term: str) -> str:
    return re.sub(r"\s+", " ", term).strip()


def term_in_text(term: str, text: str) -> bool:
    pattern = r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


class GlossaryService:
    def __init__(self, db: Database):
        self.db = db

    def list_terms(
        self, scope: str | None = None, document_id: str | None = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM glossary_terms WHERE 1=1"
        params: list[Any] = []
        if scope:
            sql += " AND scope = ?"
            params.append(scope)
        if document_id is not None:
            sql += " AND document_id = ?"
            params.append(document_id)
        sql += " ORDER BY confirmed DESC, occurrences DESC, source_term ASC"
        rows = self.db.query_all(sql, tuple(params))
        return rows

    def save_term(
        self,
        source_term: str,
        target_term: str,
        scope: str = "global",
        document_id: str | None = None,
        confirmed: bool = True,
        term_id: str | None = None,
    ) -> dict[str, Any]:
        source = _normalize_term(source_term)
        target = _normalize_term(target_term)
        if not source or len(source) > 120:
            raise AppError(400, "英文术语不能为空且不能超过 120 个字符。", "INVALID_TERM")
        if not target or len(target) > 120:
            raise AppError(400, "中文译法不能为空且不能超过 120 个字符。", "INVALID_TERM")
        if scope not in ("global", "document"):
            raise AppError(400, "术语范围不正确。", "INVALID_TERM_SCOPE")
        if scope == "document":
            if not document_id:
                raise AppError(400, "文档级术语必须指定文献。", "INVALID_TERM_SCOPE")
            doc = self.db.query_one("SELECT id FROM documents WHERE id = ?", (document_id,))
            if not doc:
                raise AppError(404, "文献不存在。", "DOCUMENT_NOT_FOUND")
            doc_id = document_id
        else:
            doc_id = None

        now = utc_now()
        with self.db.connect(write=True) as conn:
            existing = None
            if term_id:
                existing = conn.execute(
                    "SELECT * FROM glossary_terms WHERE id = ?", (term_id,)
                ).fetchone()
            if existing is None:
                if scope == "global":
                    existing = conn.execute(
                        "SELECT * FROM glossary_terms WHERE scope='global' AND lower(source_term)=lower(?)",
                        (source,),
                    ).fetchone()
                else:
                    existing = conn.execute(
                        "SELECT * FROM glossary_terms WHERE scope='document' AND document_id=? AND lower(source_term)=lower(?)",
                        (doc_id, source),
                    ).fetchone()

            if existing is not None:
                conn.execute(
                    "UPDATE glossary_terms SET source_term=?, target_term=?, confirmed=?, "
                    "occurrences=MAX(occurrences, ?), updated_at=? WHERE id=?",
                    (source, target, 1 if confirmed else existing["confirmed"], 0, now, existing["id"]),
                )
                tid = existing["id"]
            else:
                tid = new_id()
                conn.execute(
                    "INSERT INTO glossary_terms(id, scope, document_id, source_term, target_term, confirmed, occurrences, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)",
                    (tid, scope, doc_id, source, target, 1 if confirmed else 0, now, now),
                )
            row = conn.execute("SELECT * FROM glossary_terms WHERE id = ?", (tid,)).fetchone()
            return dict(row)

    def confirm_term(self, term_id: str, target_term: str | None = None) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM glossary_terms WHERE id = ?", (term_id,))
        if not row:
            raise AppError(404, "术语不存在。", "TERM_NOT_FOUND")
        target = target_term if target_term is not None else row["target_term"]
        return self.save_term(
            row["source_term"],
            target,
            scope=row["scope"],
            document_id=row["document_id"],
            confirmed=True,
            term_id=term_id,
        )

    def delete_term(self, term_id: str) -> None:
        with self.db.connect(write=True) as conn:
            cur = conn.execute("DELETE FROM glossary_terms WHERE id = ?", (term_id,))
            if cur.rowcount == 0:
                raise AppError(404, "术语不存在。", "TERM_NOT_FOUND")

    def get_prompt_terms(self, document_id: str, limit: int = 30) -> list[dict[str, Any]]:
        """Confirmed document terms override global; unconfirmed suggestions come last."""
        doc_confirmed = self.db.query_all(
            "SELECT * FROM glossary_terms WHERE scope='document' AND document_id=? AND confirmed=1 "
            "ORDER BY updated_at DESC LIMIT ?",
            (document_id, limit),
        )
        used = {r["source_term"].lower() for r in doc_confirmed}
        global_confirmed = self.db.query_all(
            "SELECT * FROM glossary_terms WHERE scope='global' AND confirmed=1 ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        )
        merged = list(doc_confirmed)
        for row in global_confirmed:
            if len(merged) >= limit:
                break
            if row["source_term"].lower() not in used:
                merged.append(row)
                used.add(row["source_term"].lower())

        confirmed = [r for r in merged if r["confirmed"] == 1][:limit]
        remaining = max(0, limit - len(confirmed))
        suggested: list[dict[str, Any]] = []
        if remaining > 0:
            suggested = self.db.query_all(
                "SELECT * FROM glossary_terms WHERE confirmed=0 AND "
                "((scope='document' AND document_id=?) OR scope='global') "
                "ORDER BY (CASE WHEN scope='document' THEN 0 ELSE 1 END), occurrences DESC LIMIT ?",
                (document_id, remaining),
            )
        return confirmed + suggested

    def auto_extract_from_translations(self, document_id: str, min_freq: int = 3) -> int:
        """Mine frequent multiword English terms and align recurring Chinese renderings.

        Only unconfirmed suggestions (confirmed=0) are created, so user-confirmed terms
        always take precedence and are never overwritten.
        """
        rows = self.db.query_all(
            "SELECT source_text, COALESCE(final_translation, '') AS zh FROM sentences "
            "WHERE document_id = ? AND kind IN ('paragraph','list_item','heading') "
            "AND translation_status IN ('completed','preserved')",
            (document_id,),
        )
        if len(rows) < 5:
            return 0

        ngram_counts: Counter[str] = Counter()
        for r in rows:
            words = re.findall(r"[A-Za-z][A-Za-z-]{2,}", r["source_text"].lower())
            for n in (2, 3):
                for i in range(len(words) - n + 1):
                    gram = words[i : i + n]
                    if gram[0] in STOPWORDS or gram[-1] in STOPWORDS:
                        continue
                    if sum(w in STOPWORDS for w in gram) > 1:
                        continue
                    ngram_counts[" ".join(gram)] += 1

        candidates = [t for t, c in ngram_counts.items() if c >= min_freq]
        candidates.sort(key=lambda t: (ngram_counts[t], len(t)), reverse=True)
        candidates = candidates[:40]
        if not candidates:
            return 0

        existing = self.db.query_all(
            "SELECT source_term FROM glossary_terms WHERE "
            "scope='global' OR (scope='document' AND document_id=?)",
            (document_id,),
        )
        existing_keys = {r["source_term"].lower() for r in existing}

        created = 0
        with self.db.connect(write=True) as conn:
            for term in candidates:
                pattern = r"(?<![a-z])" + re.escape(term) + r"(?![a-z])"
                matched = [r["zh"] for r in rows if re.search(pattern, r["source_text"], re.I) and r["zh"]]
                if len(matched) < min_freq:
                    continue
                cn_counts: Counter[str] = Counter()
                for zh in matched:
                    seen: set[str] = set()
                    clean = re.sub(r"[\u4e00-\u9fff]+", lambda m: m.group(0), zh)
                    # Extract contiguous Chinese runs and substrings of length 2..8.
                    for run in re.findall(r"[\u4e00-\u9fff]{2,30}", clean):
                        for ln in range(2, min(8, len(run)) + 1):
                            for i in range(len(run) - ln + 1):
                                gram = run[i : i + ln].strip("".join(GENERIC_CN_PARTS))
                                junk = ("译文", "中文", "流畅", "自然", "这是一", "本文")
                                if (
                                    len(gram) >= 2
                                    and not any(gram.startswith(p) or gram.endswith(p) for p in GENERIC_CN_PARTS)
                                    and not any(j in gram for j in junk)
                                ):
                                    seen.add(gram)
                    for item in seen:
                        cn_counts[item] += 1
                if not cn_counts:
                    continue
                best_term, best_hits = max(
                    cn_counts.items(),
                    key=lambda kv: (kv[1] / len(matched), min(len(kv[0]), 6) * 0.02, kv[1]),
                )
                if best_hits / len(matched) < 0.65:
                    continue
                now = utc_now()
                try:
                    existing_row = conn.execute(
                        "SELECT id, confirmed, target_term FROM glossary_terms WHERE scope='document' AND document_id=? AND lower(source_term)=lower(?)",
                        (document_id, term),
                    ).fetchone()
                    if existing_row:
                        # Never overwrite user-confirmed terms; improve unconfirmed suggestions with new evidence.
                        if not existing_row["confirmed"]:
                            conn.execute(
                                "UPDATE glossary_terms SET target_term=?, occurrences=?, updated_at=? WHERE id=?",
                                (best_term, len(matched), now, existing_row["id"]),
                            )
                        continue
                    # Also respect global confirmed terms of same source.
                    g_conf = conn.execute(
                        "SELECT 1 FROM glossary_terms WHERE scope='global' AND confirmed=1 AND lower(source_term)=lower(?) LIMIT 1",
                        (term,),
                    ).fetchone()
                    if g_conf:
                        continue
                    tid = new_id()
                    conn.execute(
                        "INSERT INTO glossary_terms(id, scope, document_id, source_term, target_term, confirmed, occurrences, created_at, updated_at) "
                        "VALUES (?, 'document', ?, ?, ?, 0, ?, ?, ?)",
                        (tid, document_id, term, best_term, len(matched), now, now),
                    )
                    existing_keys.add(term.lower())
                    created += 1
                except Exception:
                    continue
        return created
