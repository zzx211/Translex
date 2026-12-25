from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse, Response

import platform
from ..config import APP_VERSION, supports_local_llama
from ..schemas import (
    BackupFilenameRequest,
    ModelInstallRequest,
    ModelSwitchRequest,
    MigrationRequest,
    SettingsPatch,
)
from ..utils import AppError, json_dumps
from .deps import (
    get_broker,
    get_data_manager,
    get_doc_service,
    get_model_manager,
    get_settings,
    get_worker,
    get_export_service,
    get_ocr_service,
    get_layout_service,
)
from ..services.exporter import content_disposition_header
from ..services.providers import ModelError, OpenAICompatibleLocalProvider, validate_remote_http_url

router = APIRouter()


@router.get("/health")
async def health(request: Request):
    dm = get_data_manager(request)
    return {
        "ok": not dm.maintenance_active,
        "maintenance": dm.maintenance_active,
        "version": APP_VERSION,
        "name": "Academic Translator",
        "platform": "macOS",
    }


# ---------- Model management ----------

@router.get("/model/status")
async def model_status(
    external: bool = Query(False), model_manager=Depends(get_model_manager)
):
    return await model_manager.get_status(check_external=external)


@router.post("/model/install", status_code=202)
async def install_model(
    body: ModelInstallRequest | None = None, model_manager=Depends(get_model_manager)
):
    key = body.model_key if body else None
    return model_manager.start_install(key)


@router.post("/model/install-runtime", status_code=202)
async def install_runtime(model_manager=Depends(get_model_manager)):
    return model_manager.start_install(None, install_runtime_only=True)


@router.post("/model/cancel-install")
async def cancel_install(model_manager=Depends(get_model_manager)):
    return {"cancelled": model_manager.cancel_install()}


@router.post("/model/switch", status_code=202)
async def switch_model(body: ModelSwitchRequest, model_manager=Depends(get_model_manager)):
    return model_manager.start_switch_model(body.model_key)


@router.post("/model/start")
async def start_model(model_manager=Depends(get_model_manager), worker=Depends(get_worker)):
    result = await model_manager.start_server()
    await worker.notify_model_ready()
    return result


@router.post("/model/stop")
async def stop_model(model_manager=Depends(get_model_manager)):
    return await model_manager.stop_server()


@router.post("/model/test")
async def test_model(model_manager=Depends(get_model_manager), worker=Depends(get_worker)):
    ok, msg = await model_manager.ensure_available_for_worker()
    if not ok:
        return {"ok": False, "message": msg}
    result = await model_manager.run_self_test()
    if result.get("ok"):
        await worker.notify_model_ready()
    return result


@router.post("/model/external-probe")
async def probe_external_api(payload: dict | None = Body(None), settings=Depends(get_settings)):
    """Test third-party OpenAI-compatible connectivity (optionally with unsaved form values).

    Does NOT start local llama model. Never returns plaintext API key.
    """
    cfg = settings.get_group("model")
    body_d = payload or {}
    url = str(body_d.get("base_url") or cfg.get("external_base_url") or "").strip()
    model_name = str(body_d.get("model") or cfg.get("external_model") or "").strip()
    key_in = body_d.get("api_key")
    if body_d.get("clear_api_key") is True:
        key_val = None
    elif isinstance(key_in, str) and key_in.strip():
        key_val = key_in.strip()
    else:
        key_val = cfg.get("external_api_key") or None

    try:
        base_url = validate_remote_http_url(url)
    except ModelError as exc:
        return {"ok": False, "reachable": False, "model_present": False, "models": [], "message": exc.message}
    if not model_name:
        return {"ok": False, "reachable": False, "model_present": False, "models": [], "message": "请填写第三方模型名称。"}

    p = OpenAICompatibleLocalProvider(base_url, model=model_name, api_key=key_val, allow_remote=True, label="第三方 API")
    try:
        h = await p.health_check()
    finally:
        await p.close()
    models = h.get("models") or []
    reachable = bool(h.get("reachable"))
    model_present = reachable and ((not models) or model_name in models)
    if not reachable:
        msg = f"无法连接第三方 API：{h.get('detail') or '连接超时或被拒绝'}。"
    elif not model_present:
        msg = f"连接成功，但模型列表中未找到 {model_name}（可用：{'、'.join(models[:8])}）。"
    else:
        msg = f"连接成功，模型 {model_name} 可用。"
    return {
        "ok": model_present,
        "reachable": reachable,
        "model_present": model_present,
        "models": models,
        "model": model_name,
        "base_url": base_url,
        "message": msg,
    }


