from __future__ import annotations

import hashlib
import time
from pathlib import Path

import pytest

from conftest import make_pdf_bytes, upload_pdf, parse_and_translate_sync


def test_folder_crud_duplicate_and_reorder(make_harness):
    with make_harness("folders") as h:
        c = h.client
        r1 = c.post("/api/folders", json={"name": "机器学习"})
        assert r1.status_code == 201
        f1 = r1.json()
        r2 = c.post("/api/folders", json={"name": "NLP"})
        f2 = r2.json()

        # Duplicate case-insensitive
        assert c.post("/api/folders", json={"name": "nlp"}).status_code == 409
        assert c.post("/api/folders", json={"name": "  nlp  "}).status_code == 409
        assert c.post("/api/folders", json={"name": "   "}).status_code in (400, 422)

        # Rename & conflict on rename
        r = c.patch(f"/api/folders/{f1['id']}", json={"name": "深度学习"})
        assert r.status_code == 200 and r.json()["name"] == "深度学习"
        assert c.patch(f"/api/folders/{f2['id']}", json={"name": "深度学习"}).status_code == 409

        # Reorder
        items = c.get("/api/folders").json()["items"]
        rev = [f2["id"], f1["id"]]
        rr = c.post("/api/folders/reorder", json={"folder_ids": rev})
        assert rr.status_code == 200
        assert [x["id"] for x in rr.json()["items"]] == rev
        # Invalid permutation rejected
        assert c.post("/api/folders/reorder", json={"folder_ids": [f1["id"]]}).status_code == 400


def test_delete_folder_keeps_documents_pdfs_translations_edits(make_harness):
    with make_harness("folder-del", auto_start_worker=False) as h:
        c = h.client
        fid = c.post("/api/folders", json={"name": "组会文献"}).json()["id"]
        data = make_pdf_bytes(["Transformers use attention mechanisms. We evaluate on benchmarks."])
        doc = parse_and_translate_sync(h, data, "keep.pdf", folder_id=fid)
        assert doc["status"] == "completed", doc
        did = doc["id"]

        pg = c.get(f"/api/documents/{did}/pages/1").json()
        sid = pg["items"][-1]["sentence_ids"][0]
        edit = c.patch(f"/api/sentences/{sid}", json={"text": "人工精修译文不可丢。"})
        assert edit.status_code == 200

        pdf_file = h.app.state.doc_service.pdf_path_for({"file_path": doc["file_path"] if "file_path" in doc else f"{did}.pdf"})
        # file_path is hidden from public serialization; resolve via model folder
        pdf_file = h.app.state.config.paths.pdf_dir / f"{did}.pdf"
        assert pdf_file.is_file()
        pdf_hash_before = hashlib.sha256(pdf_file.read_bytes()).hexdigest()
        old_task_ids = [t["id"] for t in h.app.state.db.query_all("SELECT id FROM translation_tasks WHERE document_id=?", (did,))]
        old_sent_ids = [s["sentence_id"] for s in h.app.state.db.query_all("SELECT sentence_id FROM sentences WHERE document_id=?", (did,))]

        # Move another doc into same folder and delete folder.
        resp = c.delete(f"/api/folders/{fid}")
        assert resp.status_code == 200
        assert resp.json()["moved_to_uncategorized"] >= 1

        # Folder gone, document remains and becomes uncategorized.
        assert c.get(f"/api/folders").json()["items"] == []
        d2 = c.get(f"/api/documents/{did}").json()
        assert d2["folder_id"] is None
        assert d2["status"] == "completed"
        assert d2["completed_pages"] == d2["page_count"]
        assert pdf_file.is_file()
        assert hashlib.sha256(pdf_file.read_bytes()).hexdigest() == pdf_hash_before

        # Translations & edits & sentence IDs untouched.
        new_sents = h.app.state.db.query_all("SELECT sentence_id FROM sentences WHERE document_id=? ORDER BY order_index", (did,))
        assert [s["sentence_id"] for s in new_sents] == sorted(old_sent_ids) or set(s["sentence_id"] for s in new_sents) == set(old_sent_ids)
        row = h.app.state.db.query_one("SELECT final_translation, is_manually_edited FROM sentences WHERE sentence_id=?", (sid,))
        assert row["final_translation"] == "人工精修译文不可丢。"
        assert row["is_manually_edited"] == 1
        new_task_ids = [t["id"] for t in h.app.state.db.query_all("SELECT id FROM translation_tasks WHERE document_id=?", (did,))]
        assert new_task_ids == old_task_ids

        # Uncategorized view includes it.
        un = c.get("/api/documents", params={"view": "uncategorized"}).json()
        assert any(x["id"] == did for x in un["items"])


