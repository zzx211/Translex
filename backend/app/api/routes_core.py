from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response

from ..schemas import (
    BackupFilenameRequest,
    BatchRequest,
    DocumentUpdate,
    FolderCreate,
    FolderReorder,
    FolderUpdate,
    MigrationRequest,
    ReparseRequest,
)
from ..utils import AppError
from .deps import get_data_manager, get_doc_service, get_db, get_settings, get_worker

router = APIRouter()


@router.get("/library/summary")
async def library_summary(doc_service=Depends(get_doc_service)):
    return doc_service.library_summary()


@router.get("/folders")
async def list_folders(doc_service=Depends(get_doc_service)):
    return {"items": doc_service.list_folders()}


@router.post("/folders", status_code=201)
async def create_folder(body: FolderCreate, doc_service=Depends(get_doc_service)):
    return doc_service.create_folder(body.name)


@router.patch("/folders/{folder_id}")
async def update_folder(folder_id: str, body: FolderUpdate, doc_service=Depends(get_doc_service)):
    return doc_service.update_folder(folder_id, body.name)


@router.post("/folders/reorder")
async def reorder_folders(body: FolderReorder, doc_service=Depends(get_doc_service)):
    return {"items": doc_service.reorder_folders(body.folder_ids)}


@router.delete("/folders/{folder_id}")
async def delete_folder(folder_id: str, doc_service=Depends(get_doc_service)):
    return doc_service.delete_folder(folder_id)


@router.get("/documents")
async def list_documents(
    view: str = Query("all"),
    folder_id: str | None = Query(None),
    search: str = Query(""),
    sort_by: str = Query("created_at"),
    sort_order: str = Query("desc"),
    status_filter: str = Query("all"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    doc_service=Depends(get_doc_service),
):
    return doc_service.list_documents(
        view=view,
        folder_id=folder_id,
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )


@router.post("/documents/upload", status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    folder_id: str | None = Form(None),
    doc_service=Depends(get_doc_service),
):
    return await doc_service.save_upload(file, folder_id=folder_id)


@router.post("/documents/batch")
async def batch_documents(body: BatchRequest, doc_service=Depends(get_doc_service)):
    return doc_service.batch_action(body.action, body.document_ids, body.folder_id)


@router.get("/documents/{doc_id}")
async def get_document(doc_id: str, doc_service=Depends(get_doc_service)):
    return doc_service.get_details(doc_id)


@router.patch("/documents/{doc_id}")
async def update_document(
    doc_id: str, body: DocumentUpdate, doc_service=Depends(get_doc_service)
):
    patch = body.model_dump(exclude_unset=True)
    return doc_service.update_document(doc_id, patch)


@router.delete("/documents/{doc_id}")
async def delete_document(
    doc_id: str, permanent: bool = Query(False), doc_service=Depends(get_doc_service)
):
    if permanent:
        return doc_service.batch_action("delete_permanently", [doc_id])
    return doc_service.batch_action("trash", [doc_id])


@router.post("/documents/{doc_id}/restore")
async def restore_document(doc_id: str, doc_service=Depends(get_doc_service)):
    return doc_service.batch_action("restore", [doc_id])


@router.delete("/documents/{doc_id}/permanent")
async def permanent_delete_document(doc_id: str, doc_service=Depends(get_doc_service)):
    return doc_service.batch_action("delete_permanently", [doc_id])


@router.post("/documents/{doc_id}/reparse")
async def reparse_document(
    doc_id: str, body: ReparseRequest | None = None, doc_service=Depends(get_doc_service)
):
    confirm = body.confirm_discard_edits if body else False
    return doc_service.reparse_document(doc_id, confirm_discard_edits=confirm)


@router.post("/documents/{doc_id}/realign")
async def realign_document(
    doc_id: str,
    doc_service=Depends(get_doc_service),
    db=Depends(get_db),
    settings=Depends(get_settings),
    worker=Depends(get_worker),
):
    """Re-parse structure with current layout/figure/reference rules while preserving existing translations."""
    import asyncio
    from pathlib import Path

    from ..services.document_realign import realign_document_structure
    from ..services.pdf_parser import parse_pdf

    row = doc_service.get_row(doc_id, include_deleted=False)
    active = db.query_one(
        "SELECT id FROM translation_tasks WHERE document_id=? AND status IN ('queued','running')",
        (doc_id,),
    )
    if active or row.get("status") == "translating":
        raise AppError(409, "文档正在排队或翻译中，请先暂停或等待完成后再执行版式对齐。", "REALIGN_WHILE_TRANSLATING")
    pdf_path = doc_service.pdf_path_for(row)
    preserve_refs = bool(settings.get_group("translation").get("preserve_references", True))
    parsed = await asyncio.to_thread(parse_pdf, pdf_path, Path(row["original_filename"]).stem, preserve_refs)
    res = realign_document_structure(db, doc_id, parsed, preserve_references=preserve_refs)
    worker.notify_work_changed()
    return {"realigned": True, "document_id": doc_id, **res}


@router.get("/documents/{doc_id}/pages/{page_number}/image")
async def get_page_image(
    doc_id: str,
    page_number: int,
    request: Request,
    dpi: int = Query(135, ge=72, le=320),
    doc_service=Depends(get_doc_service),
):
    import asyncio

    path, etag = await asyncio.to_thread(doc_service.render_page_image, doc_id, page_number, dpi)
    headers = {"ETag": etag, "Cache-Control": "private, max-age=3600"}
    inm = request.headers.get("if-none-match", "")
    if inm and etag in [x.strip() for x in inm.split(",")]:
        return Response(status_code=304, headers=headers)
    return FileResponse(str(path), media_type="image/jpeg", headers=headers)


@router.get("/documents/{doc_id}/file")
async def get_original_pdf(doc_id: str, doc_service=Depends(get_doc_service)):
    row = doc_service.get_row(doc_id, include_deleted=True)
    path = doc_service.pdf_path_for(row)
    if not path.is_file():
        raise AppError(404, "原始 PDF 文件已不在磁盘上，请从备份恢复。", "PDF_FILE_MISSING")
    return FileResponse(
        str(path),
        media_type="application/pdf",
        filename=row["original_filename"],
        content_disposition_type="inline",
    )
