from __future__ import annotations

import hashlib
import threading
import statistics
from collections import OrderedDict
import os
import re
import shutil
from pathlib import Path
from typing import Any

import pymupdf
from fastapi import UploadFile

from ..config import AppConfig, AppPaths
from ..db import Database
from ..utils import AppError, ensure_within, json_dumps, json_loads, new_id, sanitize_filename, utc_now

_IMAGE_RENDER_SEMAPHORE = threading.BoundedSemaphore(2)
_PAGE_BBOX_SEMAPHORE = threading.BoundedSemaphore(3)

SORTABLE_COLUMNS = {
    "name": "title COLLATE NOCASE",
    "created_at": "created_at",
    "last_read_at": "COALESCE(last_read_at, '')",
    "progress": "(CAST(completed_pages AS REAL) / MAX(page_count, 1))",
}


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def recompute_document_stats(conn, doc_id: str) -> dict[str, Any]:
    doc = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if doc is None:
        return {}
    page_counts = conn.execute(
        "SELECT "
        "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed_pages, "
        "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed_pages, "
        "SUM(CASE WHEN status IN ('pending','translating') THEN 1 ELSE 0 END) AS pending_pages "
        "FROM pages WHERE document_id = ?",
        (doc_id,),
    ).fetchone()
    sent_counts = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN final_translation IS NOT NULL AND translation_status IN ('completed','preserved') THEN 1 ELSE 0 END) AS done, "
        "SUM(CASE WHEN is_manually_edited=1 THEN 1 ELSE 0 END) AS manual "
        "FROM sentences WHERE document_id = ?",
        (doc_id,),
    ).fetchone()

    completed_pages = int(page_counts["completed_pages"] or 0)
    failed_pages = int(page_counts["failed_pages"] or 0)
    pending_pages = int(page_counts["pending_pages"] or 0)
    total_sentences = int(sent_counts["total"] or 0)
    done_sentences = int(sent_counts["done"] or 0)
    manual_count = int(sent_counts["manual"] or 0)
    page_count = int(doc["page_count"] or 0)

    # Update per-page completed sentence counters.
    conn.execute(
        "UPDATE pages SET "
        "completed_sentences = (SELECT COUNT(*) FROM sentences s WHERE s.page_id = pages.page_id "
        "AND s.translation_status IN ('completed','preserved') AND s.final_translation IS NOT NULL) "
        "WHERE document_id = ?",
        (doc_id,),
    )

    parse_status = doc["parse_status"]
    deleted_at = doc["deleted_at"]
    active_task = conn.execute(
        "SELECT status, pause_reason FROM translation_tasks WHERE document_id = ? "
        "AND status IN ('queued','running','paused') LIMIT 1",
        (doc_id,),
    ).fetchone()

    # Sentence-level completion coverage (NOT page coverage): completed + preserved (formula/reference/
    # label) sentences with non-null final_translation over total sentences.
    confirmed = bool(doc["completion_confirmed"]) if "completion_confirmed" in doc.keys() else False
    coverage_ratio = (done_sentences / total_sentences) if total_sentences > 0 else (1.0 if (page_count > 0 and completed_pages == page_count) else 0.0)

    if deleted_at is not None:
        status = doc["status"]
    elif parse_status in ("pending", "parsing"):
        status = "not_started"
    elif parse_status == "failed":
        status = "failed"
    elif active_task is not None:
        if active_task["status"] == "paused":
            status = "paused"
        else:
            status = "translating"
    else:
        # Translation pass finished (no active queued/running/paused task). Rules:
        # - >= 98% or 90%-98%: 'completed' (用户不看到部分失败提示；90-98% 原因写入高级日志)。
        # - < 90% and not user-confirmed: DB stores 'failed', API exposes 'needs_review' ('待确认').
        # - User explicitly confirmed: always 'completed'.
        if confirmed:
            status = "completed"
        elif total_sentences == 0:
            if page_count > 0 and completed_pages == page_count:
                status = "completed"
            elif failed_pages > 0:
                status = "failed"  # exposed as needs_review ('待确认')
            else:
                status = "not_started"
        elif coverage_ratio >= 0.90:
            status = "completed"
        elif done_sentences == 0 and failed_pages == 0 and completed_pages == 0:
            status = "not_started"
        else:
            status = "failed"

    conn.execute(
        "UPDATE documents SET status=?, completed_pages=?, failed_pages=?, total_sentences=?, "
        "translated_sentences=?, updated_at=? WHERE id=?",
        (status, completed_pages, failed_pages, total_sentences, done_sentences, utc_now(), doc_id),
    )
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    return dict(row) if row else {}


def ensure_queued_task(conn, doc_id: str) -> str | None:
    doc = conn.execute(
        "SELECT id, deleted_at, parse_status, page_count FROM documents WHERE id = ?", (doc_id,)
    ).fetchone()
    if not doc or doc["deleted_at"] is not None or doc["parse_status"] != "ready":
        return None
    existing = conn.execute(
        "SELECT id, status FROM translation_tasks WHERE document_id=? AND status IN ('queued','running','paused')",
        (doc_id,),
    ).fetchone()
    now = utc_now()
    if existing:
        if existing["status"] == "paused":
            # Reset failed sentences only if resume explicitly calls retry; plain resume keeps failed
            # unless user requested retry. For queue resume after pause, pending pages suffice.
            conn.execute(
                "UPDATE translation_tasks SET status='queued', pause_reason=NULL, last_error=NULL, updated_at=? WHERE id=?",
                (now, existing["id"]),
            )
            conn.execute(
                "UPDATE documents SET status='translating', updated_at=? WHERE id=?", (now, doc_id)
            )
        return existing["id"]
    task_id = new_id()
    total_pages = int(doc["page_count"] or 0)
    conn.execute(
        "INSERT INTO translation_tasks(id, document_id, status, total_pages, created_at, updated_at) "
        "VALUES (?, ?, 'queued', ?, ?, ?)",
        (task_id, doc_id, total_pages, now, now),
    )
    conn.execute(
        "UPDATE documents SET status='translating', updated_at=? WHERE id=?", (now, doc_id)
    )
    return task_id