@router.post("/nmt/install", status_code=202)
async def install_nmt_model(
    auto_stop_llama: bool = Query(True),
    settings=Depends(get_settings),
    model_manager=Depends(get_model_manager),
    worker=Depends(get_worker),
):
    """Download OPUS-MT CTranslate2 int8 model (~80MB) and make local NMT the active provider."""
    settings.update_public({"model": {"provider": "ct2_nmt"}})
    worker._model_check_cache = (0.0, False, "")
    # Stop local llama BEFORE starting install task unless user explicitly chose 保留运行.
    if auto_stop_llama:
        await model_manager.stop_server(manual=False)
    res = model_manager.start_nmt_install(auto_stop_llama=auto_stop_llama)
    if getattr(worker, "_wake", None) is not None:
        worker._wake.set()
    return res


@router.post("/nmt/cancel-install")
async def cancel_nmt_install(model_manager=Depends(get_model_manager)):
    return {"cancelled": model_manager.cancel_nmt_install()}


# ---------- Settings ----------

@router.get("/settings")
async def get_settings_route(request: Request, settings=Depends(get_settings)):
    return {
        "settings": settings.get_public(),
        "app": {
            "version": APP_VERSION,
            "onboarding_completed": bool(settings.get_app_flag("onboarding_completed", False)),
            "data_dir": str(request.app.state.config.paths.root),
            "platform": "macOS",
            "arch": platform.machine(),
            "supports_llama": supports_local_llama(),
        },
    }


@router.put("/settings")
async def update_settings(
    body: SettingsPatch,
    auto_stop_llama: bool = Query(True),
    settings=Depends(get_settings),
    model_manager=Depends(get_model_manager),
    worker=Depends(get_worker),
):
    patch = body.model_dump(exclude_unset=True)
    old_provider = settings.get_group("model").get("provider")
    updated = settings.update_public(patch)
    new_provider = settings.get_group("model").get("provider")

    # Invalidate worker model-check cache and external health cache so new config applies immediately.
    worker._model_check_cache = (0.0, False, "")
    model_manager._last_ext_health = (0.0, ("", "", ""), {})

    if new_provider == "external_api":
        # External API always releases local translation llama (independent of OCR model choice).
        await model_manager.stop_server(manual=False)
        if getattr(worker, "_wake", None) is not None:
            worker._wake.set()
    elif new_provider == "ct2_nmt" and auto_stop_llama and old_provider != "ct2_nmt":
        # Default behavior stops llama; native dialog passes auto_stop_llama=false when user chooses 保留运行.
        await model_manager.stop_server(manual=False)
        if getattr(worker, "_wake", None) is not None:
            worker._wake.set()
    elif new_provider == "llama_cpp" and old_provider != "llama_cpp":
        # Switching back to built-in local model re-enables on-demand local model start.
        model_manager.user_stopped_manually = False

    return {"settings": updated, "saved_at": True}


@router.post("/settings/onboarding/complete")
async def complete_onboarding(settings=Depends(get_settings)):
    settings.set_app_flag("onboarding_completed", True)
    return {"onboarding_completed": True}


# ---------- Data management ----------

@router.get("/data/storage")
async def data_storage(dm=Depends(get_data_manager)):
    return dm.storage_info()


@router.post("/data/reveal")
async def data_reveal(dm=Depends(get_data_manager)):
    dm.reveal_in_finder()
    return {"opened": True}


@router.post("/data/clear-export-cache")
async def clear_export_cache(dm=Depends(get_data_manager)):
    return dm.clear_export_cache()


@router.get("/data/backups")
async def list_backups(dm=Depends(get_data_manager)):
    return {"items": dm.list_backups()}


@router.post("/data/backups", status_code=201)
async def create_backup(dm=Depends(get_data_manager)):
    return await dm.create_backup()


@router.get("/data/backups/{filename}/download")
async def download_backup(filename: str, dm=Depends(get_data_manager)):
    p = dm.resolve_backup_file(filename)
    return FileResponse(
        str(p),
        media_type="application/zip",
        headers={"Content-Disposition": content_disposition_header(p.name)},
    )


@router.post("/data/backups/verify")
async def verify_backup(body: BackupFilenameRequest, dm=Depends(get_data_manager)):
    return await dm.verify_backup(filename=body.filename)


@router.post("/data/backups/restore")
async def restore_backup_json(body: BackupFilenameRequest, dm=Depends(get_data_manager)):
    return await dm.restore_backup(filename=body.filename)


@router.post("/data/backups/upload-verify")
async def verify_backup_upload(file: UploadFile = File(...), dm=Depends(get_data_manager)):
    return await dm.verify_backup(upload_file=file)