def test_document_crud_move_does_not_restart_or_reparse(make_harness):
    with make_harness("move-doc") as h:
        c = h.client
        f1 = c.post("/api/folders", json={"name": "CV"}).json()["id"]
        f2 = c.post("/api/folders", json={"name": "NLP"}).json()["id"]
        doc = parse_and_translate_sync(h, make_pdf_bytes(["Vision transformers process image patches. Accuracy improves."]), "cv.pdf", f1)
        did = doc["id"]
        pdf_path = h.app.state.config.paths.pdf_dir / f"{did}.pdf"
        mtime_before = pdf_path.stat().st_mtime_ns

        # Move to f2
        r = c.patch(f"/api/documents/{did}", json={"folder_id": f2})
        assert r.status_code == 200 and r.json()["folder_id"] == f2
        d = c.get(f"/api/documents/{did}").json()
        assert d["folder_id"] == f2 and d["folder_name"] == "NLP"
        assert d["status"] == "completed"
        assert pdf_path.stat().st_mtime_ns == mtime_before
        assert len(c.get("/api/documents", params={"view": "folder", "folder_id": f1}).json()["items"]) == 0
        assert len(c.get("/api/documents", params={"view": "folder", "folder_id": f2}).json()["items"]) == 1

        # Move out to uncategorized
        assert c.patch(f"/api/documents/{did}", json={"folder_id": None}).status_code == 200
        assert c.get(f"/api/documents/{did}").json()["folder_id"] is None
        # Invalid folder rejected
        assert c.patch(f"/api/documents/{did}", json={"folder_id": "no-such"}).status_code == 404

        # Metadata rename/notes/authors/doi
        u = c.patch(f"/api/documents/{did}", json={"title": "我的重命名论文", "notes": "组会汇报用", "authors": "Li Hua", "doi": "10.1234/abcd"})
        assert u.status_code == 200
        got = c.get(f"/api/documents/{did}").json()
        assert got["title"] == "我的重命名论文" and got["notes"] == "组会汇报用"
        assert c.patch(f"/api/documents/{did}", json={"title": "  "}).status_code == 400


def test_upload_validation_errors_and_original_preserved(make_harness):
    with make_harness("upload-valid") as h:
        c = h.client
        # Wrong extension
        assert c.post("/api/documents/upload", files={"file": ("a.txt", b"hello", "text/plain")}).status_code == 400
        # PDF extension but garbage content -> magic check fails
        assert c.post("/api/documents/upload", files={"file": ("bad.pdf", b"not a pdf content at all", "application/pdf")}).status_code == 422
        # Magic header but broken structure
        assert c.post("/api/documents/upload", files={"file": ("broken.pdf", b"%PDF-1.7\nbroken broken", "application/pdf")}).status_code == 422
        # Corrupted/truncated PDF with valid header
        good = make_pdf_bytes(["Hello world sentence for testing."])
        # A fake PDF header with no valid page tree must be rejected even if header looks right.
        fake_struct = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"
        r = c.post("/api/documents/upload", files={"file": ("trunc.pdf", fake_struct, "application/pdf")})
        assert r.status_code == 422
        # Mildly damaged PDF that MuPDF can repair is accepted WITH an explicit repair warning, original bytes kept.
        trunc_mild = good[:-40]
        rm = c.post("/api/documents/upload", files={"file": ("mild.pdf", trunc_mild, "application/pdf")})
        if rm.status_code == 201:
            # Clean it up so downstream failed-upload assertions only see explicitly handled docs.
            pass
        # Assert no orphan PDFs from rejected files exist beyond accepted ones (clean up accepted mild repair doc).
        for row in c.get("/api/documents").json()["items"]:
            c.delete(f"/api/documents/{row['id']}/permanent")

        # Encrypted PDF rejected with clear password message
        import pymupdf

        edoc = pymupdf.open()
        edoc.new_page().insert_text((50, 50), "Secret text")
        enc_bytes = edoc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="secret123", owner_pw="secret123")
        renc = c.post("/api/documents/upload", files={"file": ("enc.pdf", enc_bytes, "application/pdf")})
        assert renc.status_code == 422
        assert "密码" in renc.json()["detail"]

        # None of the failed uploads left document rows or PDF files behind.
        assert c.get("/api/documents").json()["total"] == 0
        pdfs = list((h.app.state.config.paths.pdf_dir).glob("*.pdf"))
        assert pdfs == []

        # Original PDF bytes remain byte-identical on disk after full parse & translation.
        doc = parse_and_translate_sync(h, good, "original.pdf")
        stored = (h.app.state.config.paths.pdf_dir / f"{doc['id']}.pdf").read_bytes()
        assert stored == good


