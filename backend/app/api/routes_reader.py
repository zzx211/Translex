from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Body
from fastapi.responses import FileResponse, Response

from ..schemas import (
    GroupEditRequest,
    HistoryRestoreRequest,
    MergeRequest,
    PageRetranslateRequest,
    ReadingPositionRequest,
    ReparseRequest,
    ResetAlignmentRequest,
    SentenceRetranslateRequest,
    SentenceUpdate,
    SplitRequest,
)
import asyncio

from ..utils import AppError, utc_now
from .deps import get_doc_service, get_layout_service, get_reader_service, get_worker

router = APIRouter()


@router.get("/documents/{doc_id}/pages")
async def list_pages_summary(doc_id: str, reader=Depends(get_reader_service)):
    return {"items": reader.list_page_summaries(doc_id)}


@router.get("/documents/{doc_id}/pages/{page_number}")
async def get_page(
    doc_id: str,
    page_number: int,
    lite: bool = Query(False),
    reader=Depends(get_reader_service),
    doc_service=Depends(get_doc_service),
    layout=Depends(get_layout_service),
):
    if lite:
        result, sb, lmeta = await asyncio.gather(
            asyncio.to_thread(reader.get_page, doc_id, page_number),
            asyncio.to_thread(doc_service.page_sentence_bboxes, doc_id, page_number),
            asyncio.to_thread(layout.get_page_meta, doc_id, page_number, False),
        )
        result["sentence_bboxes"] = sb
        result["text_spans"] = []
        result["links"] = []
        result["translated_boxes"] = lmeta["boxes"]
        result["figure_labels"] = lmeta["figure_labels"]
        result["layout_flags"] = {"ocr_running": lmeta["ocr_running"], "ocr_done": lmeta["ocr_done"], "ocr_needed": lmeta["ocr_needed"]}
        return result
    result = await asyncio.to_thread(reader.get_page, doc_id, page_number)
    result["sentence_bboxes"] = await asyncio.to_thread(doc_service.page_sentence_bboxes, doc_id, page_number)
    extra_tl = await asyncio.to_thread(doc_service.page_text_spans_and_links, doc_id, page_number)
    result["text_spans"] = extra_tl["text_spans"]
    result["links"] = extra_tl["links"]
    lmeta = await asyncio.to_thread(layout.get_page_meta, doc_id, page_number)
    result["translated_boxes"] = lmeta["boxes"]
    result["figure_labels"] = lmeta["figure_labels"]
    result["layout_flags"] = {"ocr_running": lmeta["ocr_running"], "ocr_done": lmeta["ocr_done"], "ocr_needed": lmeta["ocr_needed"]}
    return result


@router.get("/documents/{doc_id}/translated-vector-pdf/status")
async def get_translated_vector_pdf_status(
    doc_id: str,
    layout=Depends(get_layout_service),
):
    return await asyncio.to_thread(layout.has_full_translated_vector_pdf, doc_id)


@router.get("/documents/{doc_id}/translated-vector-pdf")
async def get_translated_vector_pdf(
    doc_id: str,
    mode: str = Query("full"),
    layout=Depends(get_layout_service),
):
    if mode == "preview":
        path, etag, page_count, preview_pages, is_full = await asyncio.to_thread(layout.build_translated_vector_pdf_preview, doc_id)
        if not is_full:
            await layout.ensure_full_vector_pdf_async(doc_id)
        return FileResponse(
            str(path),
            media_type="application/pdf",
            headers={
                "ETag": etag,
                "X-Page-Count": str(page_count),
                "X-Preview-Pages": str(preview_pages),
                "X-Is-Full": "1" if is_full else "0",
                "Cache-Control": "private, max-age=3600",
                "Content-Disposition": f'inline; filename="{doc_id[:12]}-translated-preview.pdf"',
            },
        )
    path, etag, page_count, _ = await asyncio.to_thread(layout.build_translated_vector_pdf, doc_id)
    return FileResponse(
        str(path),
        media_type="application/pdf",
        headers={
            "ETag": etag,
            "X-Page-Count": str(page_count),
            "X-Preview-Pages": str(page_count),
            "X-Is-Full": "1",
            "Cache-Control": "private, max-age=3600",
            "Content-Disposition": f'inline; filename="{doc_id[:12]}-translated-vector.pdf"',
        },
    )


