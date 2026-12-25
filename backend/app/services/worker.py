from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import psutil

from ..config import AppConfig, AppPaths
from ..db import Database
from ..utils import AppError, json_dumps, new_id, utc_now
from .document_service import (
    DocumentService,
    ensure_queued_task,
    recompute_document_stats,
    serialize_document,
)
from .model_manager import ModelManager
from .pdf_parser import parse_pdf
from .providers import ModelError
from .reader_service import ReaderService
from .protection import is_dense_numeric_data, looks_like_reference_entry, is_non_sentence_label, is_table_header_list_row, is_code_config_label, is_person_name_list, is_pseudocode_statement
from .settings_service import SettingsService
from .translator import BatchItem, TranslationEngine

AUTO_PAUSE_REASONS = ("model_unavailable", "model_offline", "low_memory")


def _doc_progress_brief(row: dict[str, Any], task_status: str | None = None) -> dict[str, Any]:
    """Compact canonical document progress patch for SSE page.updated payloads (no heavy toc fields)."""
    s = serialize_document(dict(row))
    keys = ("status", "progress", "sentence_coverage", "translated_sentences", "total_sentences", "completed_pages", "page_count")
    out = {k: s.get(k) for k in keys if k in s}
    if task_status is not None:
        out["task_status"] = task_status
    return out