@router.post("/data/backups/upload-restore")
async def restore_backup_upload(file: UploadFile = File(...), dm=Depends(get_data_manager)):
    return await dm.restore_backup(upload_file=file)


@router.post("/data/migrate")
async def migrate_data(body: MigrationRequest, dm=Depends(get_data_manager)):
    return await dm.migrate_data_directory(body.target_dir, include_models=body.include_models, trash_old=body.trash_old)


# ---------- Export ----------

@router.get("/ocr/runtime/status")
async def ocr_runtime_status(
    layout=Depends(get_layout_service),
    ocr=Depends(get_ocr_service),
):
    policy = layout.effective_ocr_policy()
    glm_st = ocr.status()
    st = layout.ocr_runtime.status()
    st["policy"] = policy
    st["glm"] = {
        "installed": glm_st.get("installed", False),
        "running": glm_st.get("running", False),
        "state": glm_st.get("state", "not_installed"),
        "download": glm_st.get("download", {}),
    }
    return st


@router.post("/ocr/runtime/install")
async def ocr_runtime_install(layout=Depends(get_layout_service)):
    return layout.ocr_runtime.start_install(broker=layout.broker)


@router.post("/ocr/runtime/cancel")
async def ocr_runtime_cancel(layout=Depends(get_layout_service)):
    return layout.ocr_runtime.cancel()


@router.get("/model/ocr/status")
async def ocr_status(ocr=Depends(get_ocr_service)):
    return ocr.status()


@router.post("/model/ocr/install")
async def ocr_install(ocr=Depends(get_ocr_service)):
    st = ocr.status()
    if st.get("supported") is False:
        raise AppError(400, "当前 Intel 精简版未启用此扩展组件。", "LLAMA_NOT_SUPPORTED")
    if st["installed"]:
        return {"started": False, "installed": True, "status": st}
    asyncio.create_task(ocr.ensure_downloaded())
    return {"started": True, "installed": False}


@router.post("/model/ocr/stop")
async def ocr_stop_server(ocr=Depends(get_ocr_service)):
    """Stop ONLY the GLM-OCR model process (never touches the translation llama server)."""
    await ocr.stop_server()
    return ocr.status()


@router.post("/model/ocr/cancel-download")
async def ocr_cancel_download(ocr=Depends(get_ocr_service)):
    return {"cancelled": ocr.cancel_download()}