@router.get("/documents/{doc_id}/translated-vector-page/{page_number}")
async def get_translated_vector_page_pdf(
    doc_id: str,
    page_number: int,
    layout=Depends(get_layout_service),
):
    data, etag = await asyncio.to_thread(layout.build_translated_vector_page, doc_id, page_number)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "ETag": etag,
            "Cache-Control": "no-store",
            "Content-Disposition": f'inline; filename="{doc_id[:12]}-p{page_number}-vector.pdf"',
        },
    )


@router.get("/documents/{doc_id}/translated-pages/{page_number}/image")
async def get_translated_page_image(
    doc_id: str,
    page_number: int,
    dpi: int = Query(160, ge=72, le=320),
    layout=Depends(get_layout_service),
):
    data, etag, _ = await layout.render_translated_page_image(doc_id, page_number, dpi)
    return Response(content=data, media_type="image/jpeg", headers={"ETag": etag, "Cache-Control": "private, max-age=3600"})


@router.post("/documents/{doc_id}/translated-pages/{page_number}/ocr")
async def trigger_page_ocr(
    doc_id: str,
    page_number: int,
    layout=Depends(get_layout_service),
):
    # Clear done marker so explicit retry re-runs OCR on this page.
    layout._mark_ocr_force = True
    with layout.db.connect(write=True) as conn:
        conn.execute("DELETE FROM app_settings WHERE key=?", (f"ocr_done:{doc_id}:{page_number}",))
    started = layout.schedule_ocr_for_page(doc_id, page_number)
    return {"started": started, "page_number": page_number}


@router.patch("/documents/{doc_id}/figure-labels/{label_id}")
async def update_figure_label(
    doc_id: str,
    label_id: str,
    payload: dict = Body(...),
    layout=Depends(get_layout_service),
):
    return layout.update_figure_label(label_id, str(payload.get("text") or ""))


@router.get("/documents/{doc_id}/search")
async def search_document(
    doc_id: str,
    q: str = Query(""),
    limit: int = Query(60, ge=1, le=200),
    reader=Depends(get_reader_service),
):
    return reader.search_document(doc_id, q, limit=limit)


@router.patch("/documents/{doc_id}/reading-position")
async def save_reading_position(
    doc_id: str, body: ReadingPositionRequest, reader=Depends(get_reader_service)
):
    return reader.save_reading_position(
        doc_id,
        body.page_number,
        scroll_ratio=body.scroll_ratio,
        client_session_id=body.client_session_id,
        duration_delta=body.duration_delta,
    )


@router.patch("/sentences/{sentence_id}")
async def update_sentence(
    sentence_id: str, body: SentenceUpdate, reader=Depends(get_reader_service)
):
    return reader.update_sentence_translation(
        sentence_id, body.text, base_revision=body.base_revision
    )


@router.post("/sentences/{sentence_id}/undo")
async def undo_sentence(sentence_id: str, reader=Depends(get_reader_service)):
    return reader.undo_sentence(sentence_id)


@router.post("/sentences/{sentence_id}/restore-machine")
async def restore_machine(sentence_id: str, reader=Depends(get_reader_service)):
    return reader.restore_machine(sentence_id)


@router.get("/sentences/{sentence_id}/history")
async def sentence_history(
    sentence_id: str, limit: int = Query(50, ge=1, le=200), reader=Depends(get_reader_service)
):
    return {"items": reader.get_history(sentence_id, limit=limit)}


@router.post("/sentences/{sentence_id}/history/restore")
async def restore_history(
    sentence_id: str, body: HistoryRestoreRequest, reader=Depends(get_reader_service)
):
    return reader.restore_history_version(sentence_id, body.history_id)


