from __future__ import annotations

import json
from typing import Any

from ..db import Database
from ..utils import AppError, json_dumps, json_loads, new_id, utc_now
from .document_service import ensure_queued_task, escape_like, recompute_document_stats

MANUAL_HISTORY_SOURCES = ("manual", "restore_machine", "undo", "retranslate_replace", "history_restore")


def serialize_sentence(row: dict[str, Any]) -> dict[str, Any]:
    return dict(row)


def _join_zh(parts: list[str]) -> str:
    cleaned = [p.strip() for p in parts if p and p.strip()]
    if not cleaned:
        return ""
    out = cleaned[0]
    for part in cleaned[1:]:
        if not out:
            out = part
        elif out[-1].isascii() and out[-1].isalnum() and part[0].isascii() and part[0].isalnum():
            out += " " + part
        else:
            out += part
    return out


class ReaderService:
    def __init__(self, db: Database, broker=None):
        self.db = db
        self.broker = broker

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    def _get_active_doc(self, conn, doc_id: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", (doc_id,)).fetchone()
        if not row:
            raise AppError(404, "文献不存在或已在回收站中。", "DOCUMENT_NOT_FOUND")
        return dict(row)

    # ---------- Page assembly ----------

    def get_page(self, doc_id: str, page_number: int) -> dict[str, Any]:
        with self.db.connect(write=False) as conn:
            doc = self._get_active_doc(conn, doc_id)
            page_count = int(doc["page_count"] or 0)
            if page_number < 1 or page_number > max(1, page_count):
                raise AppError(404, f"页码超出范围（1–{page_count}）。", "PAGE_OUT_OF_RANGE")

            page = conn.execute(
                "SELECT * FROM pages WHERE document_id=? AND page_number=?", (doc_id, page_number)
            ).fetchone()
            if not page:
                raise AppError(404, "该页尚未完成解析或不存在。", "PAGE_NOT_FOUND")

            s_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM sentences WHERE document_id=? AND page_number=? ORDER BY order_index ASC",
                    (doc_id, page_number),
                ).fetchall()
            ]
            s_by_id = {s["sentence_id"]: s for s in s_rows}

            g_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM alignment_groups WHERE document_id=? AND page_number=? "
                    "ORDER BY order_index ASC, id ASC",
                    (doc_id, page_number),
                ).fetchall()
            ]

            # Track how many groups reference each source sentence to flag split mappings.
            ref_counts: dict[str, int] = {}
            covered: set[str] = set()
            for g in g_rows:
                ids = json_loads(g["source_sentence_ids"], []) or []
                for sid in ids:
                    ref_counts[sid] = ref_counts.get(sid, 0) + 1
                    covered.add(sid)

            items: list[dict[str, Any]] = []
            used_sids: set[str] = set()
            for g in g_rows:
                ids = json_loads(g["source_sentence_ids"], []) or []
                members = [s_by_id[sid] for sid in ids if sid in s_by_id]
                if not members:
                    continue
                for m in members:
                    used_sids.add(m["sentence_id"])
                items.append(self._group_to_dict(g, members, ref_counts, page_number))

            # Guarantee no sentence ever disappears if groups were modified concurrently.
            for s in s_rows:
                if s["sentence_id"] not in used_sids:
                    synthetic = {
                        "id": f"auto-{s['sentence_id']}",
                        "paragraph_id": s["paragraph_id"],
                        "source_sentence_ids": json_dumps([s["sentence_id"]]),
                        "custom_translation": None,
                        "order_index": float(s["order_index"] * 10),
                    }
                    items.append(self._group_to_dict(synthetic, [s], ref_counts, page_number))

            continuations = [
                dict(r)
                for r in conn.execute(
                    "SELECT s.sentence_id, s.page_number AS start_page_number, r.segment_text, "
                    "COALESCE(s.final_translation, s.machine_translation) AS translation "
                    "FROM sentence_page_refs r JOIN sentences s ON s.sentence_id=r.sentence_id "
                    "WHERE r.page_number=? AND s.page_number < ? AND s.page_number >= ? - 3 "
                    "ORDER BY s.order_index ASC",
                    (page_number, page_number, page_number),
                ).fetchall()
            ]

            tasks = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, status, pause_reason, current_page, completed_pages, failed_pages, total_pages, "
                    "last_error, updated_at FROM translation_tasks WHERE document_id=? ORDER BY created_at DESC LIMIT 3",
                    (doc_id,),
                ).fetchall()
            ]
            active_task = next((t for t in tasks if t["status"] in ("queued", "running", "paused")), None)

        return {
            "document_id": doc_id,
            "page_id": page["page_id"],
            "page_number": page_number,
            "page_count": page_count,
            "page": {
                "page_id": page["page_id"],
                "page_number": page["page_number"],
                "status": page["status"],
                "sentence_count": page["sentence_count"],
                "completed_sentences": page["completed_sentences"],
                "error_message": page["error_message"],
                "width": page["width"],
                "height": page["height"],
            },
            "items": items,
            "continuations": continuations,
            "document": {
                "id": doc["id"],
                "title": doc["title"],
                "status": doc["status"],
                "parse_status": doc["parse_status"],
                "error_message": doc["error_message"],
                "completed_pages": doc["completed_pages"],
                "failed_pages": doc["failed_pages"],
                "page_count": doc["page_count"],
                "total_sentences": doc["total_sentences"],
                "translated_sentences": doc["translated_sentences"],
                "progress": round((doc["completed_pages"] / doc["page_count"]) * 100, 1)
                if doc["page_count"]
                else 0.0,
                "toc": json_loads(doc["toc_json"], []) or [],
            },
            "task": active_task or (tasks[0] if tasks else None),
        }

    @staticmethod
    def _group_to_dict(
        g: dict[str, Any],
        members: list[dict[str, Any]],
        ref_counts: dict[str, int],
        page_number: int,
    ) -> dict[str, Any]:
        ids = [m["sentence_id"] for m in members]
        statuses = {m["translation_status"] for m in members}
        if len(members) == 1:
            t_status = members[0]["translation_status"]
        elif statuses == {"preserved"}:
            t_status = "preserved"
        elif statuses <= {"completed", "preserved"}:
            t_status = "completed"
        elif "translating" in statuses:
            t_status = "translating"
        elif "failed" in statuses:
            t_status = "failed"
        else:
            t_status = "pending"

        if g.get("custom_translation") is not None:
            translation = g["custom_translation"]
            manual = True
        else:
            translation = _join_zh([m.get("final_translation") or "" for m in members])
            manual = any(m.get("is_manually_edited") for m in members)

        machine_parts = [m.get("machine_translation") for m in members]
        machine = _join_zh([p for p in machine_parts if p]) if all(machine_parts) else None
        is_split = any(ref_counts.get(sid, 0) > 1 for sid in ids)
        is_multi = len(ids) > 1

        warnings = sorted({m["warning"] for m in members if m.get("warning")})
        return {
            "id": g["id"],
            "sentence_ids": ids,
            "page_number": page_number,
            "paragraph_id": g.get("paragraph_id") or members[0]["paragraph_id"],
            "kind": members[0]["kind"],
            "source_text": " ".join(m["source_text"] for m in members),
            "source_parts": [
                {"sentence_id": m["sentence_id"], "text": m["source_text"], "source_page": m["page_number"], "bbox": json_loads(m.get("bbox_json"), None)}
                for m in members
            ],
            "translation": translation,
            "machine_translation": machine,
            "custom_translation": g.get("custom_translation"),
            "is_group": is_multi,
            "is_split": is_split,
            "is_manually_edited": bool(manual),
            "translation_status": t_status,
            "revision": max(int(m.get("revision") or 0) for m in members),
            "bbox": json_loads(members[0].get("bbox_json"), None),
            "end_page_number": members[-1]["end_page_number"],
            "warning": "；".join(warnings) if warnings else None,
            "updated_at": max(m.get("updated_at") or "" for m in members),
        }

    # ---------- Sentence machine writes (worker & retranslate share this CAS guard) ----------

    def save_machine_result(
        self,
        sentence_id: str,
        zh: str,
        warning: str | None = None,
        status_value: str = "completed",
        force_replace_manual: bool = False,
        expected_revision: int | None = None,
    ) -> tuple[bool, str]:
        """Persist machine translation safely.

        Returns (applied_to_final, outcome) where outcome is:
          'updated' | 'manual_kept' | 'skipped_deleted' | 'skipped_missing'
        Human edits are never clobbered by background tasks or stale retranslation clicks.
        """
        now = utc_now()
        with self.db.connect(write=True) as conn:
            row = conn.execute(
                "SELECT s.*, d.deleted_at FROM sentences s JOIN documents d ON d.id=s.document_id "
                "WHERE s.sentence_id=?",
                (sentence_id,),
            ).fetchone()
            if row is None:
                return False, "skipped_missing"
            if row["deleted_at"] is not None:
                return False, "skipped_deleted"

            is_manual = bool(row["is_manually_edited"])
            revision_changed = expected_revision is not None and int(row["revision"]) != int(expected_revision)
            replace_allowed = not is_manual or (force_replace_manual and not revision_changed)

            old_final = row["final_translation"]
            old_edited = row["edited_translation"]
            old_manual_flag = int(row["is_manually_edited"] or 0)
            old_machine = row["machine_translation"]

            if replace_allowed:
                new_final = zh
                new_edited = None
                new_manual_flag = 0
                outcome = "updated"
                hist_source = "retranslate_replace" if force_replace_manual and is_manual else "machine"
            else:
                new_final = row["final_translation"]
                new_edited = row["edited_translation"]
                new_manual_flag = 1
                outcome = "manual_kept"
                hist_source = "machine_background"
                # If user had edited a previously pending sentence, status already completed.
                if row["translation_status"] in ("completed", "preserved"):
                    status_value = row["translation_status"]

            conn.execute(
                "UPDATE sentences SET machine_translation=?, edited_translation=?, final_translation=?, "
                "is_manually_edited=?, translation_status=?, warning=?, updated_at=? WHERE sentence_id=?",
                (zh, new_edited, new_final, new_manual_flag, status_value, warning, now, sentence_id),
            )
            conn.execute(
                "INSERT INTO edit_history(id, sentence_id, document_id, source, old_text, new_text, "
                "old_final_translation, new_final_translation, old_edited_translation, new_edited_translation, "
                "old_is_manually_edited, new_is_manually_edited, old_machine_translation, new_machine_translation, "
                "note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id(), sentence_id, row["document_id"], hist_source,
                    old_final, new_final, old_final, new_final, old_edited, new_edited,
                    old_manual_flag, new_manual_flag, old_machine, zh,
                    "后台机器译文已更新，人工修改已保留" if outcome == "manual_kept" and is_manual else None,
                    now,
                ),
            )
            updated_row = dict(
                conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone()
            )
        self._emit(
            "sentence.updated",
            {
                "document_id": row["document_id"],
                "page_number": updated_row["page_number"],
                "sentence_id": sentence_id,
                "sentence": serialize_sentence(updated_row),
                "outcome": outcome,
            },
        )
        return replace_allowed, outcome

    def save_sentence_failure(self, sentence_id: str, reason: str) -> None:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            # Never degrade an already available translation (manual or prior machine result) on retranslate failure.
            conn.execute(
                "UPDATE sentences SET translation_status=CASE WHEN is_manually_edited=1 OR (final_translation IS NOT NULL AND translation_status='completed') "
                "THEN 'completed' WHEN translation_status='preserved' THEN 'preserved' ELSE 'failed' END, "
                "warning=?, retry_count=retry_count+1, updated_at=? WHERE sentence_id=?",
                (reason[:300], now, sentence_id),
            )
        row = self.db.query_one("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,))
        if row:
            self._emit(
                "sentence.updated",
                {
                    "document_id": row["document_id"],
                    "page_number": row["page_number"],
                    "sentence_id": sentence_id,
                    "sentence": row,
                    "outcome": "failed",
                },
            )

    # ---------- Manual editing, history, undo ----------

    def update_sentence_translation(
        self,
        sentence_id: str,
        text: str,
        base_revision: int | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        cleaned = (text or "").strip()
        if not cleaned:
            raise AppError(400, "译文不能为空。如需使用机器译文，请点击“恢复机器翻译”。", "EMPTY_TRANSLATION")
        if len(cleaned) > 20000:
            raise AppError(400, "单句译文过长（超过 20000 字符）。", "TRANSLATION_TOO_LONG")

        now = utc_now()
        with self.db.connect(write=True) as conn:
            row = conn.execute(
                "SELECT s.*, d.deleted_at FROM sentences s JOIN documents d ON d.id=s.document_id "
                "WHERE s.sentence_id=?",
                (sentence_id,),
            ).fetchone()
            if not row or row["deleted_at"] is not None:
                raise AppError(404, "句子所属文献不存在或已移入回收站。", "DOCUMENT_NOT_FOUND")

            if base_revision is not None and int(row["revision"]) != int(base_revision):
                raise AppError(
                    409,
                    "这句译文已在其他窗口或标签页中被修改。已为你保留当前输入，可选择保留最新版本或覆盖。",
                    "REVISION_CONFLICT",
                    {"current": serialize_sentence(dict(row))},
                )

            # If sentence belongs to a split group, clear group custom overrides on this sentence so single-unit
            # edits stay authoritative (split groups are explicitly reset to per-sentence editing).
            groups_containing = [
                dict(g)
                for g in conn.execute(
                    "SELECT * FROM alignment_groups WHERE document_id=? AND page_number=?",
                    (row["document_id"], row["page_number"]),
                ).fetchall()
                if sentence_id in (json_loads(g["source_sentence_ids"], []) or [])
            ]
            if any(len(json_loads(g["source_sentence_ids"], []) or []) > 1 for g in groups_containing):
                raise AppError(
                    409,
                    "该句属于多句合并的译文单元，请直接编辑对应的合并译文块，或先点击“还原逐句对应”。",
                    "GROUPED_TRANSLATION",
                )
            for g in groups_containing:
                if g["custom_translation"] is not None or len(groups_containing) > 1:
                    conn.execute("DELETE FROM alignment_groups WHERE id=?", (g["id"],))
                    conn.execute(
                        "INSERT INTO alignment_groups(id, document_id, page_number, paragraph_id, source_sentence_ids, custom_translation, order_index, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                        (new_id(), row["document_id"], row["page_number"], row["paragraph_id"], json_dumps([sentence_id]), float(row["order_index"] * 10), now),
                    )

            old_final = row["final_translation"]
            old_edited = row["edited_translation"]
            old_manual = int(row["is_manually_edited"] or 0)
            new_status = "completed" if row["translation_status"] in ("pending", "translating", "failed") else row["translation_status"]

            conn.execute(
                "UPDATE sentences SET edited_translation=?, final_translation=?, is_manually_edited=1, "
                "translation_status=?, revision=revision+1, updated_at=? WHERE sentence_id=?",
                (cleaned, cleaned, new_status, now, sentence_id),
            )
            conn.execute(
                "INSERT INTO edit_history(id, sentence_id, document_id, source, old_text, new_text, "
                "old_final_translation, new_final_translation, old_edited_translation, new_edited_translation, "
                "old_is_manually_edited, new_is_manually_edited, old_machine_translation, new_machine_translation, note, created_at) "
                "VALUES (?, ?, ?, 'manual', ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
                (
                    new_id(), sentence_id, row["document_id"], old_final, cleaned, old_final, cleaned,
                    old_edited, cleaned, old_manual, row["machine_translation"], row["machine_translation"],
                    note, now,
                ),
            )
            updated = dict(conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone())
            self._finalize_page_if_ready(conn, row["document_id"], row["page_id"])
            doc_stats = recompute_document_stats(conn, row["document_id"])

        self._emit(
            "sentence.updated",
            {
                "document_id": row["document_id"],
                "page_number": row["page_number"],
                "sentence_id": sentence_id,
                "sentence": updated,
                "outcome": "manual_saved",
            },
        )
        self._emit(
            "document.updated",
            {
                "document_id": row["document_id"],
                "progress": round((doc_stats.get("completed_pages", 0) / max(1, doc_stats.get("page_count", 1))) * 100, 1),
                "completed_pages": doc_stats.get("completed_pages"),
                "translated_sentences": doc_stats.get("translated_sentences"),
                "status": doc_stats.get("status"),
                "reason": "manual_edit_progress",
            },
        )
        return updated

    @staticmethod
    def _finalize_page_if_ready(conn, doc_id: str, page_id: str) -> None:
        page = conn.execute("SELECT * FROM pages WHERE page_id=?", (page_id,)).fetchone()
        if not page:
            return
        remaining = conn.execute(
            "SELECT COUNT(*) AS c FROM sentences WHERE page_id=? AND NOT (translation_status IN ('completed','preserved') AND final_translation IS NOT NULL)",
            (page_id,),
        ).fetchone()["c"]
        now = utc_now()
        if remaining == 0 and page["sentence_count"] > 0:
            conn.execute(
                "UPDATE pages SET status='completed', completed_at=COALESCE(completed_at, ?), error_message=NULL, updated_at=? WHERE page_id=?",
                (now, now, page_id),
            )
        elif page["status"] == "completed" and remaining > 0:
            conn.execute(
                "UPDATE pages SET status='pending', completed_at=NULL, updated_at=? WHERE page_id=?",
                (now, page_id),
            )

    def get_sentence(self, sentence_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,))
        if not row:
            raise AppError(404, "句子不存在。", "SENTENCE_NOT_FOUND")
        return row

    def get_history(self, sentence_id: str, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 200))
        return self.db.query_all(
            "SELECT * FROM edit_history WHERE sentence_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
            (sentence_id, limit),
        )

    def undo_sentence(self, sentence_id: str) -> dict[str, Any]:
        placeholders = ",".join("?" for _ in MANUAL_HISTORY_SOURCES)
        with self.db.connect(write=True) as conn:
            row = conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone()
            if not row:
                raise AppError(404, "句子不存在。", "SENTENCE_NOT_FOUND")
            hist = conn.execute(
                f"SELECT * FROM edit_history WHERE sentence_id=? AND undone=0 AND source IN ({placeholders}) "
                "ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (sentence_id, *MANUAL_HISTORY_SOURCES),
            ).fetchone()
            if not hist:
                raise AppError(400, "没有可撤销的人工修改记录。", "NOTHING_TO_UNDO")

            now = utc_now()
            target_final = hist["old_final_translation"] if hist["old_final_translation"] is not None else row["machine_translation"]
            target_edited = hist["old_edited_translation"]
            target_manual = int(hist["old_is_manually_edited"] if hist["old_is_manually_edited"] is not None else 0)
            t_status = row["translation_status"] if target_final is not None else "pending"

            conn.execute(
                "UPDATE sentences SET edited_translation=?, final_translation=?, is_manually_edited=?, "
                "translation_status=?, revision=revision+1, updated_at=? WHERE sentence_id=?",
                (target_edited, target_final, target_manual, t_status, now, sentence_id),
            )
            conn.execute("UPDATE edit_history SET undone=1 WHERE id=?", (hist["id"],))
            conn.execute(
                "INSERT INTO edit_history(id, sentence_id, document_id, source, old_text, new_text, "
                "old_final_translation, new_final_translation, old_edited_translation, new_edited_translation, "
                "old_is_manually_edited, new_is_manually_edited, old_machine_translation, new_machine_translation, note, undone, created_at) "
                "VALUES (?, ?, ?, 'undo_audit', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '撤销上次修改', 1, ?)",
                (
                    new_id(), sentence_id, row["document_id"], row["final_translation"], target_final,
                    row["final_translation"], target_final, row["edited_translation"], target_edited,
                    row["is_manually_edited"], target_manual, row["machine_translation"], row["machine_translation"],
                    now,
                ),
            )
            updated = dict(conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone())
            self._finalize_page_if_ready(conn, row["document_id"], row["page_id"])
            recompute_document_stats(conn, row["document_id"])

        self._emit(
            "sentence.updated",
            {
                "document_id": row["document_id"],
                "page_number": updated["page_number"],
                "sentence_id": sentence_id,
                "sentence": updated,
                "outcome": "undo",
            },
        )
        return updated

    def restore_machine(self, sentence_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            row = conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone()
            if not row:
                raise AppError(404, "句子不存在。", "SENTENCE_NOT_FOUND")
            machine = row["machine_translation"]
            if not machine:
                raise AppError(409, "该句尚无机器译文可恢复，请先点击“重新翻译”。", "NO_MACHINE_TRANSLATION")
            conn.execute(
                "UPDATE sentences SET edited_translation=NULL, final_translation=?, is_manually_edited=0, "
                "translation_status='completed', revision=revision+1, updated_at=? WHERE sentence_id=?",
                (machine, now, sentence_id),
            )
            conn.execute(
                "INSERT INTO edit_history(id, sentence_id, document_id, source, old_text, new_text, "
                "old_final_translation, new_final_translation, old_edited_translation, new_edited_translation, "
                "old_is_manually_edited, new_is_manually_edited, old_machine_translation, new_machine_translation, note, created_at) "
                "VALUES (?, ?, ?, 'restore_machine', ?, ?, ?, ?, ?, NULL, ?, 0, ?, ?, '恢复机器翻译', ?)",
                (
                    new_id(), sentence_id, row["document_id"], row["final_translation"], machine,
                    row["final_translation"], machine, row["edited_translation"],
                    row["is_manually_edited"], machine, machine, now,
                ),
            )
            updated = dict(conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone())
            self._finalize_page_if_ready(conn, row["document_id"], row["page_id"])
            recompute_document_stats(conn, row["document_id"])

        self._emit(
            "sentence.updated",
            {
                "document_id": row["document_id"],
                "page_number": updated["page_number"],
                "sentence_id": sentence_id,
                "sentence": updated,
                "outcome": "restore_machine",
            },
        )
        return updated

    def restore_history_version(self, sentence_id: str, history_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            hist = conn.execute(
                "SELECT * FROM edit_history WHERE id=? AND sentence_id=?", (history_id, sentence_id)
            ).fetchone()
            if not hist:
                raise AppError(404, "指定的历史版本不存在。", "HISTORY_NOT_FOUND")
            target_final = hist["new_final_translation"]
            target_edited = hist["new_edited_translation"]
            target_manual = int(hist["new_is_manually_edited"] or 0)
            if target_final is None and target_edited is not None:
                target_final = target_edited
            conn.execute(
                "UPDATE sentences SET edited_translation=?, final_translation=?, is_manually_edited=?, "
                "revision=revision+1, updated_at=? WHERE sentence_id=?",
                (target_edited, target_final, target_manual, now, sentence_id),
            )
            updated = dict(conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sentence_id,)).fetchone())
            conn.execute(
                "INSERT INTO edit_history(id, sentence_id, document_id, source, old_text, new_text, "
                "old_final_translation, new_final_translation, old_edited_translation, new_edited_translation, "
                "old_is_manually_edited, new_is_manually_edited, old_machine_translation, new_machine_translation, note, created_at) "
                "VALUES (?, ?, ?, 'history_restore', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '恢复历史版本', ?)",
                (
                    new_id(), sentence_id, updated["document_id"], updated["final_translation"], target_final,
                    updated["final_translation"], target_final, updated["edited_translation"], target_edited,
                    updated["is_manually_edited"], target_manual, updated["machine_translation"],
                    updated["machine_translation"], now,
                ),
            )
            self._finalize_page_if_ready(conn, updated["document_id"], updated["page_id"])
            recompute_document_stats(conn, updated["document_id"])

        self._emit(
            "sentence.updated",
            {
                "document_id": updated["document_id"],
                "page_number": updated["page_number"],
                "sentence_id": sentence_id,
                "sentence": updated,
                "outcome": "history_restore",
            },
        )
        return updated

    # ---------- 1:N and N:1 alignment mapping ----------

    def _load_group_with_members(self, conn, group_id: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        g = conn.execute("SELECT * FROM alignment_groups WHERE id=?", (group_id,)).fetchone()
        if not g:
            raise AppError(404, "译文分组不存在或已变更，请刷新页面。", "GROUP_NOT_FOUND")
        gd = dict(g)
        ids = json_loads(gd["source_sentence_ids"], []) or []
        members = []
        for sid in ids:
            s = conn.execute("SELECT * FROM sentences WHERE sentence_id=?", (sid,)).fetchone()
            if s:
                members.append(dict(s))
        return gd, members

    @staticmethod
    def _reindex_groups(conn, doc_id: str, page_number: int) -> None:
        """Normalize group order_index strictly by original sentence order on this page.

        Split parts sharing the same source sentence keep their insertion (part) order via prior
        order_index/rowid tie-breaking. Groups never jump to top after partial reset.
        """
        raw_rows = conn.execute(
            "SELECT id, source_sentence_ids, rowid AS rid FROM alignment_groups WHERE document_id=? AND page_number=? "
            "ORDER BY order_index ASC, rowid ASC",
            (doc_id, page_number),
        ).fetchall()
        all_sids: set[str] = set()
        parsed: list[tuple[str, list[str], int]] = []
        for r in raw_rows:
            gids = json_loads(r["source_sentence_ids"], []) or []
            parsed.append((r["id"], gids, int(r["rid"])))
            all_sids.update(gids)
        s_orders: dict[str, int] = {}
        sid_list = sorted(all_sids)
        for off in range(0, len(sid_list), 400):
            chunk = sid_list[off : off + 400]
            if not chunk:
                continue
            ph = ",".join("?" for _ in chunk)
            for sr in conn.execute(
                f"SELECT sentence_id, order_index FROM sentences WHERE document_id=? AND sentence_id IN ({ph})",
                (doc_id, *chunk),
            ).fetchall():
                s_orders[sr["sentence_id"]] = int(sr["order_index"])

        def sort_key(item):
            idx, (_gid, gids, _rid) = item
            min_order = min((s_orders.get(sid, 10**9) for sid in gids), default=10**9)
            # Tie-break by prior order in sequence (split parts inserted sequentially share same min_order).
            return (min_order, idx)

        ordered = sorted(enumerate(parsed), key=sort_key)
        for new_idx, (_old_pos, (gid, _gids, _rid)) in enumerate(ordered):
            conn.execute("UPDATE alignment_groups SET order_index=? WHERE id=?", (new_idx * 10.0, gid))

    def merge_sentences(self, doc_id: str, sentence_ids: list[str]) -> dict[str, Any]:
        if not sentence_ids or len(sentence_ids) < 2:
            raise AppError(400, "请至少选择两句进行合并。", "MERGE_TOO_FEW")
        with self.db.connect(write=True) as conn:
            self._get_active_doc(conn, doc_id)
            id_set = set(sentence_ids)
            # Closure: include full groups when any member is selected so groups never overlap.
            for _ in range(6):
                g_rows = [
                    dict(r)
                    for r in conn.execute("SELECT * FROM alignment_groups WHERE document_id=?", (doc_id,)).fetchall()
                ]
                expanded = set(id_set)
                affected_groups = []
                for g in g_rows:
                    gids = json_loads(g["source_sentence_ids"], []) or []
                    if any(gid in id_set for gid in gids):
                        affected_groups.append(g)
                        expanded.update(gids)
                if expanded == id_set:
                    break
                id_set = expanded

            s_rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM sentences WHERE document_id=? AND sentence_id IN ({','.join('?' for _ in id_set)}) "
                    "ORDER BY order_index ASC",
                    (doc_id, *sorted(id_set)),
                ).fetchall()
            ]
            if len(s_rows) < 2:
                raise AppError(400, "部分句子不存在，无法合并。", "SENTENCES_NOT_FOUND")
            pages = {s["page_number"] for s in s_rows}
            paras = {s["paragraph_id"] for s in s_rows}
            if len(pages) != 1 or len(paras) != 1:
                raise AppError(400, "为保证排版和对应关系清晰，请仅在同一页的同一段落内合并句子。", "MERGE_DIFFERENT_PARAGRAPH")

            orders = [s["order_index"] for s in s_rows]
            if orders[-1] - orders[0] + 1 != len(orders):
                raise AppError(400, "请选择连续相邻的句子进行合并。", "MERGE_NOT_ADJACENT")

            old_translations: list[str] = []
            for g in affected_groups:
                gids = json_loads(g["source_sentence_ids"], []) or []
                if g.get("custom_translation") is not None:
                    old_translations.append(g["custom_translation"])
                else:
                    members = [s for s in s_rows if s["sentence_id"] in gids]
                    old_translations.append(_join_zh([m["final_translation"] or m["machine_translation"] or "" for m in members]))
            combined = _join_zh(old_translations)
            page_number = next(iter(pages))
            paragraph_id = s_rows[0]["paragraph_id"]
            min_order = min(float(g["order_index"]) for g in affected_groups) if affected_groups else float(s_rows[0]["order_index"] * 10)

            for g in affected_groups:
                conn.execute("DELETE FROM alignment_groups WHERE id=?", (g["id"],))
            new_gid = new_id()
            now = utc_now()
            conn.execute(
                "INSERT INTO alignment_groups(id, document_id, page_number, paragraph_id, source_sentence_ids, custom_translation, order_index, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (new_gid, doc_id, page_number, paragraph_id, json_dumps([s["sentence_id"] for s in s_rows]), combined, min_order, now),
            )
            conn.execute(
                "INSERT INTO alignment_history(id, group_id, document_id, old_text, new_text, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'merge', ?)",
                (new_id(), new_gid, doc_id, " / ".join(old_translations), combined, now),
            )
            self._reindex_groups(conn, doc_id, page_number)

        self._emit("page.alignment_changed", {"document_id": doc_id, "page_number": page_number, "reason": "merge"})
        return {"merged_group_id": new_gid, "page_number": page_number}

    def split_group(self, doc_id: str, group_id: str, parts: list[str]) -> dict[str, Any]:
        cleaned_parts = [(p or "").strip() for p in (parts or [])]
        if len(cleaned_parts) < 2 or any(not p for p in cleaned_parts):
            raise AppError(400, "拆分译文至少需要 2 个非空片段。", "INVALID_SPLIT_PARTS")
        if len(cleaned_parts) > 8:
            raise AppError(400, "单次最多拆分为 8 个片段。", "SPLIT_TOO_MANY")

        with self.db.connect(write=True) as conn:
            self._get_active_doc(conn, doc_id)
            gd, members = self._load_group_with_members(conn, group_id)
            old_text = gd["custom_translation"] if gd["custom_translation"] is not None else _join_zh(
                [m["final_translation"] or "" for m in members]
            )
            ids = [m["sentence_id"] for m in members]
            page_number = gd["page_number"]
            now = utc_now()
            conn.execute("DELETE FROM alignment_groups WHERE id=?", (group_id,))
            new_ids: list[str] = []
            for i, part in enumerate(cleaned_parts):
                gid = new_id()
                new_ids.append(gid)
                conn.execute(
                    "INSERT INTO alignment_groups(id, document_id, page_number, paragraph_id, source_sentence_ids, custom_translation, order_index, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (gid, doc_id, page_number, gd["paragraph_id"], json_dumps(ids), part, float(gd["order_index"]) + i * 0.01, now),
                )
                conn.execute(
                    "INSERT INTO alignment_history(id, group_id, document_id, old_text, new_text, source, created_at) "
                    "VALUES (?, ?, ?, ?, ?, 'split', ?)",
                    (new_id(), gid, doc_id, old_text if i == 0 else "", part, now),
                )
            # Sync per-sentence fields for single-source splits so per-sentence export/history remain coherent.
            if len(ids) == 1:
                combined = _join_zh(cleaned_parts)
                s_row = members[0]
                conn.execute(
                    "UPDATE sentences SET edited_translation=?, final_translation=?, is_manually_edited=1, revision=revision+1, updated_at=? WHERE sentence_id=?",
                    (combined, combined, now, ids[0]),
                )
                self._write_manual_history_conn(conn, s_row, combined, "拆分译文片段")
            self._reindex_groups(conn, doc_id, page_number)

        self._emit("page.alignment_changed", {"document_id": doc_id, "page_number": page_number, "reason": "split"})
        return {"group_ids": new_ids, "page_number": page_number}

    def edit_group_translation(self, group_id: str, text: str) -> dict[str, Any]:
        cleaned = (text or "").strip()
        if not cleaned:
            raise AppError(400, "译文不能为空。", "EMPTY_TRANSLATION")
        with self.db.connect(write=True) as conn:
            gd, members = self._load_group_with_members(conn, group_id)
            old_text = gd["custom_translation"] if gd["custom_translation"] is not None else _join_zh(
                [m["final_translation"] or "" for m in members]
            )
            now = utc_now()
            conn.execute(
                "UPDATE alignment_groups SET custom_translation=?, updated_at=? WHERE id=?",
                (cleaned, now, group_id),
            )
            conn.execute(
                "INSERT INTO alignment_history(id, group_id, document_id, old_text, new_text, source, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'group_edit', ?)",
                (new_id(), group_id, gd["document_id"], old_text, cleaned, now),
            )
            if len(members) == 1:
                s_row = members[0]
                # For split single-source group, sentence-level edited_translation reflects all parts.
                sibling_groups = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM alignment_groups WHERE document_id=? AND page_number=? ORDER BY order_index ASC, rowid ASC",
                        (gd["document_id"], gd["page_number"]),
                    ).fetchall()
                    if ids_match(r["source_sentence_ids"], members[0]["sentence_id"])
                ]
                combined = _join_zh([g["custom_translation"] or "" for g in sibling_groups if g["custom_translation"]])
                if combined:
                    conn.execute(
                        "UPDATE sentences SET edited_translation=?, final_translation=?, is_manually_edited=1, translation_status='completed', revision=revision+1, updated_at=? WHERE sentence_id=?",
                        (combined, combined, now, s_row["sentence_id"]),
                    )
                    self._write_manual_history_conn(conn, s_row, combined, "编辑拆分译文片段")

        self._emit(
            "page.alignment_changed",
            {"document_id": gd["document_id"], "page_number": gd["page_number"], "reason": "group_edit"},
        )
        return {"group_id": group_id, "translation": cleaned}

    def undo_group_edit(self, group_id: str) -> dict[str, Any]:
        with self.db.connect(write=True) as conn:
            g = conn.execute("SELECT * FROM alignment_groups WHERE id=?", (group_id,)).fetchone()
            if not g:
                raise AppError(404, "译文分组不存在，请刷新页面。", "GROUP_NOT_FOUND")
            hist = conn.execute(
                "SELECT * FROM alignment_history WHERE group_id=? AND source IN ('group_edit','split','merge') ORDER BY created_at DESC, rowid DESC LIMIT 1",
                (group_id,),
            ).fetchone()
            if not hist:
                raise AppError(400, "该合并/拆分块没有可撤销的编辑。", "NOTHING_TO_UNDO")
            now = utc_now()
            if hist["old_text"] is not None and hist["old_text"] != "":
                conn.execute(
                    "UPDATE alignment_groups SET custom_translation=?, updated_at=? WHERE id=?",
                    (hist["old_text"], now, group_id),
                )
            conn.execute("DELETE FROM alignment_history WHERE id=?", (hist["id"],))
            doc_id, page_number = g["document_id"], g["page_number"]
        self._emit("page.alignment_changed", {"document_id": doc_id, "page_number": page_number, "reason": "group_undo"})
        return {"ok": True}

    def get_group_history(self, group_id: str) -> dict[str, Any]:
        g = self.db.query_one("SELECT * FROM alignment_groups WHERE id=?", (group_id,))
        if not g:
            raise AppError(404, "译文分组不存在。", "GROUP_NOT_FOUND")
        ids = json_loads(g["source_sentence_ids"], []) or []
        result: dict[str, Any] = {
            "group_id": group_id,
            "sentence_ids": ids,
            "is_group": len(ids) > 1 or len(ids) != len(json_loads(g["source_sentence_ids"], []) or []),
            "alignment_history": self.db.query_all(
                "SELECT * FROM alignment_history WHERE group_id=? ORDER BY created_at DESC, rowid DESC LIMIT 30",
                (group_id,),
            ),
            "sentence_histories": {},
            "machine_translation": None,
        }
        histories = {}
        for sid in ids:
            histories[sid] = self.get_history(sid, limit=30)
        result["sentence_histories"] = histories
        if len(ids) == 1:
            s = self.get_sentence(ids[0])
            result["machine_translation"] = s["machine_translation"]
            result["is_group"] = False
        return result

    def reset_page_alignment(self, doc_id: str, group_id: str | None = None, sentence_ids: list[str] | None = None) -> dict[str, Any]:
        with self.db.connect(write=True) as conn:
            self._get_active_doc(conn, doc_id)
            if group_id:
                g = conn.execute("SELECT * FROM alignment_groups WHERE id=? AND document_id=?", (group_id, doc_id)).fetchone()
                if not g:
                    raise AppError(404, "译文分组不存在。", "GROUP_NOT_FOUND")
                target_ids = set(json_loads(g["source_sentence_ids"], []) or [])
                page_number = g["page_number"]
            elif sentence_ids:
                target_ids = set(sentence_ids)
                row = conn.execute(
                    f"SELECT page_number FROM sentences WHERE document_id=? AND sentence_id=?",
                    (doc_id, next(iter(target_ids))),
                ).fetchone()
                if not row:
                    raise AppError(404, "句子不存在。", "SENTENCE_NOT_FOUND")
                page_number = row["page_number"]
            else:
                raise AppError(400, "请指定要还原的分组或句子。", "MISSING_TARGET")

            now = utc_now()
            # Find groups touching target_ids.
            g_rows = conn.execute(
                "SELECT * FROM alignment_groups WHERE document_id=? AND page_number=?",
                (doc_id, page_number),
            ).fetchall()
            affected = [dict(r) for r in g_rows if set(json_loads(r["source_sentence_ids"], []) or []) & target_ids]
            affected_sids: set[str] = set()
            for g in affected:
                affected_sids.update(json_loads(g["source_sentence_ids"], []) or [])
                conn.execute("DELETE FROM alignment_groups WHERE id=?", (g["id"],))
            s_rows = conn.execute(
                f"SELECT * FROM sentences WHERE document_id=? AND sentence_id IN ({','.join('?' for _ in affected_sids)}) ORDER BY order_index ASC",
                (doc_id, *sorted(affected_sids)),
            ).fetchall()
            for idx, s in enumerate(s_rows):
                conn.execute(
                    "INSERT INTO alignment_groups(id, document_id, page_number, paragraph_id, source_sentence_ids, custom_translation, order_index, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                    (new_id(), doc_id, page_number, s["paragraph_id"], json_dumps([s["sentence_id"]]), float(s["order_index"]) * 10.0, now),
                )
            self._reindex_groups(conn, doc_id, page_number)

        self._emit("page.alignment_changed", {"document_id": doc_id, "page_number": page_number, "reason": "reset_alignment"})
        return {"ok": True, "page_number": page_number}

    @staticmethod
    def _write_manual_history_conn(conn, s_row: dict[str, Any], new_text: str, note: str) -> None:
        now = utc_now()
        conn.execute(
            "INSERT INTO edit_history(id, sentence_id, document_id, source, old_text, new_text, "
            "old_final_translation, new_final_translation, old_edited_translation, new_edited_translation, "
            "old_is_manually_edited, new_is_manually_edited, old_machine_translation, new_machine_translation, note, created_at) "
            "VALUES (?, ?, ?, 'manual', ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
            (
                new_id(), s_row["sentence_id"], s_row["document_id"], s_row["final_translation"], new_text,
                s_row["final_translation"], new_text, s_row["edited_translation"], new_text,
                s_row["is_manually_edited"], s_row["machine_translation"], s_row["machine_translation"], note, now,
            ),
        )

    def list_page_summaries(self, doc_id: str) -> list[dict[str, Any]]:
        self._get_active_doc_or_raise(doc_id)
        return self.db.query_all(
            "SELECT page_number, page_id, status, sentence_count, completed_sentences, error_message, width, height "
            "FROM pages WHERE document_id=? ORDER BY page_number ASC",
            (doc_id,),
        )

    # ---------- Search, TOC, reading position ----------

    def search_document(self, doc_id: str, query: str, limit: int = 60) -> dict[str, Any]:
        q = (query or "").strip()
        if not q:
            return {"query": q, "items": [], "truncated": False}
        if len(q) > 120:
            raise AppError(400, "搜索关键词不能超过 120 个字符。", "QUERY_TOO_LONG")
        limit = max(1, min(limit, 200))
        self._get_active_doc_or_raise(doc_id)
        pattern = f"%{escape_like(q)}%"
        rows = self.db.query_all(
            "SELECT s.sentence_id, s.page_number, s.order_index, s.source_text, s.final_translation, "
            "s.translation_status FROM sentences s JOIN documents d ON d.id=s.document_id "
            "WHERE s.document_id=? AND d.deleted_at IS NULL AND (s.source_text LIKE ? ESCAPE '\\' "
            "OR COALESCE(s.final_translation,'') LIKE ? ESCAPE '\\') ORDER BY s.order_index ASC LIMIT ?",
            (doc_id, pattern, pattern, limit + 1),
        )
        truncated = len(rows) > limit
        rows = rows[:limit]
        items = []
        low_q = q.lower()
        for r in rows:
            src = r["source_text"]
            zh = r["final_translation"] or ""
            in_src = low_q in src.lower()
            in_zh = low_q in zh.lower()
            basis = src if in_src else zh
            pos = basis.lower().find(low_q)
            if pos < 0:
                pos = 0
            start = max(0, pos - 55)
            end = min(len(basis), pos + len(q) + 75)
            snippet = ("…" if start > 0 else "") + basis[start:end] + ("…" if end < len(basis) else "")
            items.append(
                {
                    "sentence_id": r["sentence_id"],
                    "page_number": r["page_number"],
                    "snippet": snippet,
                    "matched_in": "both" if in_src and in_zh else ("source" if in_src else "translation"),
                    "translation_status": r["translation_status"],
                }
            )
        return {"query": q, "items": items, "truncated": truncated}

    def _get_active_doc_or_raise(self, doc_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM documents WHERE id=? AND deleted_at IS NULL", (doc_id,))
        if not row:
            raise AppError(404, "文献不存在或已移入回收站。", "DOCUMENT_NOT_FOUND")
        return row

    def save_reading_position(
        self,
        doc_id: str,
        page_number: int,
        scroll_ratio: float = 0.0,
        client_session_id: str = "",
        duration_delta: int = 0,
    ) -> dict[str, Any]:
        doc = self._get_active_doc_or_raise(doc_id)
        page_count = max(1, int(doc["page_count"] or 1))
        page_number = max(1, min(int(page_number), page_count))
        scroll_ratio = max(0.0, min(float(scroll_ratio), 1.0))
        now = utc_now()
        delta = max(0, min(int(duration_delta or 0), 120))
        sid = (client_session_id or "default")[:80]
        with self.db.connect(write=True) as conn:
            conn.execute(
                "UPDATE documents SET last_page=?, scroll_ratio=?, last_read_at=?, updated_at=? WHERE id=?",
                (page_number, scroll_ratio, now, now, doc_id),
            )
            existing = conn.execute(
                "SELECT id, last_active_at FROM reading_sessions WHERE document_id=? AND client_session_id=?",
                (doc_id, sid),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE reading_sessions SET page_number=?, last_active_at=?, duration_seconds=duration_seconds+? WHERE id=?",
                    (page_number, now, delta, existing["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO reading_sessions(id, document_id, client_session_id, page_number, started_at, last_active_at, duration_seconds) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (new_id(), doc_id, sid, page_number, now, now, delta),
                )
        return {"last_page": page_number, "scroll_ratio": scroll_ratio, "last_read_at": now}


def ids_match(source_ids_json: str, target_id: str) -> bool:
    return target_id in (json_loads(source_ids_json, []) or [])