@router.post("/model/ocr/test")
async def ocr_test(ocr=Depends(get_ocr_service)):
    import base64, io
    from PIL import Image, ImageDraw, ImageFont

    await ocr.ensure_downloaded()
    font = ImageFont.load_default(size=34)
    img = Image.new("RGB", (760, 120), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.rectangle((2, 2, 757, 117), outline=(60, 120, 80), width=3)
    d.text((36, 38), "Deep Network Pre-trained", fill=(0, 0, 0), font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    text = await ocr.recognize_text(buf.getvalue())
    return {"ok": bool(text), "engine": "GLM-OCR Q8_0", "sample_source": "Deep Network Pre-trained", "sample_text": text, "status": ocr.status()}


@router.get("/documents/{doc_id}/export/layout-pdf")
async def export_layout_dual_pdf(
    doc_id: str,
    start_page: int | None = Query(None),
    end_page: int | None = Query(None),
    layout=Depends(get_layout_service),
):
    doc_row = await asyncio.to_thread(layout.doc_service.get_row, doc_id, False)
    pc = max(1, int(doc_row.get("page_count") or 1))
    sp = max(1, min(start_page or 1, pc))
    ep = max(sp, min(end_page or pc, pc))
    data = await asyncio.to_thread(layout.build_dual_layout_pdf, doc_id, sp, ep)
    fname = f"{(doc_row.get('title') or 'paper')[:40]}-layout-bilingual-p{sp}-{ep}.pdf".replace("/", "_")
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": content_disposition_header(fname)},
    )


@router.get("/documents/{doc_id}/export")
async def export_document(
    doc_id: str,
    format: str = Query("pdf"),
    mode: str = Query("bilingual"),
    start_page: int | None = Query(None),
    end_page: int | None = Query(None),
    include_untranslated: bool = Query(True),
    export_service=Depends(get_export_service),
):
    path, filename, media = await asyncio.to_thread(
        export_service.export,
        doc_id,
        format,
        mode,
        start_page,
        end_page,
        include_untranslated,
    )
    return FileResponse(
        str(path),
        media_type=media,
        headers={"Content-Disposition": content_disposition_header(filename)},
    )


# ---------- Server-Sent Events ----------

@router.get("/events")
async def sse_events(request: Request, broker=Depends(get_broker)):
    queue = await broker.subscribe(maxsize=256)

    async def stream():
        try:
            yield "retry: 3000\n\n"
            yield f"event: hello\ndata: {json_dumps({'type': 'hello', 'maintenance': request.app.state.data_manager.maintenance_active})}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    message = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield message
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            await broker.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/diagnostics/translation-issues")
async def get_translation_issues(doc_service=Depends(get_doc_service)):
    """Non-intrusive diagnostics for Settings -> Advanced: per-document incomplete-sentence reasons,
    failed-page messages, last task error and filtered recent backend log lines (read-only)."""
    import re as _re

    db = doc_service.db
    rows = db.query_all(
        "SELECT d.id, d.title, d.status, d.parse_status, d.total_sentences, d.translated_sentences, "
        "d.completed_pages, d.page_count, d.completion_confirmed, d.updated_at, "
        "(SELECT last_error FROM translation_tasks t WHERE t.document_id=d.id ORDER BY created_at DESC LIMIT 1) AS last_task_error, "
        "(SELECT status FROM translation_tasks t WHERE t.document_id=d.id ORDER BY created_at DESC LIMIT 1) AS last_task_status "
        "FROM documents d WHERE d.deleted_at IS NULL AND d.total_sentences > 0 "
        "AND (d.translated_sentences < d.total_sentences OR d.status = 'failed') "
        "ORDER BY d.updated_at DESC LIMIT 30"
    )
    items: list[dict] = []
    for r in rows:
        sents = db.query_all(
            "SELECT page_number, source_text, translation_status, retry_count, warning FROM sentences "
            "WHERE document_id=? AND NOT (translation_status IN ('completed','preserved') AND final_translation IS NOT NULL) "
            "ORDER BY order_index ASC LIMIT 8",
            (r["id"],),
        )
        pg_errs = db.query_all(
            "SELECT page_number, error_message FROM pages WHERE document_id=? AND error_message IS NOT NULL AND error_message != '' "
            "ORDER BY page_number ASC LIMIT 12",
            (r["id"],),
        )
        total_s = int(r["total_sentences"] or 0)
        done_s = int(r["translated_sentences"] or 0)
        cov = round((done_s / total_s) * 100.0, 2) if total_s else 100.0
        confirmed = bool(r["completion_confirmed"])
        st = "completed" if (r["status"] == "completed" or confirmed or cov >= 90.0) else "needs_review"
        reasons: list[str] = []
        for s in sents:
            w = (s["warning"] or "").strip()
            if w and w not in reasons:
                reasons.append(w)
        items.append({
            "id": r["id"],
            "title": r["title"],
            "status": st,
            "status_label": "已完成" if st == "completed" else "待确认",
            "total_sentences": total_s,
            "translated_sentences": done_s,
            "incomplete_sentences": max(0, total_s - done_s),
            "sentence_coverage": cov,
            "completed_pages": r["completed_pages"],
            "page_count": r["page_count"],
            "reasons": reasons,
            "sample_sentences": [
                {
                    "page": s["page_number"],
                    "source_text": (s["source_text"] or "")[:300],
                    "translation_status": s["translation_status"],
                    "retry_count": s["retry_count"],
                    "warning": (s["warning"] or "")[:400],
                }
                for s in sents
            ],
            "page_errors": [{"page": p["page_number"], "error": (p["error_message"] or "")[:500]} for p in pg_errs],
            "last_task_error": (r["last_task_error"] or "")[:500] if r["last_task_error"] else None,
            "last_task_status": r["last_task_status"],
            "updated_at": r["updated_at"],
        })

    log_files = [
        db.path.parent / "logs" / "backend.log",
        Path.home() / ".academic-translator" / "server.out.log",
    ]
    log_lines: list[str] = []
    read_paths: list[str] = []
    err_re = _re.compile(r"error|exception|traceback|失败|未通过|warning", _re.I)
    for lp in log_files:
        try:
            if not lp.is_file():
                continue
            read_paths.append(str(lp))
            size = lp.stat().st_size
            with lp.open("rb") as f:
                f.seek(max(0, size - 262144))
                raw_tail = f.read().decode("utf-8", errors="replace")
            for line in raw_tail.splitlines():
                line_s = line.strip()
                if line_s and err_re.search(line_s):
                    log_lines.append(line_s[:300])
        except Exception:
            continue
    log_lines = log_lines[-40:]
    return {
        "items": items,
        "log_lines": log_lines,
        "log_files_read": read_paths,
        "rule_note": "句级覆盖率≥98%或90%–98%均显示为已完成（90%–98%的未成功句原因记录在此页）；低于90%未确认显示为待确认。",
    }