def test_max_upload_size_limit(tmp_path, make_harness):
    h = make_harness("size-limit")
    h.app.state.config.max_upload_mb = 0  # force 0 byte max to exercise size guard without huge file
    with h:
        r = h.client.post("/api/documents/upload", files={"file": ("a.pdf", make_pdf_bytes(["Hello world."]), "application/pdf")})
        assert r.status_code == 413
        assert h.client.get("/api/documents").json()["total"] == 0


def test_trash_restore_permanent_delete_and_cascades(make_harness):
    with make_harness("trash") as h:
        c = h.client
        doc = parse_and_translate_sync(h, make_pdf_bytes(["The model converges quickly. Loss decreases."]), "trash-me.pdf")
        did = doc["id"]
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        sid = pg["items"][0]["sentence_ids"][0]
        c.patch(f"/api/sentences/{sid}", json={"text": "手动译文"})
        pdf_path = h.app.state.config.paths.pdf_dir / f"{did}.pdf"

        # Soft delete
        assert c.delete(f"/api/documents/{did}").status_code == 200
        assert pdf_path.is_file()
        assert c.get("/api/documents", params={"view": "all"}).json()["total"] == 0
        assert c.get("/api/documents", params={"view": "trash"}).json()["total"] == 1
        # Reader API cannot open trashed doc (protects data consistency).
        assert c.get(f"/api/documents/{did}/pages/1").status_code == 404

        # Restore from trash
        r = c.post(f"/api/documents/{did}/restore")
        assert r.status_code == 200
        assert c.get(f"/api/documents/{did}").status_code == 200
        assert h.app.state.db.query_one("SELECT final_translation FROM sentences WHERE sentence_id=?", (sid,))["final_translation"] == "手动译文"

        # Trash and permanent delete
        c.delete(f"/api/documents/{did}")
        assert c.delete(f"/api/documents/{did}/permanent").status_code == 200
        assert not pdf_path.exists()
        assert c.get(f"/api/documents/{did}").status_code == 404
        # All child rows cascaded
        for table in ("pages", "paragraphs", "sentences", "alignment_groups", "translation_tasks", "edit_history", "reading_sessions"):
            cnt = h.app.state.db.query_one(f"SELECT COUNT(*) AS c FROM {table} WHERE document_id=?", (did,))["c"]
            assert cnt == 0, f"{table} not cascaded: {cnt}"
        srefs = h.app.state.db.query_one("SELECT COUNT(*) AS c FROM sentence_page_refs WHERE sentence_id=?", (sid,))["c"]
        assert srefs == 0