def serialize_document(row: dict[str, Any]) -> dict[str, Any]:
    page_count = int(row.get("page_count") or 0)
    completed_pages = int(row.get("completed_pages") or 0)
    progress = round((completed_pages / page_count) * 100, 1) if page_count else 0.0
    toc = json_loads(row.get("toc_json"), []) or []
    data = {k: v for k, v in row.items() if k not in ("file_path", "toc_json")}

    total_s = int(row.get("total_sentences") or 0)
    done_s = int(row.get("translated_sentences") or 0)
    confirmed = bool(row.get("completion_confirmed") or 0)
    coverage_ratio = (done_s / total_s) if total_s > 0 else (1.0 if row.get("status") == "completed" else 0.0)

    # Normalize exposed document status so UI never shows partial-failure alerts:
    # 'completed' when confirmed or coverage >= 90%; 'needs_review' ('待确认') for unconfirmed <90%.
    st = row.get("status")
    if not row.get("deleted_at") and row.get("parse_status") == "ready":
        if st == "failed":
            data["status"] = "completed" if (confirmed or coverage_ratio >= 0.90) else "needs_review"
        elif st == "completed" and not confirmed and total_s > 0 and coverage_ratio < 0.90:
            # Stale legacy row not yet recomputed: obey current coverage rule on read as well.
            data["status"] = "needs_review"

    data["sentence_coverage"] = round(coverage_ratio * 100.0, 2)
    data["completion_confirmed"] = 1 if confirmed else 0
    data["progress"] = progress
    data["toc"] = toc
    data["file_exists"] = row.get("file_exists_hint", None)
    return data