@router.post("/sentences/{sentence_id}/retranslate")
async def retranslate_sentence(
    sentence_id: str,
    body: SentenceRetranslateRequest | None = None,
    reader=Depends(get_reader_service),
    worker=Depends(get_worker),
):
    import asyncio

    row = reader.get_sentence(sentence_id)
    if not row:
        raise AppError(404, "句子不存在。", "SENTENCE_NOT_FOUND")
    replace_manual = body.replace_manual if body else False
    background = bool(body.background) if body else False
    doc_id = row["document_id"]
    page_number = int(row["page_number"])

    if not background:
        # Default synchronous behavior preserved for web clients and existing API consumers.
        result = await worker.retranslate_sentences_now(
            doc_id, [sentence_id], force_replace_manual=replace_manual
        )
        fresh = reader.get_sentence(sentence_id)
        return {"sentence": fresh, "result": result}

    # Non-blocking mode: queue immediately, run via tracked background job (cancelled cleanly on shutdown),
    # stream completion via SSE page.updated and apply per-sentence CAS on save.
    inflight: set[str] = getattr(worker, "_retranslating_sentence_ids", None) or set()
    worker._retranslating_sentence_ids = inflight
    if sentence_id in inflight:
        return {"started": True, "already_running": True, "sentence_id": sentence_id, "page_number": page_number}
    inflight.add(sentence_id)
    worker._emit(
        "page.updated",
        {"document_id": doc_id, "page_number": page_number, "status": "retranslate_queued", "sentence_ids": [sentence_id], "partial_batch": True},
    )

    async def _bg_sentence_job() -> None:
        try:
            await worker.retranslate_sentences_now(
                doc_id, [sentence_id], force_replace_manual=replace_manual
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = exc.message if isinstance(exc, AppError) else str(exc)[:160]
            worker._emit(
                "page.updated",
                {
                    "document_id": doc_id,
                    "page_number": page_number,
                    "status": "retranslate_error",
                    "sentence_ids": [sentence_id],
                    "message": message,
                    "partial_batch": True,
                },
            )
        finally:
            inflight.discard(sentence_id)

    task = asyncio.create_task(_bg_sentence_job())
    worker._explicit_jobs.add(task)
    task.add_done_callback(worker._explicit_jobs.discard)
    return {"started": True, "sentence_id": sentence_id, "page_number": page_number}


@router.post("/documents/{doc_id}/pages/{page_number}/retranslate", status_code=202)
async def retranslate_page(
    doc_id: str,
    page_number: int,
    body: PageRetranslateRequest | None = None,
    request: Request = None,
    worker=Depends(get_worker),
):
    import asyncio

    include_manual = body.include_manual if body else False
    data = reader_page_ids(request, doc_id, page_number)
    ids = data["sentence_ids"]
    if not ids:
        raise AppError(400, "本页暂无可翻译的句子。", "NO_SENTENCES_ON_PAGE")

    pages_inflight: set[tuple[str, int]] = getattr(worker, "_retranslating_pages", None) or set()
    worker._retranslating_pages = pages_inflight
    key = (doc_id, page_number)
    if key in pages_inflight:
        return {"started": True, "already_running": True, "sentence_count": len(ids), "include_manual": include_manual}
    pages_inflight.add(key)

    # Run per-batch in background so HTTP responds immediately and SSE streams incremental progress.
    # Never spin forever on status='translating' (a stale/transient status must not deadlock page retranslation).
    async def job():
        try:
            with worker.db.connect(write=True) as conn:
                pg = conn.execute(
                    "SELECT page_id, status FROM pages WHERE document_id=? AND page_number=?",
                    (doc_id, page_number),
                ).fetchone()
                if pg:
                    conn.execute(
                        "UPDATE pages SET status='translating', updated_at=? WHERE document_id=? AND page_number=?",
                        (utc_now(), doc_id, page_number),
                    )
            worker._emit("page.status", {"document_id": doc_id, "page_number": page_number, "status": "translating", "partial_batch": True})

            batch_size = max(1, int(worker.settings.get_group("model").get("batch_sentences", 5)))
            for i in range(0, len(ids), batch_size):
                if worker.maintenance_mode or worker._stop.is_set():
                    break
                await worker.retranslate_sentences_now(
                    doc_id, ids[i : i + batch_size], force_replace_manual=include_manual
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            message = exc.message if isinstance(exc, AppError) else str(exc)[:160]
            worker._emit(
                "page.retranslate_error",
                {"document_id": doc_id, "page_number": page_number, "message": message},
            )
            worker._emit(
                "page.updated",
                {"document_id": doc_id, "page_number": page_number, "status": "retranslate_error", "message": message, "partial_batch": True},
            )
        finally:
            pages_inflight.discard(key)
            from ..services.document_service import recompute_document_stats

            with worker.db.connect(write=True) as conn:
                pg = conn.execute(
                    "SELECT page_id, status FROM pages WHERE document_id=? AND page_number=?",
                    (doc_id, page_number),
                ).fetchone()
                if pg and pg["status"] == "translating":
                    worker.reader_service._finalize_page_if_ready(conn, doc_id, pg["page_id"])
                    pg2 = conn.execute("SELECT status FROM pages WHERE page_id=?", (pg["page_id"],)).fetchone()
                    if pg2 and pg2["status"] == "translating":
                        # Still incomplete due to failures or early break; reconcile honestly.
                        conn.execute(
                            "UPDATE pages SET status=CASE WHEN EXISTS (SELECT 1 FROM sentences WHERE page_id=? AND translation_status='failed' AND is_manually_edited=0) THEN 'failed' ELSE 'pending' END, updated_at=? WHERE page_id=?",
                            (pg["page_id"], utc_now(), pg["page_id"]),
                        )
                recompute_document_stats(conn, doc_id)
            worker._emit("page.updated", {"document_id": doc_id, "page_number": page_number, "status": "done"})
            worker.notify_work_changed()

    task = asyncio.create_task(job())
    worker._explicit_jobs.add(task)
    task.add_done_callback(worker._explicit_jobs.discard)
    return {"started": True, "sentence_count": len(ids), "include_manual": include_manual}


def reader_page_ids(request: Request, doc_id: str, page_number: int) -> dict:
    reader = request.app.state.reader_service
    data = reader.get_page(doc_id, page_number)
    ids: list[str] = []
    for item in data["items"]:
        for sid in item["sentence_ids"]:
            if sid not in ids:
                ids.append(sid)
    return {"sentence_ids": ids}


@router.post("/documents/{doc_id}/alignments/merge")
async def merge_alignment(doc_id: str, body: MergeRequest, reader=Depends(get_reader_service)):
    return reader.merge_sentences(doc_id, body.sentence_ids)


@router.post("/documents/{doc_id}/alignments/{group_id}/split")
async def split_alignment(
    doc_id: str, group_id: str, body: SplitRequest, reader=Depends(get_reader_service)
):
    return reader.split_group(doc_id, group_id, body.parts)


@router.patch("/documents/{doc_id}/alignments/{group_id}")
async def edit_group_alignment(
    doc_id: str, group_id: str, body: GroupEditRequest, reader=Depends(get_reader_service)
):
    return reader.edit_group_translation(group_id, body.text)


@router.post("/documents/{doc_id}/alignments/{group_id}/undo")
async def undo_group_alignment(doc_id: str, group_id: str, reader=Depends(get_reader_service)):
    return reader.undo_group_edit(group_id)


@router.get("/documents/{doc_id}/alignments/{group_id}/history")
async def group_alignment_history(doc_id: str, group_id: str, reader=Depends(get_reader_service)):
    return reader.get_group_history(group_id)


@router.post("/documents/{doc_id}/alignments/reset")
async def reset_alignment(
    doc_id: str, body: ResetAlignmentRequest, reader=Depends(get_reader_service)
):
    return reader.reset_page_alignment(doc_id, body.group_id, body.sentence_ids)


@router.post("/documents/{doc_id}/task/pause")
async def pause_task(doc_id: str, worker=Depends(get_worker)):
    return worker.pause_document(doc_id)


@router.post("/documents/{doc_id}/task/resume")
async def resume_task(doc_id: str, worker=Depends(get_worker)):
    return worker.resume_document(doc_id, retry_failed=False)


@router.post("/documents/{doc_id}/confirm-completion")
async def confirm_document_completion(
    doc_id: str,
    payload: dict | None = Body(None),
    doc_service=Depends(get_doc_service),
):
    confirmed = True
    if isinstance(payload, dict) and payload.get("confirmed") is False:
        confirmed = False
    return doc_service.confirm_completion(doc_id, confirmed=confirmed)


@router.post("/documents/{doc_id}/task/retry")
async def retry_task(doc_id: str, worker=Depends(get_worker)):
    return worker.resume_document(doc_id, retry_failed=True)


@router.post("/documents/{doc_id}/pages/{page_number}/prioritize")
async def prioritize_page(doc_id: str, page_number: int, worker=Depends(get_worker)):
    worker.prioritize_page(doc_id, page_number)
    return {"ok": True, "page_number": page_number}


@router.get("/tasks/active")
async def active_tasks(worker=Depends(get_worker)):
    return {
        "items": worker.db.query_all(
            "SELECT t.id, t.document_id, d.title, t.status, t.pause_reason, t.current_page, "
            "t.last_error, d.page_count, d.completed_pages, d.failed_pages "
            "FROM translation_tasks t JOIN documents d ON d.id=t.document_id "
            "WHERE t.status IN ('queued','running','paused') AND d.deleted_at IS NULL "
            "ORDER BY t.updated_at DESC LIMIT 20"
        )
    }
