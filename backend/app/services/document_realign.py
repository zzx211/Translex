"""Re-parse an already-parsed document with the current parser rules while transplanting existing
machine and manual translations for sentences whose text is unchanged.

Use case: upgrading parser line-fragment merging, figure-label exclusion or bibliography entry rules
on documents that were already fully translated. Rebuilding from scratch would discard translations;
hand-editing individual rows leaves stale segment/page refs and alignment groups inconsistent. This
module atomically rebuilds paragraphs/sentences/sentence_page_refs/alignment_groups while:
- keeping existing page rows and page_ids stable;
- transplanting machine translations (and manual edits, which always take top priority) by exact
  compact-alnum text identity (robust to line-break spaces, dehyphenation and sub/superscript spacing);
- preserving formula / reference rows locally (references reverted to clean original source text);
- locally translating standard section headings deterministically;
- marking only genuinely new/changed non-preserved sentences 'pending' and queueing a translation task
  only for pages that actually contain pending start-page sentences.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..utils import json_dumps, json_loads, new_id, utc_now
from .document_service import ensure_queued_task, recompute_document_stats
from .pdf_parser import ParsedDocument, ParsedSentence
from .protection import is_dense_numeric_data
from .translator import local_heading_translation, looks_corrupt_json_leak


def _compact_key(text: str) -> str:
    return "".join(ch.lower() for ch in (text or "") if ch.isalnum())


def realign_document_structure(
    db,
    doc_id: str,
    parsed: ParsedDocument,
    preserve_references: bool = True,
) -> dict[str, Any]:
    now = utc_now()
    with db.connect(write=True) as conn:
        doc_row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not doc_row:
            raise ValueError(f"Document not found: {doc_id}")

        old_sents = [dict(r) for r in conn.execute("SELECT * FROM sentences WHERE document_id=? ORDER BY order_index ASC", (doc_id,)).fetchall()]
        bank: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for s in old_sents:
            k = _compact_key(s["source_text"])
            if k:
                bank[k].append(s)
        # Prefer manual edits first, then non-preserved completed translations, within each bucket.
        for k in bank:
            bank[k].sort(
                key=lambda s: (
                    0 if s["is_manually_edited"] else 1,
                    0 if s["translation_status"] == "completed" and (s["final_translation"] or "").strip() else 1,
                    s["order_index"],
                )
            )

        page_rows = conn.execute("SELECT page_id, page_number FROM pages WHERE document_id=?", (doc_id,)).fetchall()
        page_id_by_num = {int(r["page_number"]): r["page_id"] for r in page_rows}

        resolved: list[dict[str, Any]] = []
        stats = {"total": 0, "manual_kept": 0, "transplanted": 0, "preserved_local": 0, "heading_local": 0, "pending_new": 0}
        for ps in parsed.sentences:
            stats["total"] += 1
            k = _compact_key(ps.source_text)
            cand_list = bank.get(k) or []
            old = cand_list.pop(0) if cand_list else None

            # Fallback for manual edits whose heading was split out by the improved parser:
            # attach the user's manual edit to the body sentence contained in the old edited sentence.
            if (
                old is None
                and len(k) >= 25
                and ps.kind not in ("reference", "formula")
                and not ps.preserve_by_default
            ):
                for mk, mlist in bank.items():
                    for cand_s in mlist:
                        if not cand_s.get("is_manually_edited") or not (cand_s.get("final_translation") or "").strip():
                            continue
                        if cand_s.get("_used_for_manual"):
                            continue
                        if len(mk) > len(k) and k in mk and (len(k) / max(1, len(mk))) >= 0.45:
                            old = cand_s
                            cand_s["_used_for_manual"] = True
                            break
                    if old is not None:
                        break

            mt = ed = final = None
            manual = 0
            t_status = "pending"

            if old is not None and old["is_manually_edited"] and (old["final_translation"] or "").strip():
                # User's manual edit always survives realignment.
                mt = old["machine_translation"]
                ed = old["edited_translation"]
                final = old["final_translation"]
                manual = 1
                t_status = "completed"
                stats["manual_kept"] += 1
            elif preserve_references and ps.kind == "reference":
                mt = ps.source_text
                final = ps.source_text
                t_status = "preserved"
                stats["preserved_local"] += 1
            elif (
                ps.page_number == 1
                and (
                    ("@" in ps.source_text and len(ps.source_text) < 220)
                    or (
                        ps.bbox and float(ps.bbox[1]) < 250.0 and len(ps.source_text) < 100
                        and (" and " in ps.source_text) and ps.kind in ("paragraph", "heading")
                        and not ps.source_text.rstrip().endswith((".", ";"))
                    )
                )
            ):
                # Page-1 author names and email/affiliation header lines stay verbatim (matching layout is_author/is_email).
                mt = ps.source_text
                final = ps.source_text
                t_status = "preserved"
                stats["preserved_local"] += 1
            elif ps.preserve_by_default or ps.kind == "formula" or is_dense_numeric_data(ps.source_text):
                mt = ps.source_text
                final = ps.source_text
                t_status = "preserved"
                stats["preserved_local"] += 1
            elif ps.kind == "heading" and local_heading_translation(ps.source_text) is not None:
                zh_h = local_heading_translation(ps.source_text) or ""
                mt = zh_h
                final = zh_h
                t_status = "completed"
                stats["heading_local"] += 1
            elif (
                old is not None
                and (old["final_translation"] or "").strip()
                and old["translation_status"] in ("completed", "preserved")
                and old["kind"] not in ("reference", "formula")
                and not looks_corrupt_json_leak(old["final_translation"])
            ):
                mt = old["machine_translation"]
                final = old["final_translation"]
                if old["translation_status"] == "preserved":
                    t_status = "preserved"
                    stats["preserved_local"] += 1
                else:
                    t_status = "completed"
                    stats["transplanted"] += 1
            else:
                t_status = "pending"
                stats["pending_new"] += 1

            resolved.append({
                "ps": ps,
                "mt": mt, "ed": ed, "final": final, "manual": manual,
                "status": t_status,
            })

        # Clear derived tables (sentence_page_refs cascades from sentences).
        conn.execute("DELETE FROM sentences WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM paragraphs WHERE document_id=?", (doc_id,))
        conn.execute("DELETE FROM alignment_groups WHERE document_id=?", (doc_id,))

        # Upsert pages keeping page_id stable; compute per-page start-sentence counts and completion.
        res_by_start_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for r in resolved:
            res_by_start_page[r["ps"].page_number].append(r)

        pg_status_by_num: dict[int, str] = {}
        page_id_map: dict[int, str] = {}
        for pg in parsed.pages:
            pnum = pg.page_number
            page_id = page_id_by_num.get(pnum) or new_id()
            page_id_map[pnum] = page_id
            start_res = res_by_start_page.get(pnum, [])
            st_count = len(start_res)
            done_count = sum(1 for r in start_res if r["status"] in ("completed", "preserved") and r["final"] is not None)
            if pg.status == "failed":
                p_status = "failed"
                p_err = pg.error_message
            elif st_count == 0 or done_count == st_count:
                p_status = "completed"
                p_err = None
            else:
                p_status = "pending"
                p_err = None
            pg_status_by_num[pnum] = p_status
            completed_at = now if p_status == "completed" else None
            if pnum in page_id_by_num:
                conn.execute(
                    "UPDATE pages SET width=?, height=?, raw_text=?, status=?, sentence_count=?, completed_sentences=?, "
                    "error_message=?, completed_at=?, updated_at=? WHERE page_id=?",
                    (pg.width, pg.height, pg.raw_text[:50000], p_status, st_count, done_count, p_err, completed_at, now, page_id),
                )
            else:
                conn.execute(
                    "INSERT INTO pages(page_id, document_id, page_number, width, height, raw_text, status, "
                    "sentence_count, completed_sentences, error_message, completed_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (page_id, doc_id, pnum, pg.width, pg.height, pg.raw_text[:50000], p_status, st_count, done_count, p_err, completed_at, now),
                )

        para_id_map: dict[str, str] = {}
        for p in parsed.paragraphs:
            pid = new_id()
            para_id_map[p.key] = pid
            conn.execute(
                "INSERT INTO paragraphs(paragraph_id, document_id, page_number, end_page_number, kind, order_index, source_text, bbox_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pid, doc_id, p.page_number, p.end_page_number, p.kind, p.order_index, p.source_text, json_dumps(p.bbox) if p.bbox else None),
            )

        for r in resolved:
            ps: ParsedSentence = r["ps"]
            sid = new_id()
            pid = para_id_map.get(ps.paragraph_key)
            page_id = page_id_map.get(ps.page_number) or page_id_map[1]
            conn.execute(
                "INSERT INTO sentences(sentence_id, document_id, page_number, end_page_number, paragraph_id, page_id, "
                "order_index, sentence_index, kind, source_text, bbox_json, machine_translation, edited_translation, "
                "final_translation, is_manually_edited, translation_status, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    sid, doc_id, ps.page_number, ps.end_page_number, pid, page_id,
                    ps.order_index, ps.sentence_index, ps.kind, ps.source_text,
                    json_dumps(ps.bbox) if ps.bbox else None,
                    r["mt"], r["ed"], r["final"], r["manual"], r["status"], now, now,
                ),
            )
            seen_ref_pages: set[int] = set()
            for ref_page, seg_text in ps.segments:
                if ref_page in seen_ref_pages:
                    continue
                seen_ref_pages.add(ref_page)
                conn.execute(
                    "INSERT INTO sentence_page_refs(sentence_id, page_number, segment_text) VALUES (?, ?, ?)",
                    (sid, ref_page, seg_text),
                )
            conn.execute(
                "INSERT INTO alignment_groups(id, document_id, page_number, paragraph_id, source_sentence_ids, custom_translation, order_index, updated_at) "
                "VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                (new_id(), doc_id, ps.page_number, pid, json_dumps([sid]), ps.order_index * 10.0, now),
            )

        err_msg = None if not parsed.scanned else "扫描版 PDF 缺少文本层，未生成自动翻译。"
        conn.execute(
            "UPDATE documents SET page_count=?, toc_json=?, parse_status='ready', error_message=?, updated_at=? WHERE id=?",
            (parsed.page_count, json_dumps(parsed.toc), err_msg, now, doc_id),
        )
        # Cancel superseded unfinished tasks before queueing a fresh task if pending pages exist.
        conn.execute(
            "UPDATE translation_tasks SET status='cancelled', finished_at=?, updated_at=? WHERE document_id=? AND status IN ('queued','running','paused')",
            (now, now, doc_id),
        )
        stats_res = recompute_document_stats(conn, doc_id)
        has_pending_pages = any(st == "pending" for st in pg_status_by_num.values())
        queued_task_id = ensure_queued_task(conn, doc_id) if has_pending_pages else None
        # Refresh stats again after ensure_queued_task updated document status.
        stats_res = recompute_document_stats(conn, doc_id)
        return {
            **stats,
            "queued_task_id": queued_task_id,
            "document_stats": stats_res,
        }