class BackgroundWorker:
    def __init__(
        self,
        db: Database,
        paths: AppPaths,
        config: AppConfig,
        settings: SettingsService,
        model_manager: ModelManager,
        reader_service: ReaderService,
        doc_service: DocumentService,
        broker=None,
    ):
        self.db = db
        self.paths = paths
        self.config = config
        self.settings = settings
        self.model_manager = model_manager
        self.reader_service = reader_service
        self.doc_service = doc_service
        self.broker = broker

        self.worker_id = new_id()
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._parse_wake = asyncio.Event()
        self._tasks: list[asyncio.Task] = []
        self._explicit_jobs: set[asyncio.Task] = set()
        self.maintenance_mode = False
        self._active_ops = 0
        self._model_check_cache: tuple[float, bool, str] = (0.0, False, "")
        self._last_recovery_check = 0.0
        self._page_auto_attempts: dict[tuple[str, int], int] = {}
        self._running = False
        self._loop: asyncio.AbstractEventLoop | None = None

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    def rebind_paths(self, new_paths: AppPaths) -> None:
        self.paths = new_paths
        self.doc_service.rebind_paths(new_paths)
        self.model_manager.rebind_paths(new_paths)

    # ---------- Lifecycle & maintenance coordination ----------

    def recover_interrupted_state(self) -> None:
        """Recover stale running states left by app quit or Mac restart."""
        now = utc_now()
        with self.db.connect(write=True) as conn:
            running_parse_docs = [
                r["document_id"]
                for r in conn.execute(
                    "SELECT document_id FROM parse_jobs WHERE status='running'"
                ).fetchall()
            ]
            conn.execute(
                "UPDATE parse_jobs SET status='queued', started_at=NULL, updated_at=? WHERE status='running'",
                (now,),
            )
            for did in running_parse_docs:
                d = conn.execute("SELECT deleted_at FROM documents WHERE id=?", (did,)).fetchone()
                if d and d["deleted_at"] is None:
                    conn.execute(
                        "UPDATE documents SET parse_status='pending', updated_at=? WHERE id=?",
                        (now, did),
                    )
                else:
                    conn.execute(
                        "UPDATE parse_jobs SET status='cancelled' WHERE document_id=? AND status='queued'",
                        (did,),
                    )

            conn.execute(
                "UPDATE translation_tasks SET status='queued', worker_id=NULL, heartbeat_at=NULL, updated_at=? "
                "WHERE status='running'",
                (now,),
            )
            stuck_pages = conn.execute(
                "SELECT DISTINCT document_id FROM pages WHERE status='translating'"
            ).fetchall()
            conn.execute(
                "UPDATE pages SET status=CASE WHEN sentence_count>0 THEN 'pending' ELSE 'completed' END, updated_at=? "
                "WHERE status='translating'",
                (now,),
            )
            conn.execute(
                "UPDATE sentences SET translation_status='pending', updated_at=? "
                "WHERE translation_status='translating' AND is_manually_edited=0",
                (now,),
            )
            affected_docs = {r["document_id"] for r in stuck_pages}
            affected_docs.update(r["document_id"] for r in conn.execute(
                "SELECT DISTINCT document_id FROM translation_tasks WHERE status='queued'"
            ).fetchall())
            for did in affected_docs:
                recompute_document_stats(conn, did)

        # Remove abandoned partial upload temp files (>1 hour old).
        incoming = self.paths.pdf_dir / ".incoming"
        if incoming.exists():
            cutoff = time.time() - 3600
            for p in incoming.glob("*.part"):
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink(missing_ok=True)
                except OSError:
                    pass

    async def start(self) -> None:
        if self._running:
            return
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        self.recover_interrupted_state()
        self._running = True
        self._tasks = [
            asyncio.create_task(self._parse_loop(), name="at-parse-loop"),
            asyncio.create_task(self._translation_loop(), name="at-translation-loop"),
        ]

    async def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        self._parse_wake.set()
        # Cancel explicit jobs (their saves are CAS-protected anyway).
        for t in list(self._explicit_jobs):
            t.cancel()
        if self._explicit_jobs:
            await asyncio.gather(*self._explicit_jobs, return_exceptions=True)
        self._explicit_jobs.clear()
        for t in self._tasks:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        self._running = False
        # Persist running tasks as queued so next launch resumes immediately.
        with self.db.connect(write=True) as conn:
            conn.execute(
                "UPDATE translation_tasks SET status='queued', worker_id=NULL, updated_at=? WHERE status='running'",
                (utc_now(),),
            )
            self._release_inflight_conn(conn, doc_id=None)

    async def enter_maintenance(self, timeout: float = 120.0) -> None:
        """Pause worker scheduling and wait for in-flight model/parse calls to finish."""
        self.maintenance_mode = True
        self._wake.set()
        self._parse_wake.set()
        start = time.monotonic()
        while self._active_ops > 0 and time.monotonic() - start < timeout:
            await asyncio.sleep(0.2)
        if self._active_ops > 0:
            self.maintenance_mode = False
            raise AppError(503, "后台任务繁忙，暂时无法进入数据维护模式，请稍后重试。", "WORKER_BUSY")

    def exit_maintenance(self) -> None:
        self.maintenance_mode = False
        self._wake.set()
        self._parse_wake.set()

    def notify_work_changed(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            try:
                loop.call_soon_threadsafe(self._wake.set)
                loop.call_soon_threadsafe(self._parse_wake.set)
                return
            except RuntimeError:
                pass
        self._wake.set()
        self._parse_wake.set()

    async def notify_model_ready(self) -> None:
        self._resume_auto_paused(force_check=False)
        self.notify_work_changed()

    def _begin_op(self) -> bool:
        if self.maintenance_mode or self._stop.is_set():
            return False
        self._active_ops += 1
        return True

    def _end_op(self) -> None:
        self._active_ops = max(0, self._active_ops - 1)

    # ---------- Parse queue ----------

    async def _parse_loop(self) -> None:
        while not self._stop.is_set():
            if self.maintenance_mode:
                await asyncio.sleep(0.25)
                continue
            self._parse_wake.clear()
            job = self.db.query_one(
                "SELECT j.*, d.deleted_at, d.original_filename, d.title, d.file_path "
                "FROM parse_jobs j JOIN documents d ON d.id=j.document_id "
                "WHERE j.status='queued' AND d.deleted_at IS NULL ORDER BY j.created_at ASC LIMIT 1"
            )
            if not job:
                # Cancel parse jobs for trashed docs.
                try:
                    with self.db.connect(write=True) as conn:
                        conn.execute(
                            "UPDATE parse_jobs SET status='cancelled', updated_at=? "
                            "WHERE status='queued' AND document_id IN (SELECT id FROM documents WHERE deleted_at IS NOT NULL)",
                            (utc_now(),),
                        )
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(self._parse_wake.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                continue

            now = utc_now()
            with self.db.connect(write=True) as conn:
                cur = conn.execute(
                    "UPDATE parse_jobs SET status='running', started_at=?, updated_at=? WHERE id=? AND status='queued'",
                    (now, now, job["id"]),
                )
                if cur.rowcount == 0:
                    continue
                conn.execute(
                    "UPDATE documents SET parse_status='parsing', status='not_started', updated_at=? WHERE id=? AND deleted_at IS NULL",
                    (now, job["document_id"]),
                )
            self._emit("parse.updated", {"document_id": job["document_id"], "status": "parsing"})
            self._emit("library.changed", {"reason": "parse_started"})

            if not self._begin_op():
                with self.db.connect(write=True) as conn:
                    conn.execute("UPDATE parse_jobs SET status='queued' WHERE id=?", (job["id"],))
                continue

            pdf_path = self.doc_service.pdf_path_for(job)
            try:
                preserve_refs = self.settings.get_group("translation")["preserve_references"]
                parsed = await asyncio.to_thread(
                    parse_pdf,
                    pdf_path,
                    Path(job["original_filename"]).stem,
                    preserve_refs,
                )
                self._persist_parsed_document(job, parsed)
            except Exception as exc:
                message = self._friendly_parse_error(exc)
                self._emit("parse.failed", {"document_id": job["document_id"], "message": message})
                now2 = utc_now()
                with self.db.connect(write=True) as conn:
                    d = conn.execute("SELECT deleted_at FROM documents WHERE id=?", (job["document_id"],)).fetchone()
                    if d and d["deleted_at"] is None:
                        conn.execute(
                            "UPDATE documents SET parse_status='failed', status='failed', error_message=?, updated_at=? WHERE id=?",
                            (message, now2, job["document_id"]),
                        )
                        conn.execute(
                            "UPDATE parse_jobs SET status='failed', error_message=?, finished_at=?, updated_at=? WHERE id=?",
                            (message, now2, now2, job["id"]),
                        )
                    else:
                        conn.execute(
                            "UPDATE parse_jobs SET status='cancelled', updated_at=? WHERE id=?",
                            (now2, job["id"]),
                        )
                self._emit("library.changed", {"reason": "parse_failed"})
            finally:
                self._end_op()
                self.notify_work_changed()

    @staticmethod
    def _friendly_parse_error(exc: Exception) -> str:
        text = str(exc)
        if "PDF_ENCRYPTED" in text:
            return "PDF 已加密，需要密码才能读取，请解除密码保护后重新上传。"
        if "PDF_EMPTY" in text:
            return "PDF 没有任何页面，无法解析。"
        return f"PDF 解析失败：{text[:160]}。原始 PDF 文件已保留，可在详情中删除或重新解析。"

    def _persist_parsed_document(self, job: dict[str, Any], parsed) -> None:
        doc_id = job["document_id"]
        now = utc_now()
        published_summary: dict[str, Any] | None = None
        with self.db.connect(write=True) as conn:
            d = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
            j = conn.execute("SELECT status FROM parse_jobs WHERE id=?", (job["id"],)).fetchone()
            if not d or d["deleted_at"] is not None or not j or j["status"] != "running":
                if j and j["status"] == "running":
                    conn.execute(
                        "UPDATE parse_jobs SET status='cancelled', finished_at=?, updated_at=? WHERE id=?",
                        (now, now, job["id"]),
                    )
                return

            # Atomic replacement of parse-derived data (only runs once per parse job).
            conn.execute("DELETE FROM sentences WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM paragraphs WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM alignment_groups WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM pages WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM figure_labels WHERE document_id=?", (doc_id,))
            conn.execute("DELETE FROM app_settings WHERE key LIKE ('ocr_done:' || ? || ':%')", (doc_id,))

            page_id_map: dict[int, str] = {}
            sentences_by_page: dict[int, list] = {}
            for s in parsed.sentences:
                sentences_by_page.setdefault(s.page_number, []).append(s)

            for pg in parsed.pages:
                page_id = new_id()
                page_id_map[pg.page_number] = page_id
                start_sents = sentences_by_page.get(pg.page_number, [])
                st_count = len(start_sents)
                done_count = sum(1 for s in start_sents if s.preserve_by_default)

                status = pg.status
                completed_at = now if status == "completed" else None
                if status not in ("completed", "failed"):
                    if st_count > 0 and done_count == st_count:
                        status = "completed"
                        completed_at = now
                    elif st_count == 0 and pg.body_chars >= 25:
                        # Has body text but all sentences started on earlier page (cross-page continuation).
                        status = "completed"
                        completed_at = now

                conn.execute(
                    "INSERT INTO pages(page_id, document_id, page_number, width, height, raw_text, status, "
                    "sentence_count, completed_sentences, error_message, completed_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        page_id, doc_id, pg.page_number, pg.width, pg.height, pg.raw_text[:50000],
                        status, st_count, done_count, pg.error_message, completed_at, now,
                    ),
                )

            para_id_map: dict[str, str] = {}
            for p in parsed.paragraphs:
                pid = new_id()
                para_id_map[p.key] = pid
                conn.execute(
                    "INSERT INTO paragraphs(paragraph_id, document_id, page_number, end_page_number, kind, order_index, source_text, bbox_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        pid, doc_id, p.page_number, p.end_page_number, p.kind, p.order_index,
                        p.source_text, json_dumps(p.bbox) if p.bbox else None,
                    ),
                )

            for s in parsed.sentences:
                sid = new_id()
                page_id = page_id_map.get(s.page_number)
                para_id = para_id_map.get(s.paragraph_key)
                mt = s.source_text if s.preserve_by_default else None
                t_status = "preserved" if s.preserve_by_default else "pending"
                conn.execute(
                    "INSERT INTO sentences(sentence_id, document_id, page_number, end_page_number, paragraph_id, page_id, "
                    "order_index, sentence_index, kind, source_text, bbox_json, machine_translation, edited_translation, "
                    "final_translation, is_manually_edited, translation_status, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, 0, ?, ?, ?)",
                    (
                        sid, doc_id, s.page_number, s.end_page_number, para_id, page_id,
                        s.order_index, s.sentence_index, s.kind, s.source_text,
                        json_dumps(s.bbox) if s.bbox else None, mt, mt, t_status, now, now,
                    ),
                )
                for ref_page, seg_text in s.segments:
                    try:
                        conn.execute(
                            "INSERT INTO sentence_page_refs(sentence_id, page_number, segment_text) VALUES (?, ?, ?)",
                            (sid, ref_page, seg_text),
                        )
                    except Exception:
                        pass
                conn.execute(
                    "INSERT INTO alignment_groups(id, document_id, page_number, paragraph_id, source_sentence_ids, custom_translation, order_index, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                    (new_id(), doc_id, s.page_number, para_id, json_dumps([sid]), s.order_index * 10.0, now),
                )

            title = d["title"] if d["title_manually_set"] else (parsed.title or d["title"])
            authors = d["authors"] or parsed.authors
            doi = d["doi"] or parsed.doi
            err_msg = None
            if parsed.scanned:
                err_msg = "扫描版 PDF 缺少文本层，第一版暂不支持 OCR 自动识别。已明确标记未识别页面，未生成空白翻译。"
            elif any(p.error_message for p in parsed.pages):
                failed_count = sum(1 for p in parsed.pages if p.status == "failed")
                err_msg = f"有 {failed_count} 页疑似扫描图片页（缺少文本层），这些页暂不支持 OCR；其余页面正常翻译。"

            conn.execute(
                "UPDATE documents SET title=?, authors=?, doi=?, page_count=?, toc_json=?, parse_status='ready', "
                "error_message=?, updated_at=? WHERE id=?",
                (title, authors, doi, parsed.page_count, json_dumps(parsed.toc), err_msg, now, doc_id),
            )
            conn.execute(
                "UPDATE parse_jobs SET status='completed', finished_at=?, updated_at=?, error_message=NULL WHERE id=?",
                (now, now, job["id"]),
            )
            recompute_document_stats(conn, doc_id)

            has_pending_translatable = conn.execute(
                "SELECT 1 FROM pages WHERE document_id=? AND status='pending' AND sentence_count>0 LIMIT 1",
                (doc_id,),
            ).fetchone()
            if has_pending_translatable:
                ensure_queued_task(conn, doc_id)
            stats = recompute_document_stats(conn, doc_id)
            published_summary = serialize_document({**dict(d), **stats})

        self._emit("document.parsed", {"document_id": doc_id, "document": published_summary, "scanned": parsed.scanned, "warnings": parsed.warnings})
        self._emit("library.changed", {"reason": "parsed"})

    # ---------- Translation queue ----------

    def _release_inflight_conn(self, conn, doc_id: str | None = None) -> None:
        sql_pages = (
            "UPDATE pages SET status='pending', updated_at=? WHERE status='translating' "
            "AND sentence_count > 0"
        )
        params: list[Any] = [utc_now()]
        if doc_id is not None:
            sql_pages += " AND document_id=?"
            params.append(doc_id)
        conn.execute(sql_pages, tuple(params))

        sql_sents = (
            "UPDATE sentences SET translation_status='pending', updated_at=? "
            "WHERE translation_status='translating' AND is_manually_edited=0"
        )
        sparams: list[Any] = [utc_now()]
        if doc_id is not None:
            sql_sents += " AND document_id=?"
            sparams.append(doc_id)
        conn.execute(sql_sents, tuple(sparams))

    def _should_abort_task(self, task_id: str, doc_id: str) -> bool:
        if self._stop.is_set() or self.maintenance_mode:
            return True
        row = self.db.query_one(
            "SELECT t.status AS t_status, d.deleted_at, d.parse_status "
            "FROM translation_tasks t LEFT JOIN documents d ON d.id=t.document_id WHERE t.id=?",
            (task_id,),
        )
        if not row or row["t_status"] != "running" or row["deleted_at"] is not None or row["parse_status"] != "ready":
            return True
        return False

    def _pause_task(
        self, task_id: str, doc_id: str, pause_reason: str, message: str
    ) -> None:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            self._release_inflight_conn(conn, doc_id)
            conn.execute(
                "UPDATE translation_tasks SET status='paused', pause_reason=?, last_error=?, updated_at=? "
                "WHERE id=? AND status IN ('queued','running')",
                (pause_reason, message[:500], now, task_id),
            )
            stats = recompute_document_stats(conn, doc_id)
        self._emit(
            "task.paused",
            {
                "document_id": doc_id,
                "task_id": task_id,
                "pause_reason": pause_reason,
                "message": message,
            },
        )
        self._emit("document.updated", {"document_id": doc_id, "status": stats.get("status", "paused"), "reason": "paused"})

    async def _ensure_model_available(self) -> tuple[bool, str]:
        now = time.monotonic()
        if now - self._model_check_cache[0] < 4.0:
            return self._model_check_cache[1], self._model_check_cache[2]
        ok, msg = await self.model_manager.ensure_available_for_worker()
        self._model_check_cache = (now, ok, msg)
        return ok, msg

    def _resume_auto_paused(self, force_check: bool = False) -> int:
        if not self.settings.get_group("model").get("auto_resume_on_recovery", True):
            return 0
        placeholders = ",".join("?" for _ in AUTO_PAUSE_REASONS)
        rows = self.db.query_all(
            f"SELECT id, document_id, pause_reason FROM translation_tasks WHERE status='paused' "
            f"AND pause_reason IN ({placeholders})",
            AUTO_PAUSE_REASONS,
        )
        if not rows:
            return 0
        vm = psutil.virtual_memory()
        min_free_mb = int(self.settings.get_group("model").get("min_free_memory_mb", 650))
        low_mem_blocked = vm.available / (1024 * 1024) < min_free_mb * 1.3
        resumed = 0
        now = utc_now()
        with self.db.connect(write=True) as conn:
            for r in rows:
                if r["pause_reason"] == "low_memory" and low_mem_blocked:
                    continue
                d = conn.execute("SELECT deleted_at, parse_status FROM documents WHERE id=?", (r["document_id"],)).fetchone()
                if not d or d["deleted_at"] is not None or d["parse_status"] != "ready":
                    continue
                conn.execute(
                    "UPDATE translation_tasks SET status='queued', pause_reason=NULL, last_error=NULL, updated_at=? WHERE id=?",
                    (now, r["id"]),
                )
                recompute_document_stats(conn, r["document_id"])
                resumed += 1
        if resumed:
            self._emit("task.auto_resumed", {"count": resumed, "message": "本地模型或内存条件已恢复，后台翻译已自动继续。"})
            self._wake.set()
        return resumed

    async def _translation_loop(self) -> None:
        while not self._stop.is_set():
            if self.maintenance_mode:
                await asyncio.sleep(0.3)
                continue

            # Periodic auto-resume check for auto-paused tasks.
            now_mono = time.monotonic()
            if now_mono - self._last_recovery_check > 8.0:
                self._last_recovery_check = now_mono
                try:
                    await self._recover_paused_if_ready()
                except Exception:
                    pass

            self._wake.clear()
            task = self.db.query_one(
                "SELECT t.* FROM translation_tasks t JOIN documents d ON d.id=t.document_id "
                "WHERE t.status='queued' AND d.deleted_at IS NULL AND d.parse_status='ready' "
                "ORDER BY t.priority DESC, t.created_at ASC LIMIT 1"
            )
            if not task:
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=1.0)
                except asyncio.TimeoutError:
                    pass
                continue

            ok, msg = await self._ensure_model_available()
            if self.maintenance_mode or self._stop.is_set():
                continue
            if not ok:
                self._pause_task(task["id"], task["document_id"], "model_unavailable", msg)
                await asyncio.sleep(0.5)
                continue

            now = utc_now()
            with self.db.connect(write=True) as conn:
                cur = conn.execute(
                    "UPDATE translation_tasks SET status='running', worker_id=?, heartbeat_at=?, started_at=COALESCE(started_at, ?), updated_at=? "
                    "WHERE id=? AND status='queued'",
                    (self.worker_id, now, now, now, task["id"]),
                )
                if cur.rowcount == 0:
                    continue
                # Continuation-only or blank pending pages have no own sentences to translate.
                conn.execute(
                    "UPDATE pages SET status='completed', completed_at=COALESCE(completed_at, ?), updated_at=? "
                    "WHERE document_id=? AND status='pending' AND sentence_count=0",
                    (now, now, task["document_id"]),
                )
                recompute_document_stats(conn, task["document_id"])

            try:
                await self._run_translation_task(task["id"], task["document_id"])
            except asyncio.CancelledError:
                with self.db.connect(write=True) as conn:
                    self._release_inflight_conn(conn, task["document_id"])
                    recompute_document_stats(conn, task["document_id"])
                    if self._stop.is_set():
                        conn.execute(
                            "UPDATE translation_tasks SET status='queued', updated_at=? WHERE id=? AND status='running'",
                            (utc_now(), task["id"]),
                        )
                raise
            except Exception as exc:
                # Never let a background loop die silently.
                self._pause_task(
                    task["id"], task["document_id"], "model_offline",
                    f"后台翻译遇到异常并已安全暂停（已保存内容不受影响）：{str(exc)[:160]}",
                )
            finally:
                self._emit("library.changed", {"reason": "task_loop_cycle"})

    async def _recover_paused_if_ready(self) -> None:
        placeholders = ",".join("?" for _ in AUTO_PAUSE_REASONS)
        row = self.db.query_one(
            f"SELECT COUNT(*) AS c FROM translation_tasks WHERE status='paused' AND pause_reason IN ({placeholders})",
            AUTO_PAUSE_REASONS,
        )
        if not row or not row["c"]:
            return
        vm = psutil.virtual_memory()
        min_free_mb = int(self.settings.get_group("model").get("min_free_memory_mb", 650))
        reasons = self.db.query_all(
            f"SELECT DISTINCT pause_reason FROM translation_tasks WHERE status='paused' AND pause_reason IN ({placeholders})",
            AUTO_PAUSE_REASONS,
        )
        only_lowmem = len(reasons) == 1 and reasons[0]["pause_reason"] == "low_memory"
        if only_lowmem:
            self._resume_auto_paused()
            return
        ok, _ = await self._ensure_model_available()
        if ok:
            self._resume_auto_paused()

    async def _run_translation_task(self, task_id: str, doc_id: str) -> None:
        pages_processed = 0
        while not self._should_abort_task(task_id, doc_id):
            # Recompute page progress counters and pick highest-priority pending page.
            with self.db.connect(write=True) as conn:
                # Process in page order across pending and auto-retryable failed pages so a failed page 6
                # never forces pages 6-8 to wait behind pages 9-13. Failed pages get at most 2 auto passes.
                candidates = conn.execute(
                    "SELECT * FROM pages WHERE document_id=? AND status IN ('pending','failed') AND sentence_count>0 "
                    "ORDER BY priority DESC, page_number ASC",
                    (doc_id,),
                ).fetchall()
                next_page = None
                for cand in candidates:
                    if cand["status"] == "failed":
                        key = (doc_id, int(cand["page_number"]))
                        if self._page_auto_attempts.get(key, 0) >= 2:
                            continue
                        has_open = conn.execute(
                            "SELECT 1 FROM sentences WHERE page_id=? AND is_manually_edited=0 "
                            "AND translation_status IN ('pending','translating','failed') LIMIT 1",
                            (cand["page_id"],),
                        ).fetchone()
                        if not has_open:
                            rows_all = conn.execute(
                                "SELECT translation_status, final_translation, is_manually_edited FROM sentences WHERE page_id=?",
                                (cand["page_id"],),
                            ).fetchall()
                            remaining_failed = sum(
                                1 for s in rows_all
                                if not s["is_manually_edited"] and s["translation_status"] == "failed"
                            )
                            done_cnt = sum(
                                1 for s in rows_all
                                if s["translation_status"] in ("completed", "preserved") and s["final_translation"] is not None
                            )
                            new_st = "completed" if (remaining_failed == 0 and done_cnt >= len(rows_all) and len(rows_all) > 0) else "failed"
                            conn.execute(
                                "UPDATE pages SET status=?, completed_sentences=?, updated_at=? WHERE page_id=?",
                                (new_st, done_cnt, utc_now(), cand["page_id"]),
                            )
                            continue
                        self._page_auto_attempts[key] = self._page_auto_attempts.get(key, 0) + 1
                    next_page = cand
                    break
                if next_page:
                    next_page = dict(next_page)
                recompute_document_stats(conn, doc_id)
                conn.execute(
                    "UPDATE translation_tasks SET heartbeat_at=?, updated_at=? WHERE id=?",
                    (utc_now(), utc_now(), task_id),
                )

            if not next_page:
                self._finalize_task(task_id, doc_id)
                return

            outcome = await self._process_page(task_id, doc_id, next_page)
            pages_processed += 1
        # Paused / maintenance / stop / deleted -> release in-flight states cleanly.
        with self.db.connect(write=True) as conn:
            self._release_inflight_conn(conn, doc_id)
            stats = recompute_document_stats(conn, doc_id)
            if self.maintenance_mode:
                # Keep queued for continuation after maintenance finishes.
                conn.execute(
                    "UPDATE translation_tasks SET status='queued', worker_id=NULL, updated_at=? WHERE id=? AND status='running'",
                    (utc_now(), task_id),
                )
        if stats:
            self._emit("document.updated", {"document_id": doc_id, "status": stats.get("status"), "reason": "task_stopped_cycle"})

    async def _process_page(self, task_id: str, doc_id: str, page: dict[str, Any]) -> str:
        doc_id = doc_id
        page_id = page["page_id"]
        page_number = page["page_number"]
        now = utc_now()
        with self.db.connect(write=True) as conn:
            t = conn.execute("SELECT status FROM translation_tasks WHERE id=?", (task_id,)).fetchone()
            if not t or t["status"] != "running":
                return "paused"
            conn.execute(
                "UPDATE pages SET status='translating', started_at=COALESCE(started_at, ?), updated_at=? WHERE page_id=?",
                (now, now, page_id),
            )
            conn.execute(
                "UPDATE translation_tasks SET current_page=?, heartbeat_at=?, updated_at=? WHERE id=?",
                (page_number, now, now, task_id),
            )
            recompute_document_stats(conn, doc_id)
        self._emit("page.status", {"document_id": doc_id, "page_number": page_number, "page_id": page_id, "status": "translating"})

        cfg_model = self.settings.get_group("model")
        cfg_tr = self.settings.get_group("translation")
        is_nmt = self.model_manager.is_nmt_active()
        # NMT batches go straight into CTranslate2 (no LLM JSON prompt), so larger task chunks are faster
        # and still saved per-sentence with CAS and live progress updates after each chunk.
        max_batch_sent = max(int(cfg_model.get("batch_sentences", 5)), 24) if is_nmt else int(cfg_model.get("batch_sentences", 5))
        max_batch_chars = max(int(cfg_model.get("batch_max_chars", 1000)), 4000) if is_nmt else int(cfg_model.get("batch_max_chars", 1000))

        rows = self.db.query_all(
            "SELECT sentence_id, source_text, kind, is_manually_edited FROM sentences "
            "WHERE document_id=? AND page_number=? AND is_manually_edited=0 "
            "AND translation_status IN ('pending','translating','failed') ORDER BY order_index ASC",
            (doc_id, page_number),
        )
        # Auto-preserve pure numeric table rows and (when configured) bibliography entries even for
        # documents parsed before this rule existed — prevents pathological LLM retry storms on numbers/names.
        preserve_refs = bool(cfg_tr.get("preserve_references", True)) if "cfg_tr" in locals() else bool(self.settings.get_group("translation").get("preserve_references", True))
        auto_keep = [
            r for r in rows
            if r["kind"] == "formula"
            or is_dense_numeric_data(r["source_text"])
            or (r["kind"] != "heading" and is_non_sentence_label(r["source_text"]))
            or (r["kind"] != "heading" and is_table_header_list_row(r["source_text"]))
            or (r["kind"] != "heading" and (is_code_config_label(r["source_text"]) or is_pseudocode_statement(r["source_text"])))
            or (r["kind"] != "heading" and is_person_name_list(r["source_text"]))
            or (preserve_refs and r["kind"] != "heading" and looks_like_reference_entry(r["source_text"]))
        ]
        if auto_keep:
            keep_ids = [r["sentence_id"] for r in auto_keep]
            ph = ",".join("?" for _ in keep_ids)
            with self.db.connect(write=True) as conn:
                conn.execute(
                    f"UPDATE sentences SET translation_status='preserved', "
                    f"machine_translation=COALESCE(machine_translation, source_text), "
                    f"final_translation=COALESCE(final_translation, source_text), warning=NULL, updated_at=? "
                    f"WHERE sentence_id IN ({ph}) AND is_manually_edited=0",
                    (utc_now(), *keep_ids),
                )
            keep_set = set(keep_ids)
            rows = [r for r in rows if r["sentence_id"] not in keep_set]
        batches: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []
        chars = 0
        for r in rows:
            ln = len(r["source_text"])
            if current and (len(current) >= max_batch_sent or chars + ln > max_batch_chars):
                batches.append(current)
                current = []
                chars = 0
            current.append(r)
            chars += ln
        if current:
            batches.append(current)

        context_before, context_after, section_title = self._page_context(doc_id, page_number)
        style = cfg_tr.get("style", "academic")

        async def _translate_one_batch(batch: list[dict[str, Any]]) -> str:
            if self._should_abort_task(task_id, doc_id):
                return "paused"

            min_free_mb = int(cfg_model.get("min_free_memory_mb", 650))
            avail_mb = psutil.virtual_memory().available / (1024 * 1024)
            if avail_mb < min_free_mb:
                self._pause_task(
                    task_id, doc_id, "low_memory",
                    f"系统可用内存约 {int(avail_mb)} MB，低于安全阈值（{min_free_mb} MB），已自动暂停翻译以保护系统和已保存数据。",
                )
                return "paused"

            ids = [r["sentence_id"] for r in batch]
            with self.db.connect(write=True) as conn:
                # CAS mark only sentences still not manual and not completed.
                conn.execute(
                    f"UPDATE sentences SET translation_status='translating', updated_at=? "
                    f"WHERE sentence_id IN ({','.join('?' for _ in ids)}) AND is_manually_edited=0 AND translation_status IN ('pending','failed')",
                    (utc_now(), *ids),
                )

            items = [BatchItem(r["sentence_id"], r["source_text"], r["kind"]) for r in batch]
            engine = TranslationEngine(
                self.model_manager.get_translation_provider(),
                prompt_profile=self.model_manager.active_prompt_profile(),
            )

            restart_attempts = 0
            timeout_attempts = 0
            while True:
                if self._should_abort_task(task_id, doc_id):
                    return "paused"
                if not self._begin_op():
                    return "paused"
                try:
                    outputs, failures = await engine.translate_batch(
                        items,
                        context_before=context_before,
                        context_after=context_after,
                        section_title=section_title,
                        style=style,
                        provider_settings={**cfg_model, "plamo_parallelism": self.model_manager.llama_parallelism()},
                    )
                    break
                except ModelError as exc:
                    if exc.kind in ("offline", "crash") and restart_attempts < 3 and not is_nmt:
                        restart_attempts += 1
                        self._model_check_cache = (0.0, False, "")
                        self._emit(
                            "model.recovering",
                            {
                                "message": f"本地模型连接异常，正在进行第 {restart_attempts} 次自动恢复…",
                                "detail": exc.message[:120],
                            },
                        )
                        recovered, rmsg = await self.model_manager.restart_after_crash()
                        if recovered:
                            continue
                    elif exc.kind == "timeout" and timeout_attempts < 1:
                        timeout_attempts += 1
                        continue
                    msg = f"本地模型暂时不可用，翻译已自动暂停（已完成的译文不受影响）。原因：{exc.message}"
                    self._pause_task(task_id, doc_id, "model_offline", msg)
                    return "paused"
                finally:
                    self._end_op()

            # Save all valid outputs through CAS (never overwrites concurrent human edits).
            for out in outputs:
                self.reader_service.save_machine_result(out.sentence_id, out.translation, out.warning)
            for sid, reason in failures.items():
                self.reader_service.save_sentence_failure(sid, reason)
            # Refresh page/document sentence-level counters after EVERY batch so progress never appears
            # frozen during long pages with retries; push live updates to reader and library via SSE.
            now_b = utc_now()
            with self.db.connect(write=True) as conn:
                # Recompute document counters/status atomically so SSE payload carries exact canonical numbers
                # (zero extra HTTP polling needed on clients for real-time progress bars).
                stats_row = recompute_document_stats(conn, doc_id)
                conn.execute(
                    "UPDATE translation_tasks SET heartbeat_at=?, updated_at=? WHERE id=?",
                    (now_b, now_b, task_id),
                )
                pg_stat = conn.execute(
                    "SELECT completed_sentences, sentence_count, status FROM pages WHERE page_id=?",
                    (page_id,),
                ).fetchone()
            doc_brief = _doc_progress_brief(stats_row, task_status="running")
            self._emit(
                "page.updated",
                {
                    "document_id": doc_id,
                    "page_number": page_number,
                    "page_id": page_id,
                    "status": pg_stat["status"] if pg_stat else "translating",
                    "completed_sentences": int(pg_stat["completed_sentences"] or 0) if pg_stat else 0,
                    "sentence_count": int(pg_stat["sentence_count"] or 0) if pg_stat else 0,
                    "partial_batch": True,
                    "doc": doc_brief,
                },
            )
            return "ok"

        # Bounded concurrency (2 in-flight batches max) on >=12GB machines with non-overlapping sentence IDs.
        # Each batch saves via per-sentence CAS and recomputes counters atomically in SQL.
        total_ram_gb = psutil.virtual_memory().total / (1024 ** 3)
        max_conc = int(cfg_model.get("max_concurrency") or 1)
        if total_ram_gb < 12 or is_nmt:
            # NMT engine already parallelizes inside CTranslate2 (inter_threads=2); avoid oversubscribing CPU.
            max_conc = 1
        max_conc = max(1, min(2, max_conc))

        b_idx = 0
        while b_idx < len(batches):
            if self._should_abort_task(task_id, doc_id):
                return "paused"
            min_free_mb = int(cfg_model.get("min_free_memory_mb", 650))
            avail_mb = psutil.virtual_memory().available / (1024 * 1024)
            if avail_mb < min_free_mb:
                self._pause_task(
                    task_id, doc_id, "low_memory",
                    f"系统可用内存约 {int(avail_mb)} MB，低于安全阈值（{min_free_mb} MB），已自动暂停翻译以保护系统和已保存数据。",
                )
                return "paused"
            chunk = batches[b_idx:b_idx + max_conc]
            if len(chunk) == 1:
                results = [await _translate_one_batch(chunk[0])]
            else:
                results = await asyncio.gather(*(_translate_one_batch(b) for b in chunk))
            if any(r == "paused" for r in results):
                return "paused"
            b_idx += len(chunk)

        # Finalize page status honestly based on sentence results.
        now2 = utc_now()
        with self.db.connect(write=True) as conn:
            page_after = conn.execute("SELECT * FROM pages WHERE page_id=?", (page_id,)).fetchone()
            if page_after is None:
                return "break"
            counts = conn.execute(
                "SELECT COUNT(*) AS total, "
                "SUM(CASE WHEN translation_status IN ('completed','preserved') AND final_translation IS NOT NULL THEN 1 ELSE 0 END) AS done, "
                "SUM(CASE WHEN translation_status='failed' AND is_manually_edited=0 THEN 1 ELSE 0 END) AS failed "
                "FROM sentences WHERE page_id=?",
                (page_id,),
            ).fetchone()
            total = int(counts["total"] or 0)
            done = int(counts["done"] or 0)
            failed = int(counts["failed"] or 0)
            if failed == 0 and done >= total:
                p_status = "completed"
                err = None
                comp_at = page_after["completed_at"] or now2
            else:
                p_status = "failed"
                sample_warn = conn.execute(
                    "SELECT warning FROM sentences WHERE page_id=? AND translation_status='failed' AND warning IS NOT NULL LIMIT 1",
                    (page_id,),
                ).fetchone()
                detail = sample_warn["warning"] if sample_warn and sample_warn["warning"] else ""
                err = f"本页有 {failed} 句未翻译成功（已保存 {done} 句可用译文）。{detail[:120]}"
                comp_at = None
            conn.execute(
                "UPDATE pages SET status=?, completed_sentences=?, error_message=?, completed_at=?, updated_at=? WHERE page_id=?",
                (p_status, done, err, comp_at, now2, page_id),
            )
            # If user manually completed other sentences while running, sync count.
            stats_after = recompute_document_stats(conn, doc_id)
            conn.execute(
                "UPDATE translation_tasks SET completed_pages=(SELECT COUNT(*) FROM pages WHERE document_id=? AND status='completed'), "
                "failed_pages=(SELECT COUNT(*) FROM pages WHERE document_id=? AND status='failed'), heartbeat_at=?, updated_at=? WHERE id=?",
                (doc_id, doc_id, now2, now2, task_id),
            )

        self._emit("page.updated", {
            "document_id": doc_id, "page_number": page_number, "page_id": page_id,
            "status": p_status, "partial_batch": False,
            "doc": _doc_progress_brief(stats_after, task_status="running"),
        })
        self._emit("library.changed", {"reason": "page_finished", "document_id": doc_id, "page_number": page_number})
        return "continue"

    def _page_context(self, doc_id: str, page_number: int) -> tuple[str, str, str]:
        prev_rows = self.db.query_all(
            "SELECT source_text FROM sentences WHERE document_id=? AND page_number<? "
            "AND kind IN ('paragraph','list_item','heading') ORDER BY order_index DESC LIMIT 5",
            (doc_id, page_number),
        )
        next_rows = self.db.query_all(
            "SELECT source_text FROM sentences WHERE document_id=? AND page_number>? "
            "AND kind IN ('paragraph','list_item','heading') ORDER BY order_index ASC LIMIT 4",
            (doc_id, page_number),
        )
        heading_row = self.db.query_one(
            "SELECT source_text FROM sentences WHERE document_id=? AND page_number<=? AND kind IN ('heading','title') "
            "ORDER BY page_number DESC, order_index DESC LIMIT 1",
            (doc_id, page_number),
        )
        before = " ".join(r["source_text"] for r in reversed(prev_rows))[-500:]
        after = " ".join(r["source_text"] for r in next_rows)[:450]
        section = heading_row["source_text"][:120] if heading_row else ""
        return before, after, section

    def _finalize_task(self, task_id: str, doc_id: str) -> None:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            stats = recompute_document_stats(conn, doc_id)
            counts = conn.execute(
                "SELECT "
                "SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS comp, "
                "SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS fail, "
                "SUM(CASE WHEN status IN ('pending','translating') THEN 1 ELSE 0 END) AS pend, "
                "COUNT(*) AS total FROM pages WHERE document_id=?",
                (doc_id,),
            ).fetchone()
            comp = int(counts["comp"] or 0)
            fail = int(counts["fail"] or 0)
            pend = int(counts["pend"] or 0)
            total = int(counts["total"] or 0)
            t = conn.execute("SELECT status FROM translation_tasks WHERE id=?", (task_id,)).fetchone()
            if not t:
                return
            if t["status"] == "running":
                if pend > 0:
                    # Maintenance or external change left pending pages: keep queued rather than failing.
                    conn.execute(
                        "UPDATE translation_tasks SET status='queued', updated_at=? WHERE id=?",
                        (now, task_id),
                    )
                    t_status = "queued"
                elif fail > 0:
                    t_status = "failed"
                    last_err = (
                        f"{fail} 页未完全翻译成功（已完成 {comp}/{total} 页）。已完成的译文和人工修改均已保存，"
                        "可点击“重试失败页”继续。"
                    )
                    conn.execute(
                        "UPDATE translation_tasks SET status='failed', last_error=?, finished_at=?, updated_at=? WHERE id=?",
                        (last_err, now, now, task_id),
                    )
                else:
                    t_status = "completed"
                    last_err = None
                    conn.execute(
                        "UPDATE translation_tasks SET status='completed', last_error=NULL, finished_at=?, updated_at=? WHERE id=?",
                        (now, now, task_id),
                    )
            else:
                t_status = t["status"]

            # Document status is governed by sentence-level coverage rules inside recompute_document_stats
            # (>=90% or user-confirmed -> completed; <90% -> needs_review), never forced to 'failed' here.
            stats = recompute_document_stats(conn, doc_id)
            doc_row = conn.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()

        if doc_row:
            s = serialize_document(dict(doc_row))
            s["file_exists"] = self.doc_service.pdf_path_for(dict(doc_row)).is_file()
            self._emit("task.finished", {"document_id": doc_id, "task_id": task_id, "status": t_status})
            self._emit("document.updated", {"document_id": doc_id, "document": s, "reason": "task_finished"})
            self._emit("library.changed", {"reason": "task_finished"})

    # ---------- Explicit task controls & retranslation ----------

    def pause_document(self, doc_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.db.connect(write=True) as conn:
            conn.execute(
                "UPDATE translation_tasks SET status='paused', pause_reason='user', updated_at=? "
                "WHERE document_id=? AND status IN ('queued','running')",
                (now, doc_id),
            )
            stats = recompute_document_stats(conn, doc_id)
        self._emit("task.updated", {"document_id": doc_id, "status": "paused"})
        return serialize_document(stats)

    def resume_document(self, doc_id: str, retry_failed: bool = False) -> dict[str, Any]:
        self.get_active_doc_or_raise(doc_id)
        now = utc_now()
        with self.db.connect(write=True) as conn:
            if retry_failed:
                conn.execute(
                    "UPDATE documents SET completion_confirmed=0 WHERE id=?",
                    (doc_id,),
                )
                conn.execute(
                    "UPDATE pages SET status='pending', error_message=NULL, updated_at=? "
                    "WHERE document_id=? AND status='failed' AND sentence_count>0",
                    (now, doc_id),
                )
                conn.execute(
                    "UPDATE sentences SET translation_status='pending', warning=NULL, updated_at=? "
                    "WHERE document_id=? AND translation_status='failed' AND is_manually_edited=0",
                    (now, doc_id),
                )
            tid = ensure_queued_task(conn, doc_id)
            stats = recompute_document_stats(conn, doc_id)
        self.notify_work_changed()
        self._emit("task.updated", {"document_id": doc_id, "status": "queued", "task_id": tid})
        return serialize_document(stats)

    def get_active_doc_or_raise(self, doc_id: str) -> None:
        row = self.db.query_one("SELECT id FROM documents WHERE id=? AND deleted_at IS NULL", (doc_id,))
        if not row:
            raise AppError(404, "文献不存在或已在回收站。", "DOCUMENT_NOT_FOUND")

    def prioritize_page(self, doc_id: str, page_number: int) -> None:
        self.get_active_doc_or_raise(doc_id)
        now = utc_now()
        with self.db.connect(write=True) as conn:
            row = conn.execute("SELECT page_id, status FROM pages WHERE document_id=? AND page_number=?", (doc_id, page_number)).fetchone()
            if not row:
                raise AppError(404, "页面不存在。", "PAGE_NOT_FOUND")
            conn.execute("UPDATE pages SET priority=0 WHERE document_id=?", (doc_id,))
            conn.execute("UPDATE pages SET priority=100 WHERE page_id=?", (row["page_id"],))
            if row["status"] in ("failed", "pending"):
                conn.execute(
                    "UPDATE sentences SET translation_status='pending' WHERE page_id=? AND is_manually_edited=0 AND translation_status IN ('failed','pending')",
                    (row["page_id"],),
                )
                conn.execute("UPDATE pages SET status='pending', updated_at=? WHERE page_id=?", (now, row["page_id"]))
            ensure_queued_task(conn, doc_id)
            recompute_document_stats(conn, doc_id)
        self.notify_work_changed()

    async def retranslate_sentences_now(
        self,
        doc_id: str,
        sentence_ids: list[str],
        force_replace_manual: bool = False,
    ) -> dict[str, Any]:
        """Immediate retranslation with per-sentence CAS protection.

        Non-manual sentences update machine_translation and final_translation (unless user
        edits during inference). Manual sentences ALWAYS refresh machine_translation, and
        only change final_translation if force_replace_manual=True AND revision unchanged.
        """
        ok, msg = await self.model_manager.ensure_available_for_worker()
        self._model_check_cache = (time.monotonic(), ok, msg)
        if not ok:
            raise AppError(503, msg, "MODEL_UNAVAILABLE")

        placeholders = ",".join("?" for _ in sentence_ids)
        if not sentence_ids:
            return {"updated": 0, "manual_kept": 0, "failed": {}}
        rows = self.db.query_all(
            f"SELECT * FROM sentences WHERE document_id=? AND sentence_id IN ({placeholders}) ORDER BY order_index ASC",
            (doc_id, *sentence_ids),
        )
        if not rows:
            raise AppError(404, "未找到要重新翻译的句子。", "SENTENCES_NOT_FOUND")

        page_number = rows[0]["page_number"]
        start_revs = {r["sentence_id"]: int(r["revision"]) for r in rows}
        cfg_model = self.settings.get_group("model")
        cfg_tr = self.settings.get_group("translation")

        ctx_before, ctx_after, section = self._page_context(doc_id, page_number)
        engine = TranslationEngine(
            self.model_manager.get_translation_provider(),
            prompt_profile=self.model_manager.active_prompt_profile(),
        )

        total_updated = 0
        manual_kept = 0
        all_failures: dict[str, str] = {}

        max_batch = int(cfg_model.get("batch_sentences", 5))
        max_chars = int(cfg_model.get("batch_max_chars", 1000))
        batches: list[list[dict[str, Any]]] = []
        cur: list[dict[str, Any]] = []
        chars = 0
        for r in rows:
            if cur and (len(cur) >= max_batch or chars + len(r["source_text"]) > max_chars):
                batches.append(cur)
                cur, chars = [], 0
            cur.append(r)
            chars += len(r["source_text"])
        if cur:
            batches.append(cur)

        if not self._begin_op():
            raise AppError(503, "应用正在进行数据维护，请稍后重试。", "MAINTENANCE")
        try:
            for batch in batches:
                items = [BatchItem(r["sentence_id"], r["source_text"], r["kind"]) for r in batch]
                outputs, failures = await engine.translate_batch(
                    items,
                    context_before=ctx_before,
                    context_after=ctx_after,
                    section_title=section,
                    style=cfg_tr.get("style", "academic"),
                    provider_settings={**cfg_model, "plamo_parallelism": self.model_manager.llama_parallelism()},
                )
                all_failures.update(failures)
                for out in outputs:
                    _, outcome = self.reader_service.save_machine_result(
                        out.sentence_id,
                        out.translation,
                        out.warning,
                        force_replace_manual=force_replace_manual,
                        expected_revision=start_revs.get(out.sentence_id),
                    )
                    if outcome == "updated":
                        total_updated += 1
                    elif outcome == "manual_kept":
                        manual_kept += 1
                for sid, reason in failures.items():
                    self.reader_service.save_sentence_failure(sid, reason)
        except ModelError as exc:
            raise AppError(503, f"重新翻译失败：{exc.message}（原有译文已保留）", "RETRANSLATE_FAILED") from exc
        finally:
            self._end_op()

        now = utc_now()
        with self.db.connect(write=True) as conn:
            page_row = conn.execute(
                "SELECT page_id FROM pages WHERE document_id=? AND page_number=?", (doc_id, page_number)
            ).fetchone()
            if page_row:
                self.reader_service._finalize_page_if_ready(conn, doc_id, page_row["page_id"])
            recompute_document_stats(conn, doc_id)

        self._emit("page.updated", {"document_id": doc_id, "page_number": page_number, "status": "retranslated", "sentence_ids": list(sentence_ids)})
        return {"updated": total_updated, "manual_kept": manual_kept, "failed": all_failures}