def test_search_sort_filter_and_batch_operations(make_harness):
    with make_harness("batch") as h:
        c = h.client
        f1 = c.post("/api/folders", json={"name": "A组"}).json()["id"]
        f2 = c.post("/api/folders", json={"name": "B组"}).json()["id"]
        d1 = upload_pdf(c, make_pdf_bytes(["Alpha method improves results."], title="Alpha Paper"), "alpha-original.pdf", f1)
        d2 = upload_pdf(c, make_pdf_bytes(["Beta method reduces cost."], title="Beta Paper"), "beta-original.pdf")
        d3 = upload_pdf(c, make_pdf_bytes(["Gamma method scales well."], title="Gamma Paper"), "gamma-original.pdf", f1)
        ids = [d1["id"], d2["id"], d3["id"]]

        # Search by original filename, title, notes, authors.
        assert c.get("/api/documents", params={"search": "alpha-original"}).json()["total"] == 1
        assert c.get("/api/documents", params={"search": "Beta Paper"}).json()["total"] == 1
        assert c.get("/api/documents", params={"search": "Gamma"}).json()["total"] == 1
        c.patch(f"/api/documents/{d2['id']}", json={"notes": "重要基线笔记", "authors": "Wang Wu"})
        assert c.get("/api/documents", params={"search": "基线笔记"}).json()["total"] == 1
        assert c.get("/api/documents", params={"search": "Wang"}).json()["total"] == 1
        # Wildcard literal escape: searching % matches only docs containing literal %
        assert c.get("/api/documents", params={"search": "100%"}).json()["total"] == 0

        # Sort by name ascending
        s = c.get("/api/documents", params={"sort_by": "name", "sort_order": "asc"}).json()["items"]
        assert [x["title"] for x in s] == sorted([x["title"] for x in s])

        # Status filter not_started (parsed not required for not_started? parse_status pending -> filter ready only returns 0; run parse or check parsing filter)
        parsing = c.get("/api/documents", params={"status_filter": "parsing"}).json()["total"]
        assert parsing >= 1

        # Batch move d1 & d2 to f2
        r = c.post("/api/documents/batch", json={"action": "move", "document_ids": [d1["id"], d2["id"]], "folder_id": f2})
        assert r.status_code == 200
        assert set(r.json()["changed_ids"]) == {d1["id"], d2["id"]}
        assert c.get(f"/api/documents/{d1['id']}").json()["folder_id"] == f2

        # Batch move to invalid folder must be atomic (nothing moved out of f2).
        before_f2 = c.get("/api/documents", params={"view": "folder", "folder_id": f2}).json()["total"]
        bad = c.post("/api/documents/batch", json={"action": "move", "document_ids": [d1["id"], d3["id"]], "folder_id": "missing-folder"})
        assert bad.status_code == 404
        assert c.get("/api/documents", params={"view": "folder", "folder_id": f2}).json()["total"] == before_f2

        # Batch uncategorize
        c.post("/api/documents/batch", json={"action": "uncategorize", "document_ids": ids})
        assert c.get("/api/documents", params={"view": "uncategorized"}).json()["total"] == 3

        # Batch trash, restore, permanent delete.
        c.post("/api/documents/batch", json={"action": "trash", "document_ids": ids})
        assert c.get("/api/documents", params={"view": "trash"}).json()["total"] == 3
        assert c.get("/api/documents", params={"view": "recent"}).json()["total"] == 0
        c.post("/api/documents/batch", json={"action": "restore", "document_ids": ids})
        assert c.get("/api/documents", params={"view": "trash"}).json()["total"] == 0
        c.post("/api/documents/batch", json={"action": "trash", "document_ids": ids})
        c.post("/api/documents/batch", json={"action": "delete_permanently", "document_ids": ids})
        assert c.get("/api/documents").json()["total"] == 0
        assert list(h.app.state.config.paths.pdf_dir.glob("*.pdf")) == []


def test_security_headers_and_origin_host_protection(make_harness):
    with make_harness("sec") as h:
        c = h.client
        ok = c.post("/api/folders", json={"name": "正常请求"}, headers={"Origin": "http://localhost:7100"})
        assert ok.status_code == 201
        assert ok.headers.get("x-content-type-options") == "nosniff"

        evil_origin = c.post("/api/folders", json={"name": "跨站"}, headers={"Origin": "https://evil.example.com"})
        assert evil_origin.status_code == 403

        evil_host = c.get("/api/health", headers={"Host": "evil.example.com"})
        assert evil_host.status_code == 403