class DocumentService:
    def __init__(self, db: Database, paths: AppPaths, config: AppConfig, broker=None):
        self.db = db
        self.paths = paths
        self.config = config
        self.broker = broker
        self.on_jobs_changed = None
        self._sentence_bbox_cache: OrderedDict = OrderedDict()

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    def rebind_paths(self, new_paths: AppPaths) -> None:
        self.paths = new_paths

    def pdf_path_for(self, row: dict[str, Any] | str) -> Path:
        filename = row["file_path"] if isinstance(row, dict) else str(row)
        # Always resolve stored filename inside current PDF directory (migration-safe).
        safe_name = Path(filename).name
        return ensure_within(self.paths.pdf_dir / safe_name, self.paths.pdf_dir)

    def get_row(self, doc_id: str, include_deleted: bool = True) -> dict[str, Any]:
        sql = "SELECT d.*, f.name AS folder_name FROM documents d LEFT JOIN folders f ON f.id=d.folder_id WHERE d.id=?"
        params: tuple = (doc_id,)
        if not include_deleted:
            sql += " AND d.deleted_at IS NULL"
        row = self.db.query_one(sql, params)
        if not row:
            raise AppError(404, "文献不存在。", "DOCUMENT_NOT_FOUND")
        row["file_exists"] = self.pdf_path_for(row).is_file()
        return row

    def confirm_completion(self, doc_id: str, confirmed: bool = True) -> dict[str, Any]:
        """User explicitly confirms an incomplete (<90% coverage) document as completed (or undoes it)."""
        self.get_row(doc_id, include_deleted=False)
        now = utc_now()
        with self.db.connect(write=True) as conn:
            conn.execute(
                "UPDATE documents SET completion_confirmed=?, updated_at=? WHERE id=?",
                (1 if confirmed else 0, now, doc_id),
            )
            recompute_document_stats(conn, doc_id)
            row = conn.execute(
                "SELECT d.*, f.name AS folder_name FROM documents d "
                "LEFT JOIN folders f ON f.id=d.folder_id WHERE d.id=?",
                (doc_id,),
            ).fetchone()
        s = serialize_document(dict(row))
        s["file_exists"] = self.pdf_path_for(dict(row)).is_file()
        self._emit("document.updated", {"document_id": doc_id, "document": s, "reason": "completion_confirmed"})
        self._emit("library.changed", {"reason": "completion_confirmed"})
        return s

    # ---------- Folders ----------

    def list_folders(self) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT f.*, "
            "(SELECT COUNT(*) FROM documents d WHERE d.folder_id=f.id AND d.deleted_at IS NULL) AS document_count "
            "FROM folders f ORDER BY f.sort_order ASC, f.created_at ASC"
        )
        return rows

    def library_summary(self) -> dict[str, Any]:
        row = self.db.query_one(
            "SELECT "
            "SUM(CASE WHEN deleted_at IS NULL THEN 1 ELSE 0 END) AS all_count, "
            "SUM(CASE WHEN deleted_at IS NULL AND last_read_at IS NOT NULL THEN 1 ELSE 0 END) AS recent_count, "
            "SUM(CASE WHEN deleted_at IS NULL AND folder_id IS NULL THEN 1 ELSE 0 END) AS uncategorized_count, "
            "SUM(CASE WHEN deleted_at IS NOT NULL THEN 1 ELSE 0 END) AS trash_count "
            "FROM documents"
        ) or {}
        return {
            "all": int(row.get("all_count") or 0),
            "recent": int(row.get("recent_count") or 0),
            "uncategorized": int(row.get("uncategorized_count") or 0),
            "trash": int(row.get("trash_count") or 0),
            "folders": self.list_folders(),
        }

    @staticmethod
    def _validate_folder_name(name: str) -> str:
        cleaned = re.sub(r"\s+", " ", (name or "").strip())
        if not cleaned:
            raise AppError(400, "文件夹名称不能为空。", "EMPTY_FOLDER_NAME")
        if len(cleaned) > 80:
            raise AppError(400, "文件夹名称不能超过 80 个字符。", "FOLDER_NAME_TOO_LONG")
        if any(ord(ch) < 32 for ch in cleaned):
            raise AppError(400, "文件夹名称不能包含控制字符。", "INVALID_FOLDER_NAME")
        return cleaned

    def create_folder(self, name: str) -> dict[str, Any]:
        cleaned = self._validate_folder_name(name)
        now = utc_now()
        try:
            with self.db.connect(write=True) as conn:
                max_order = conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM folders").fetchone()["m"]
                fid = new_id()
                conn.execute(
                    "INSERT INTO folders(id, name, sort_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (fid, cleaned, int(max_order) + 10, now, now),
                )
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise AppError(409, f"文件夹“{cleaned}”已存在，请换一个名称。", "DUPLICATE_FOLDER_NAME") from exc
            raise
        self._emit("folders.changed", {"action": "created", "folder_id": fid})
        return self.db.query_one("SELECT * FROM folders WHERE id=?", (fid,)) or {}

    def update_folder(self, folder_id: str, name: str | None = None) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM folders WHERE id=?", (folder_id,))
        if not row:
            raise AppError(404, "文件夹不存在。", "FOLDER_NOT_FOUND")
        cleaned = self._validate_folder_name(name) if name is not None else row["name"]
        try:
            with self.db.connect(write=True) as conn:
                conn.execute(
                    "UPDATE folders SET name=?, updated_at=? WHERE id=?",
                    (cleaned, utc_now(), folder_id),
                )
        except Exception as exc:
            if "UNIQUE" in str(exc).upper():
                raise AppError(409, f"文件夹“{cleaned}”已存在，请换一个名称。", "DUPLICATE_FOLDER_NAME") from exc
            raise
        self._emit("folders.changed", {"action": "renamed", "folder_id": folder_id})
        return self.db.query_one("SELECT * FROM folders WHERE id=?", (folder_id,)) or {}

    def reorder_folders(self, ordered_ids: list[str]) -> list[dict[str, Any]]:
        all_folders = self.list_folders()
        all_ids = {f["id"] for f in all_folders}
        if len(ordered_ids) != len(set(ordered_ids)) or set(ordered_ids) != all_ids:
            raise AppError(400, "排序列表必须包含全部文件夹且不重复。", "INVALID_FOLDER_ORDER")
        now = utc_now()
        with self.db.connect(write=True) as conn:
            for idx, fid in enumerate(ordered_ids):
                conn.execute(
                    "UPDATE folders SET sort_order=?, updated_at=? WHERE id=?",
                    (idx * 10, now, fid),
                )
        self._emit("folders.changed", {"action": "reordered"})
        return self.list_folders()

    def delete_folder(self, folder_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM folders WHERE id=?", (folder_id,))
        if not row:
            raise AppError(404, "文件夹不存在。", "FOLDER_NOT_FOUND")
        now = utc_now()
        with self.db.connect(write=True) as conn:
            affected = conn.execute(
                "SELECT COUNT(*) AS c FROM documents WHERE folder_id=? AND deleted_at IS NULL",
                (folder_id,),
            ).fetchone()["c"]
            # Explicit NULL also documents intent; FK ON DELETE SET NULL guarantees it too.
            conn.execute("UPDATE documents SET folder_id=NULL, updated_at=? WHERE folder_id=?", (now, folder_id))
            conn.execute("DELETE FROM folders WHERE id=?", (folder_id,))
        self._emit("folders.changed", {"action": "deleted", "folder_id": folder_id})
        self._emit("library.changed", {"reason": "folder_deleted"})
        return {"deleted": True, "folder_name": row["name"], "moved_to_uncategorized": int(affected or 0)}

    # ---------- Documents query ----------

    def list_documents(
        self,
        view: str = "all",
        folder_id: str | None = None,
        search: str = "",
        sort_by: str = "created_at",
        sort_order: str = "desc",
        status_filter: str = "all",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        clauses: list[str] = []
        params: list[Any] = []

        if view == "trash":
            clauses.append("d.deleted_at IS NOT NULL")
            sort_by_default = "last_read_at"
        else:
            clauses.append("d.deleted_at IS NULL")
            sort_by_default = "last_read_at" if view == "recent" else sort_by

        if view == "folder":
            if not folder_id:
                raise AppError(400, "按文件夹查看时需要 folder_id。", "FOLDER_ID_REQUIRED")
            clauses.append("d.folder_id = ?")
            params.append(folder_id)
        elif view == "uncategorized" and view != "trash":
            clauses.append("d.folder_id IS NULL")
        elif view == "recent" and view != "trash":
            clauses.append("d.last_read_at IS NOT NULL")

        if search and search.strip():
            q = f"%{escape_like(search.strip())}%"
            clauses.append(
                "(d.title LIKE ? ESCAPE '\\' OR d.original_filename LIKE ? ESCAPE '\\' "
                "OR d.authors LIKE ? ESCAPE '\\' OR d.notes LIKE ? ESCAPE '\\' OR d.doi LIKE ? ESCAPE '\\')"
            )
            params.extend([q, q, q, q, q])

        status_map = {
            "not_started": "(d.status = 'not_started' AND d.parse_status = 'ready')",
            "parsing": "d.parse_status IN ('pending','parsing')",
            "translating": "d.status = 'translating'",
            "paused": "d.status = 'paused'",
            "completed": "(d.parse_status = 'ready' AND (d.status = 'completed' OR (d.status = 'failed' AND (COALESCE(d.completion_confirmed,0) = 1 OR (d.total_sentences > 0 AND d.translated_sentences * 1.0 / d.total_sentences >= 0.90)))))",
            "needs_review": "(d.parse_status = 'ready' AND d.status = 'failed' AND COALESCE(d.completion_confirmed,0) = 0 AND (d.total_sentences = 0 OR d.translated_sentences * 1.0 / d.total_sentences < 0.90))",
            "failed": "(d.parse_status = 'ready' AND d.status = 'failed' AND COALESCE(d.completion_confirmed,0) = 0 AND (d.total_sentences = 0 OR d.translated_sentences * 1.0 / d.total_sentences < 0.90))",
        }
        if status_filter in status_map:
            clauses.append(status_map[status_filter])

        where_sql = " AND ".join(clauses) if clauses else "1=1"
        col = SORTABLE_COLUMNS.get(sort_by_default, "created_at")
        direction = "ASC" if str(sort_order).lower() == "asc" else "DESC"
        order_sql = f"{col} {direction}, d.created_at DESC"

        total_row = self.db.query_one(
            f"SELECT COUNT(*) AS c FROM documents d WHERE {where_sql}", tuple(params)
        )
        total = int(total_row["c"] if total_row else 0)
        rows = self.db.query_all(
            f"SELECT d.*, f.name AS folder_name FROM documents d LEFT JOIN folders f ON f.id=d.folder_id "
            f"WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            tuple(params + [limit, offset]),
        )
        ids = [r["id"] for r in rows]
        active_map: dict[str, dict[str, Any]] = {}
        if ids:
            placeholders = ",".join("?" for _ in ids)
            for t in self.db.query_all(
                f"SELECT document_id, id, status, pause_reason, last_error FROM translation_tasks "
                f"WHERE status IN ('queued','running','paused') AND document_id IN ({placeholders})",
                tuple(ids),
            ):
                active_map[t["document_id"]] = t
        items = []
        for r in rows:
            r["file_exists"] = self.pdf_path_for(r).is_file()
            s = serialize_document(r)
            s["active_task"] = active_map.get(r["id"])
            items.append(s)
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    def get_details(self, doc_id: str) -> dict[str, Any]:
        row = self.get_row(doc_id)
        doc = serialize_document(row)
        doc["file_path_display"] = str(self.pdf_path_for(row))
        doc["file_exists"] = self.pdf_path_for(row).is_file()
        sessions = self.db.query_all(
            "SELECT * FROM reading_sessions WHERE document_id=? ORDER BY last_active_at DESC LIMIT 20",
            (doc_id,),
        )
        tasks = self.db.query_all(
            "SELECT id, status, pause_reason, current_page, completed_pages, failed_pages, total_pages, "
            "last_error, created_at, started_at, finished_at FROM translation_tasks "
            "WHERE document_id=? ORDER BY created_at DESC LIMIT 5",
            (doc_id,),
        )
        edited_count = self.db.query_one(
            "SELECT COUNT(*) AS c FROM sentences WHERE document_id=? AND is_manually_edited=1", (doc_id,)
        )["c"]
        doc["manual_edited_count"] = int(edited_count or 0)
        doc["reading_sessions"] = sessions
        doc["recent_tasks"] = tasks
        doc["active_task"] = next(
            (t for t in tasks if t["status"] in ("queued", "running", "paused")), None
        )
        return doc

    def update_document(self, doc_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        row = self.get_row(doc_id)
        fields: list[str] = []
        params: list[Any] = []

        if "title" in patch:
            title = (patch.get("title") or "").strip()
            if not title:
                raise AppError(400, "文献标题不能为空。", "EMPTY_DOCUMENT_TITLE")
            if len(title) > 300:
                raise AppError(400, "文献标题不能超过 300 个字符。", "TITLE_TOO_LONG")
            fields.extend(["title=?", "title_manually_set=1"])
            params.append(title)
        if "notes" in patch:
            notes = str(patch.get("notes") or "")
            if len(notes) > 20000:
                raise AppError(400, "备注不能超过 20000 个字符。", "NOTES_TOO_LONG")
            fields.append("notes=?")
            params.append(notes)
        if "authors" in patch:
            fields.append("authors=?")
            params.append(str(patch.get("authors") or "")[:500])
        if "doi" in patch:
            fields.append("doi=?")
            params.append(str(patch.get("doi") or "")[:200])
        if "folder_id" in patch:
            folder_id = patch.get("folder_id") or None
            if folder_id is not None:
                f = self.db.query_one("SELECT id FROM folders WHERE id=?", (folder_id,))
                if not f:
                    raise AppError(404, "目标文件夹不存在。", "FOLDER_NOT_FOUND")
            fields.append("folder_id=?")
            params.append(folder_id)

        if fields:
            fields.append("updated_at=?")
            params.extend([utc_now(), doc_id])
            with self.db.connect(write=True) as conn:
                conn.execute(f"UPDATE documents SET {', '.join(fields)} WHERE id=?", tuple(params))
        updated = self.get_details(doc_id) if not row["deleted_at"] else serialize_document(self.get_row(doc_id))
        self._emit("document.updated", {"document_id": doc_id, "document": updated, "reason": "metadata"})
        return updated

    # ---------- Trash & permanent deletion & batch ----------

    def _validate_folder_target(self, conn, folder_id: str | None) -> None:
        if folder_id is not None:
            row = conn.execute("SELECT id FROM folders WHERE id=?", (folder_id,)).fetchone()
            if not row:
                raise AppError(404, "目标文件夹不存在，批量操作已取消。", "FOLDER_NOT_FOUND")

    def batch_action(
        self,
        action: str,
        document_ids: list[str],
        folder_id: str | None = None,
    ) -> dict[str, Any]:
        ids = list(dict.fromkeys(document_ids or []))
        if not ids:
            raise AppError(400, "请先选择要操作的文献。", "NO_DOCUMENTS_SELECTED")
        if len(ids) > 500:
            raise AppError(400, "单次批量操作最多处理 500 篇文献。", "BATCH_TOO_LARGE")
        if action not in (
            "move",
            "uncategorize",
            "trash",
            "restore",
            "delete_permanently",
            "retry",
            "pause",
            "resume",
        ):
            raise AppError(400, f"不支持的批量操作：{action}", "INVALID_BATCH_ACTION")

        now = utc_now()
        skipped: list[dict[str, str]] = []
        changed: list[str] = []

        if action in ("move", "uncategorize", "trash", "restore", "delete_permanently"):
            target_folder = folder_id if action == "move" else None
            if action == "move" and not target_folder:
                raise AppError(400, "请选择要移动到的目标文件夹。", "FOLDER_ID_REQUIRED")

            with self.db.connect(write=True) as conn:
                self._validate_folder_target(conn, target_folder)
                for did in ids:
                    row = conn.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
                    if not row:
                        skipped.append({"id": did, "reason": "文献不存在"})
                        continue
                    if action == "move":
                        if row["deleted_at"] is not None:
                            skipped.append({"id": did, "reason": "回收站中的文献需先恢复"})
                            continue
                        # Only folder_id changes; tasks, pages, sentences and files untouched.
                        conn.execute(
                            "UPDATE documents SET folder_id=?, updated_at=? WHERE id=?",
                            (target_folder, now, did),
                        )
                    elif action == "uncategorize":
                        if row["deleted_at"] is not None:
                            skipped.append({"id": did, "reason": "回收站中的文献"})
                            continue
                        conn.execute(
                            "UPDATE documents SET folder_id=NULL, updated_at=? WHERE id=?", (now, did)
                        )
                    elif action == "trash":
                        if row["deleted_at"] is not None:
                            skipped.append({"id": did, "reason": "已在回收站"})
                            continue
                        conn.execute(
                            "UPDATE documents SET deleted_at=?, pre_trash_status=?, updated_at=? WHERE id=?",
                            (now, row["status"], now, did),
                        )
                        conn.execute(
                            "UPDATE translation_tasks SET status='cancelled', finished_at=?, updated_at=? "
                            "WHERE document_id=? AND status IN ('queued','running','paused')",
                            (now, now, did),
                        )
                        conn.execute(
                            "UPDATE parse_jobs SET status='cancelled', finished_at=?, updated_at=? "
                            "WHERE document_id=? AND status IN ('queued','running')",
                            (now, now, did),
                        )
                    elif action == "restore":
                        if row["deleted_at"] is None:
                            skipped.append({"id": did, "reason": "文献不在回收站"})
                            continue
                        conn.execute(
                            "UPDATE documents SET deleted_at=NULL, status=?, updated_at=? WHERE id=?",
                            ("not_started" if row["parse_status"] != "ready" else "paused", now, did),
                        )
                        if row["parse_status"] == "ready":
                            ensure_queued_task(conn, did)
                        recompute_document_stats(conn, did)
                    elif action == "delete_permanently":
                        conn.execute("DELETE FROM documents WHERE id=?", (did,))
                    changed.append(did)

            if action == "delete_permanently":
                self._remove_files_for_ids(changed)

        else:
            # Task control actions delegated via simple SQL state transitions.
            with self.db.connect(write=True) as conn:
                for did in ids:
                    row = conn.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
                    if not row or row["deleted_at"] is not None:
                        skipped.append({"id": did, "reason": "文献不存在或在回收站"})
                        continue
                    if row["parse_status"] != "ready":
                        skipped.append({"id": did, "reason": "文献尚未完成解析"})
                        continue
                    if action in ("retry", "resume"):
                        if action == "retry":
                            # Reset failed pages/sentences to pending, never touch manual edits.
                            conn.execute(
                                "UPDATE pages SET status='pending', error_message=NULL, completed_at=NULL, updated_at=? "
                                "WHERE document_id=? AND status='failed' AND sentence_count > 0",
                                (now, did),
                            )
                            conn.execute(
                                "UPDATE sentences SET translation_status='pending', retry_count=retry_count+1, updated_at=? "
                                "WHERE document_id=? AND translation_status='failed' AND is_manually_edited=0",
                                (now, did),
                            )
                        ensure_queued_task(conn, did)
                        recompute_document_stats(conn, did)
                        changed.append(did)
                    elif action == "pause":
                        conn.execute(
                            "UPDATE translation_tasks SET status='paused', pause_reason='user', updated_at=? "
                            "WHERE document_id=? AND status IN ('queued','running')",
                            (now, did),
                        )
                        recompute_document_stats(conn, did)
                        changed.append(did)

        if self.on_jobs_changed is not None and action in ("trash", "restore", "retry", "pause", "resume"):
            self.on_jobs_changed()
        self._emit("library.changed", {"reason": action, "document_ids": changed})
        for did in changed:
            self._emit("document.updated", {"document_id": did, "reason": action})
        return {"action": action, "changed_ids": changed, "skipped": skipped}

    def _remove_files_for_ids(self, ids: list[str]) -> list[str]:
        warnings: list[str] = []
        for did in ids:
            try:
                pdf_file = ensure_within(self.paths.pdf_dir / f"{did}.pdf", self.paths.pdf_dir)
                pdf_file.unlink(missing_ok=True)
            except OSError as exc:
                warnings.append(f"PDF 文件清理失败：{exc}")
            export_dir = self.paths.exports_dir / did
            if export_dir.exists():
                try:
                    shutil.rmtree(export_dir)
                except OSError:
                    warnings.append("部分导出临时文件未能清理，可在数据管理中清理缓存。")
        return warnings

    def render_page_image(self, doc_id: str, page_number: int, dpi: int = 135) -> tuple[Path, str]:
        """Render original PDF page to JPEG disk cache; returns (path, etag)."""
        row = self.get_row(doc_id, include_deleted=False)
        page_count = max(0, int(row["page_count"] or 0))
        if page_number < 1 or page_number > page_count:
            raise AppError(404, f"页码超出范围（1–{page_count}）。", "PAGE_OUT_OF_RANGE")
        if not self.pdf_path_for(row).is_file():
            raise AppError(404, "原始 PDF 文件不存在，无法渲染页面。", "PDF_FILE_MISSING")

        dpi = max(72, min(int(dpi or 135), 320))
        sha8 = (row.get("sha256") or "nohash")[:12]
        cache_dir = self.paths.root / "cache" / "pages"
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / f"{doc_id}-{sha8}-{page_number}-{dpi}.jpg"
        etag = f'"{doc_id[:12]}-{sha8}-{page_number}-{dpi}"'

        if target.is_file() and target.stat().st_size > 100:
            return target, etag

        pdf_path = self.pdf_path_for(row)
        with _IMAGE_RENDER_SEMAPHORE:
            if target.is_file() and target.stat().st_size > 100:
                return target, etag
            tmp = cache_dir / f".render-{new_id()[:8]}.tmp.jpg"
            try:
                with pymupdf.open(str(pdf_path)) as pdf:
                    if pdf.needs_pass and not pdf.authenticate(""):
                        raise AppError(422, "PDF 已加密无法渲染页面。", "PDF_ENCRYPTED")
                    page = pdf.load_page(page_number - 1)
                    pix = page.get_pixmap(dpi=dpi, alpha=False)
                    data = pix.tobytes("jpeg", jpg_quality=85)
                with open(tmp, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, target)
            except AppError:
                raise
            except Exception as exc:
                raise AppError(500, f"PDF 页面渲染失败：{str(exc)[:100]}", "PAGE_RENDER_FAILED") from exc
            finally:
                tmp.unlink(missing_ok=True)
        return target, etag

    @staticmethod
    def _top_stream_spans(s_comp: str, b_stream: str, max_cands: int = 8) -> list[tuple[int, int]]:
        """Return up to max_cands non-overlapping candidate [lp,rp) spans of s_comp inside b_stream."""
        if not s_comp or not b_stream:
            return []
        found: list[tuple[int, int]] = []

        def overlaps_existing(ls: int, rs: int) -> bool:
            for a, b in found:
                if not (rs <= a or ls >= b):
                    return True
            return False

        # Try full exact matches at all positions first.
        pos = b_stream.find(s_comp)
        while pos != -1 and len(found) < max_cands:
            if not overlaps_existing(pos, pos + len(s_comp)):
                found.append((pos, pos + len(s_comp)))
            pos = b_stream.find(s_comp, pos + max(1, len(s_comp) // 2))
        if len(found) >= max_cands or (found and found[0][1] - found[0][0] == len(s_comp)):
            return found

        n = len(s_comp)
        step = max(15, n // 16)
        extra: list[tuple[int, int]] = []
        for k in range(0, max(1, n - 20), step):
            chunk = s_comp[k : k + 32]
            if len(chunk) < 10:
                continue
            q = b_stream.find(chunk)
            while q != -1:
                ls, lp = k, q
                while ls > 0 and lp > 0 and s_comp[ls - 1] == b_stream[lp - 1]:
                    ls -= 1
                    lp -= 1
                rs, rp = k + len(chunk), q + len(chunk)
                while rs < n and rp < len(b_stream) and s_comp[rs] == b_stream[rp]:
                    rs += 1
                    rp += 1
                span = (lp, rp)
                if not any(abs(lp - a) < 8 and abs(rp - b) < 8 for a, b in found + extra):
                    extra.append(span)
                q = b_stream.find(chunk, q + 1)
        extra.sort(key=lambda sp: sp[1] - sp[0], reverse=True)
        for lp, rp in extra:
            if len(found) >= max_cands:
                break
            if not overlaps_existing(lp, rp):
                found.append((lp, rp))
        found.sort(key=lambda sp: sp[1] - sp[0], reverse=True)
        return found[:max_cands]

    def page_text_spans_and_links(self, doc_id: str, page_number: int) -> dict[str, list[dict[str, Any]]]:
        """Original PDF text spans (for selectable reading-mode text layer) and link annotations."""
        row = self.get_row(doc_id, include_deleted=False)
        pdf_path = self.pdf_path_for(row)
        spans_out: list[dict[str, Any]] = []
        links_out: list[dict[str, Any]] = []
        try:
            with pymupdf.open(str(pdf_path)) as pdf:
                if page_number < 1 or page_number > len(pdf):
                    return {"text_spans": [], "links": []}
                page = pdf.load_page(page_number - 1)
                for b in page.get_text("dict").get("blocks", []):
                    if b.get("type") != 0:
                        continue
                    for l in b.get("lines", []):
                        spans_in_line = [s for s in l.get("spans", []) if (s.get("text") or "").strip()]
                        for s in spans_in_line:
                            bb = [round(float(v), 2) for v in s["bbox"]]
                            origin_y = float(s["origin"][1]) if s.get("origin") else bb[3]
                            spans_out.append({
                                "text": s["text"],
                                "bbox": bb,
                                "size": round(float(s.get("size", 10.0)), 2),
                                "baseline": round(origin_y, 2),
                            })
                for lk in page.get_links():
                    fr = lk.get("from")
                    if not fr:
                        continue
                    item: dict[str, Any] = {
                        "bbox": [round(float(v), 2) for v in fr],
                        "uri": lk.get("uri") if lk.get("uri") else None,
                        "target_page": (int(lk["page"]) + 1) if isinstance(lk.get("page"), int) and lk["page"] >= 0 else None,
                    }
                    if item["uri"] or item["target_page"]:
                        links_out.append(item)
        except Exception:
            return {"text_spans": spans_out, "links": links_out}
        # Sort spans by top y then x so drop-cap letters align to the start of their line in copy order.
        spans_out.sort(key=lambda s: (round(s["bbox"][1] / 3.0), s["bbox"][0]))
        return {"text_spans": spans_out, "links": links_out}

    def page_sentence_bboxes(self, doc_id: str, page_number: int) -> dict[str, list[list[float]]]:
        """Exact per-sentence line-level bboxes on a PDF page with reading-order & span-uniqueness constraints.

        Disambiguates duplicate phrases on a page (e.g. label 'Knowledge Transfer' vs title containing
        'Knowledge Transfer', or four identical 'MoCo Pre-trained' boxes) using parser reading order
        block ranks and claimed character spans so two sentences never claim the same occurrence.
        """
        try:
            row = self.get_row(doc_id, include_deleted=False)
            page_count = int(row["page_count"] or 0)
            if page_number < 1 or page_number > max(1, page_count):
                return {}
            pdf_path = self.pdf_path_for(row)
            if not pdf_path.is_file():
                return {}

            refs = self.db.query_all(
                "SELECT r.sentence_id, r.segment_text, s.source_text, s.order_index, s.page_number AS start_page "
                "FROM sentence_page_refs r JOIN sentences s ON s.sentence_id = r.sentence_id "
                "WHERE r.page_number = ? AND s.document_id = ? ORDER BY s.order_index ASC",
                (page_number, doc_id),
            )
            if not refs:
                rows = self.db.query_all(
                    "SELECT sentence_id, source_text, order_index, page_number AS start_page FROM sentences "
                    "WHERE document_id=? AND page_number=? ORDER BY order_index ASC",
                    (doc_id, page_number),
                )
                refs = [{"sentence_id": r["sentence_id"], "segment_text": None, "source_text": r["source_text"], "order_index": r["order_index"], "start_page": r["start_page"]} for r in rows]

            sig = hashlib.sha1(
                json_dumps([[r["sentence_id"], r.get("segment_text")] for r in refs]).encode("utf-8")
            ).hexdigest()[:12]
            cache_key = ("v8", doc_id, page_number, sig, str(pdf_path))
            cache = self._sentence_bbox_cache
            if cache_key in cache:
                cache.move_to_end(cache_key)
                return cache[cache_key]

            from .pdf_parser import RawBlock, merge_visual_line_dicts, order_page_blocks

            with _PAGE_BBOX_SEMAPHORE:
                with pymupdf.open(str(pdf_path)) as pdf:
                    if page_number - 1 >= len(pdf):
                        return {}
                    page = pdf.load_page(page_number - 1)
                    pw, ph = float(page.rect.width), float(page.rect.height)
                    words = page.get_text("words")
                    tdict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)
                    indexed_lines: list[tuple[int, int, dict]] = []
                    for bi, b in enumerate(tdict.get("blocks", [])):
                        if b.get("type") != 0:
                            continue
                        for lno, l in enumerate(b.get("lines", [])):
                            if any(s.get("text", "").strip() for s in l.get("spans", [])):
                                indexed_lines.append((bi, lno, l))
                    try:
                        img_bboxes_m = [info.get("bbox") for info in page.get_image_info() if info.get("bbox")]
                    except Exception:
                        img_bboxes_m = []
                    mlines = merge_visual_line_dicts(indexed_lines, img_bboxes=img_bboxes_m, page_width=pw)
                    if not mlines or not words:
                        return {}

                    # Compute parser reading-order ranks on merged non-overlapping owner blocks.
                    lines_by_owner: dict[int, list[dict]] = {}
                    for ml in mlines:
                        lines_by_owner.setdefault(ml["owner_bi"], []).append(ml)
                    raw_blocks: list[Any] = []
                    owner_bis: list[int] = []
                    for obi in sorted(lines_by_owner):
                        mls = lines_by_owner[obi]
                        btxt = " ".join(l["text"] for l in mls).strip()
                        if not btxt:
                            continue
                        ub = [
                            min(l["bbox"][0] for l in mls), min(l["bbox"][1] for l in mls),
                            max(l["bbox"][2] for l in mls), max(l["bbox"][3] for l in mls),
                        ]
                        raw_blocks.append(RawBlock(
                            page_number=page_number, text=btxt, bbox=ub,
                            font_size=float(statistics.median([l["size"] for l in mls])),
                            font_name="", bold=False,
                        ))
                        owner_bis.append(obi)
                    ordered_rbs = order_page_blocks(raw_blocks, pw)
                    order_id_of_obj = {id(rb): i for i, rb in enumerate(ordered_rbs)}
                    rank_of_owner = {owner_bis[i]: order_id_of_obj[id(raw_blocks[i])] for i in range(len(raw_blocks))}

                    mline_order = sorted(
                        range(len(mlines)),
                        key=lambda mi: (
                            rank_of_owner.get(mlines[mi]["owner_bi"], 999),
                            round(float(mlines[mi].get("origin_y") or mlines[mi]["bbox"][1]), 1),
                            mlines[mi]["bbox"][0],
                        ),
                    )
                    # Build synthetic words directly from merged line spans in atom order so stream order
                    # matches parser text order 100% (including F x beta -> Fx beta), with disjoint x ranges.
                    # pw_words entries: (wtext, (x0, y0, x1, y1), merged_line_index)
                    pw_words: list[tuple[str, tuple[float, float, float, float], int]] = []
                    for mi in mline_order:
                        for s in mlines[mi]["spans"]:
                            stxt = s.get("text", "").strip()
                            if not stxt:
                                continue
                            wparts = stxt.split()
                            if not wparts:
                                continue
                            sx0, sy0, sx1, sy1 = (float(v) for v in s["bbox"])
                            if len(wparts) == 1:
                                pw_words.append((wparts[0], (sx0, sy0, sx1, sy1), mi))
                            else:
                                total_units = sum(len(w) for w in wparts) + (len(wparts) - 1) * 0.35
                                cur_u = 0.0
                                for w in wparts:
                                    wx0 = sx0 + (sx1 - sx0) * (cur_u / total_units)
                                    wx1 = sx0 + (sx1 - sx0) * ((cur_u + len(w)) / total_units)
                                    pw_words.append((w, (wx0 + 0.15, sy0, max(wx0 + 0.3, wx1 - 0.15), sy1), mi))
                                    cur_u += len(w) + 0.35
                    chars: list[str] = []
                    c2w_p: list[int] = []
                    for p, item_w in enumerate(pw_words):
                        for ch in item_w[0]:
                            if ch.isalnum():
                                chars.append(ch.lower())
                                c2w_p.append(p)
                    stream = "".join(chars)

                    matched: dict[str, list[list[float]]] = {}
                    claimed: list[tuple[int, int]] = []
                    last_lp = 0
                    tol_lp = 80

                    for r in refs:
                        sid = r["sentence_id"]
                        seg = (r.get("segment_text") or "").strip()
                        src = (r.get("source_text") or "").strip()
                        pieces = [p for p in ([seg] if seg else []) + ([src] if src and src != seg else []) if p]
                        if not pieces:
                            continue

                        chosen = None
                        for p_idx, piece in enumerate(pieces):
                            s_comp = "".join(ch.lower() for ch in piece if ch.isalnum())
                            if len(s_comp) < 2:
                                continue
                            opts: list[tuple[float, int, int, int]] = []
                            raw_sp = self._top_stream_spans(s_comp, stream, max_cands=24)
                            has_full = any((rp - lp) == len(s_comp) for lp, rp in raw_sp)
                            min_sz = max(4, min(10, int(len(s_comp) * 0.45))) if len(s_comp) >= 8 else max(2, len(s_comp) // 2)
                            if has_full:
                                for lp, rp in raw_sp:
                                    if (rp - lp) != len(s_comp):
                                        continue
                                    ov = sum(max(0, min(rp, cb) - max(lp, ca)) for ca, cb in claimed)
                                    opts.append((1000.0 + (rp - lp) - 2.0 * ov, lp, rp, rp - lp))
                            else:
                                # Partial chunk hits: bridge nearby hits into full sentence span [first..last] so
                                # figure-label characters or hyphenation gaps in stream never truncate line coverage.
                                bridge_gap = max(120, int(len(s_comp) * 0.6))
                                clusters_s: list[list[int]] = []
                                for lp, rp in sorted(raw_sp, key=lambda x: (x[0], x[1])):
                                    if clusters_s and lp - clusters_s[-1][1] <= bridge_gap:
                                        clusters_s[-1][1] = max(clusters_s[-1][1], rp)
                                    else:
                                        clusters_s.append([lp, rp])
                                for lp, rp in clusters_s:
                                    size = rp - lp
                                    if size < min_sz:
                                        continue
                                    if size > int(len(s_comp) * 1.8) + 260:
                                        continue
                                    ov = sum(max(0, min(rp, cb) - max(lp, ca)) for ca, cb in claimed)
                                    score = size + (500 if size >= int(len(s_comp) * 0.85) else 0) - int(2.0 * ov) - int(max(0, len(s_comp) - size) * 0.25)
                                    opts.append((score, lp, rp, size))
                            if not opts:
                                continue
                            forward = [o for o in opts if o[1] >= last_lp - tol_lp]
                            pool = forward or opts
                            best = max(pool, key=lambda o: (o[0], -o[1]))
                            chosen = best
                            # Once the page-local segment matches well, never fall back to whole multi-page source.
                            if p_idx == 0 and seg and (best[3] >= max(8, int(len(s_comp) * 0.45)) or len(pieces) == 1):
                                break

                        if chosen is None or not c2w_p:
                            continue
                        _score, lp, rp, _sz = chosen
                        p0 = c2w_p[max(0, min(lp, len(c2w_p) - 1))]
                        p1 = c2w_p[max(0, min(rp - 1, len(c2w_p) - 1))]
                        lo_p, hi_p = min(p0, p1), max(p0, p1)
                        by_ml: dict[int, list[float]] = {}
                        for p in range(lo_p, hi_p + 1):
                            _wt, wb, mi = pw_words[p]
                            x0, y0, x1, y1 = wb
                            if mi not in by_ml:
                                by_ml[mi] = [x0, y0, x1, y1]
                            else:
                                L = by_ml[mi]
                                L[0] = min(L[0], x0)
                                L[1] = min(L[1], y0)
                                L[2] = max(L[2], x1)
                                L[3] = max(L[3], y1)
                        ordered = sorted(by_ml.values(), key=lambda L: (round(L[1], 1), L[0]))
                        rects = [
                            [round(max(0.0, L[0] - 0.6), 2), round(max(0.0, L[1] - 0.4), 2), round(min(pw, L[2] + 0.6), 2), round(min(ph, L[3] + 0.4), 2)]
                            for L in ordered
                        ]
                        if rects:
                            matched[sid] = rects
                            claimed.append((lp, rp))
                            if lp >= last_lp - tol_lp:
                                last_lp = lp

            if len(cache) >= 160:
                oldest = next(iter(cache))
                cache.pop(oldest, None)
            cache[cache_key] = matched
            return matched
        except Exception:
            return {}

    @staticmethod
    def _best_stream_span(s_comp: str, b_stream: str) -> tuple[int, int]:
        spans = DocumentService._top_stream_spans(s_comp, b_stream, max_cands=1)
        return spans[0] if spans else (0, 0)

    # ---------- Upload ----------

    async def save_upload(self, upload: UploadFile, folder_id: str | None = None) -> dict[str, Any]:
        original_name = sanitize_filename(upload.filename or "document.pdf", "document.pdf")
        if not original_name.lower().endswith(".pdf"):
            raise AppError(400, "仅支持上传 PDF 文件。", "INVALID_FILE_TYPE")

        target_folder = folder_id if folder_id and folder_id.strip() else None
        if target_folder:
            folder = self.db.query_one("SELECT id FROM folders WHERE id=?", (target_folder,))
            if not folder:
                raise AppError(404, "选择的文件夹不存在，请刷新后重试。", "FOLDER_NOT_FOUND")

        free = shutil.disk_usage(str(self.paths.pdf_dir)).free
        if free < self.config.max_upload_bytes + 100 * 1024 * 1024:
            raise AppError(507, "磁盘剩余空间不足，无法安全保存 PDF，请清理磁盘后再试。", "DISK_FULL")

        temp_dir = self.paths.pdf_dir / ".incoming"
        temp_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = temp_dir / f"{new_id()}.part"
        hasher = hashlib.sha256()
        total = 0
        try:
            with open(tmp_path, "wb") as f:
                while True:
                    chunk = await upload.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > self.config.max_upload_bytes:
                        raise AppError(
                            413,
                            f"PDF 文件超过大小限制（最大 {self.config.max_upload_mb} MB）。",
                            "PDF_TOO_LARGE",
                        )
                    hasher.update(chunk)
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())

            if total < 8:
                raise AppError(422, "文件为空或内容不完整，不是有效的 PDF。", "PDF_EMPTY_FILE")

            def inspect_pdf() -> dict[str, Any]:
                with open(tmp_path, "rb") as fb:
                    head = fb.read(1024)
                if b"%PDF-" not in head:
                    raise AppError(422, "文件头不包含 PDF 标识，文件可能已损坏或扩展名被修改。", "INVALID_PDF_MAGIC")
                try:
                    with pymupdf.open(str(tmp_path)) as pdf:
                        if not pdf.is_pdf:
                            raise AppError(422, "该文件不是有效的 PDF 文档。", "INVALID_PDF")
                        if pdf.needs_pass and not pdf.authenticate(""):
                            raise AppError(
                                422,
                                "该 PDF 已加密并需要打开密码。请先解除密码保护后再上传。",
                                "PDF_ENCRYPTED",
                            )
                        pc = len(pdf)
                        if pc <= 0:
                            raise AppError(422, "PDF 页数为 0，无法阅读或翻译。", "PDF_EMPTY")
                        try:
                            pdf.load_page(0).get_text("text")
                            pdf.load_page(pc - 1).get_text("text")
                        except Exception as page_exc:
                            raise AppError(422, f"PDF 页面内容流损坏，无法读取页面文本（{str(page_exc)[:80]}）。", "PDF_CORRUPT") from page_exc
                        meta_title = re.sub(r"\s+", " ", (pdf.metadata or {}).get("title", "").strip())
                        return {"page_count": pc, "meta_title": meta_title, "repaired": bool(pdf.is_repaired)}
                except AppError:
                    raise
                except Exception as exc:
                    raise AppError(
                        422,
                        f"PDF 完整性检查失败，文件可能损坏或不完整（{str(exc)[:80]}）。",
                        "PDF_CORRUPT",
                    ) from exc

            info = await __import__("asyncio").to_thread(inspect_pdf)

            doc_id = new_id()
            dest_pdf = ensure_within(self.paths.pdf_dir / f"{doc_id}.pdf", self.paths.pdf_dir)
            os.replace(tmp_path, dest_pdf)
            now = utc_now()
            initial_title = info["meta_title"] if len(info["meta_title"]) >= 4 else Path(original_name).stem
            if initial_title.lower().endswith(".pdf"):
                initial_title = Path(original_name).stem

            try:
                with self.db.connect(write=True) as conn:
                    conn.execute(
                        "INSERT INTO documents(id, folder_id, title, original_filename, file_path, file_size, sha256, "
                        "page_count, status, parse_status, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'not_started', 'pending', ?, ?)",
                        (
                            doc_id,
                            target_folder,
                            initial_title[:300],
                            original_name,
                            f"{doc_id}.pdf",
                            total,
                            hasher.hexdigest(),
                            info["page_count"],
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        "INSERT INTO parse_jobs(id, document_id, status, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?)",
                        (new_id(), doc_id, now, now),
                    )
            except Exception:
                dest_pdf.unlink(missing_ok=True)
                raise

            if self.on_jobs_changed is not None:
                self.on_jobs_changed()
            detail = self.get_details(doc_id)
            if info.get("repaired"):
                detail["upload_warning"] = "原 PDF 内部索引结构有损坏，已自动修复并成功读取页面；上传的原始文件仍完整保留。"
            self._emit("document.created", {"document": detail})
            return detail
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            await upload.close()

    def reparse_document(self, doc_id: str, confirm_discard_edits: bool = False) -> dict[str, Any]:
        row = self.get_row(doc_id, include_deleted=False)
        edited = self.db.query_one(
            "SELECT COUNT(*) AS c FROM sentences WHERE document_id=? AND is_manually_edited=1", (doc_id,)
        )["c"]
        if edited and not confirm_discard_edits:
            raise AppError(
                409,
                f"该文献已有 {edited} 句人工修改，重新解析会重建句子。如确认放弃这些修改，请勾选确认后再试。",
                "REPARSE_HAS_EDITS",
                {"manual_edits": edited},
            )
        if row["parse_status"] in ("pending", "parsing"):
            raise AppError(409, "文献正在解析中，请稍候。", "PARSE_IN_PROGRESS")
        now = utc_now()
        with self.db.connect(write=True) as conn:
            conn.execute("DELETE FROM sentences WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM paragraphs WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM alignment_groups WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM pages WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM translation_tasks WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM figure_labels WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM app_settings WHERE key LIKE ('ocr_done:' || ? || ':%')", (doc_id,))
            conn.execute(
                "UPDATE documents SET parse_status='pending', status='not_started', completed_pages=0, "
                "failed_pages=0, total_sentences=0, translated_sentences=0, error_message=NULL, updated_at=? WHERE id=?",
                (now, doc_id),
            )
            conn.execute(
                "INSERT INTO parse_jobs(id, document_id, status, created_at, updated_at) VALUES (?, ?, 'queued', ?, ?)",
                (new_id(), doc_id, now, now),
            )
        if self.on_jobs_changed is not None:
            self.on_jobs_changed()
        detail = self.get_details(doc_id)
        self._emit("document.updated", {"document_id": doc_id, "document": detail, "reason": "reparse"})
        return detail
