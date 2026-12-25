from __future__ import annotations

import hashlib
import io
import json
import os
import sqlite3
import zipfile
from pathlib import Path

import pymupdf
import pytest
from docx import Document as DocxDocument

from app.config import AppPaths
from conftest import make_pdf_bytes, parse_and_translate_sync, upload_pdf


def _build_rich_doc(h, folder_name="课题组"):
    c = h.client
    fid = c.post("/api/folders", json={"name": folder_name}).json()["id"]
    pdf = pymupdf.open()
    p = pdf.new_page(width=595, height=842)
    p.insert_text((50, 60), "Exportable Scientific Results", fontsize=17)
    p.insert_textbox(pymupdf.Rect(50, 100, 540, 320), "We demonstrate a 19.6% improvement in retrieval accuracy [1] with DOI https://doi.org/10.5555/demo.2026. Our approach generalizes well.", fontsize=11)
    p.insert_textbox(pymupdf.Rect(50, 340, 540, 380), "E = m c^2 = 8.99", fontsize=11)
    p.insert_text((50, 420), "References", fontsize=14)
    p.insert_textbox(pymupdf.Rect(50, 445, 540, 500), "[1] Alpha, B. (2025). Retrieval methods. Journal, 5(1), 1-10.", fontsize=9)
    data = pdf.tobytes()
    pdf.close()

    doc = parse_and_translate_sync(h, data, "rich-paper.pdf", folder_id=fid)
    did = doc["id"]
    pg = c.get(f"/api/documents/{did}/pages/1").json()
    # Edit one sentence manually to verify export uses final_translation (human first).
    target_item = next(it for it in pg["items"] if "19.6%" in it["source_text"])
    sid = target_item["sentence_ids"][0]
    edit = c.patch(f"/api/sentences/{sid}", json={"text": "人工精修后的核心结论是提升了 19.6% [1]，DOI 为 https://doi.org/10.5555/demo.2026。"})
    assert edit.status_code == 200
    # Also add a document note so backups verify notes/settings persistence.
    c.patch(f"/api/documents/{did}", json={"notes": "重要的组会文献备注"})
    return did, fid, sid


def test_export_all_formats_use_final_translation_and_structure(make_harness):
    with make_harness("export") as h:
        c = h.client
        did, fid, sid = _build_rich_doc(h)

        # 1. Bilingual PDF
        r = c.get(f"/api/documents/{did}/export", params={"format": "pdf", "mode": "bilingual"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/pdf")
        assert len(r.content) > 5000
        p_bil = h.tmp_path / "bil.pdf"
        p_bil.write_bytes(r.content)
        doc_bil = pymupdf.open(str(p_bil))
        txt_bil = "".join(pg.get_text() for pg in doc_bil)
        doc_bil.close()
        assert "人工精修后的核心结论" in txt_bil
        assert "19.6%" in txt_bil and "10.5555/demo.2026" in txt_bil
        assert "Exportable" in txt_bil and txt_bil.count("Exportable Scientific Results") <= 2  # Title not duplicated
        assert "第 1 页" in txt_bil  # Page mapping preserved

        # 2. Chinese-only PDF
        r_zh = c.get(f"/api/documents/{did}/export", params={"format": "pdf", "mode": "zh"})
        assert r_zh.status_code == 200
        p_zh = h.tmp_path / "zh.pdf"
        p_zh.write_bytes(r_zh.content)
        doc_z = pymupdf.open(str(p_zh))
        txt_zh = "".join(pg.get_text() for pg in doc_z)
        doc_z.close()
        assert "人工精修后的核心结论" in txt_zh
        assert "Our approach generalizes well." not in txt_zh  # Untranslated source paragraph not in zh mode

        # 3. Markdown
        r_md = c.get(f"/api/documents/{did}/export", params={"format": "markdown", "mode": "bilingual"})
        assert r_md.status_code == 200
        md_text = r_md.content.decode("utf-8")
        assert "人工精修后的核心结论" in md_text
        assert "sentence_ids:" in md_text
        assert "10.5555/demo.2026" in md_text

        # 4. DOCX
        r_docx = c.get(f"/api/documents/{did}/export", params={"format": "docx", "mode": "bilingual"})
        assert r_docx.status_code == 200
        docx_path = h.tmp_path / "export.docx"
        docx_path.write_bytes(r_docx.content)
        d = DocxDocument(str(docx_path))
        full = "\n".join(p.text for p in d.paragraphs)
        assert "人工精修后的核心结论" in full and "Exportable" in full


def test_backup_restore_roundtrip_recovers_deleted_and_modified_data(make_harness):
    with make_harness("backup-restore") as h:
        c = h.client
        did, fid, sid = _build_rich_doc(h, folder_name="原始文件夹")
        doc_before = c.get(f"/api/documents/{did}").json()
        pdf_file = h.app.state.config.paths.pdf_dir / f"{did}.pdf"
        pdf_sha_before = hashlib.sha256(pdf_file.read_bytes()).hexdigest()

        bk = c.post("/api/data/backups")
        assert bk.status_code == 201, bk.text
        binfo = bk.json()
        fname = binfo["filename"]
        assert Path(binfo["path"]).is_file()

        # Verify endpoint works
        ver = c.post("/api/data/backups/verify", json={"filename": fname})
        assert ver.status_code == 200 and ver.json()["ok"] is True

        # Download backup zip works
        dl = c.get(f"/api/data/backups/{fname}/download")
        assert dl.status_code == 200 and dl.content[:2] == b"PK"

        # Cause destructive changes: permanently delete doc, create new doc, rename folder.
        c.delete(f"/api/documents/{did}/permanent")
        assert not pdf_file.exists()
        new_doc = parse_and_translate_sync(h, make_pdf_bytes(["Brand new document added later."]), "later.pdf")
        c.patch(f"/api/folders/{fid}", json={"name": "改名后文件夹"})

        # Restore backup by filename
        rr = c.post("/api/data/backups/restore", json={"filename": fname})
        assert rr.status_code == 200, rr.text
        assert rr.json()["restored"] is True

        # Original doc and PDF restored, later doc gone, folder name restored, manual edit & note restored.
        restored = c.get(f"/api/documents/{did}")
        assert restored.status_code == 200
        assert restored.json()["notes"] == "重要的组会文献备注"
        assert restored.json()["folder_name"] == "原始文件夹"
        assert pdf_file.is_file()
        assert hashlib.sha256(pdf_file.read_bytes()).hexdigest() == pdf_sha_before
        assert c.get(f"/api/documents/{new_doc['id']}").status_code == 404

        s = h.app.state.db.query_one("SELECT final_translation FROM sentences WHERE sentence_id=?", (sid,))
        assert s["final_translation"].startswith("人工精修后的核心结论")

        # Safety pre-restore backup exists in backups list.
        backups = c.get("/api/data/backups").json()["items"]
        assert any(b["is_pre_restore"] for b in backups)


def test_corrupted_backup_and_zipslip_rejected_without_touching_live_data(make_harness, tmp_path):
    with make_harness("backup-corrupt") as h:
        c = h.client
        did, fid, sid = _build_rich_doc(h)
        bk = c.post("/api/data/backups").json()
        good_zip = Path(bk["path"])
        bdir = h.app.state.config.paths.backups_dir

        # Tamper with a PDF entry inside zip without updating manifest hash.
        tampered = bdir / "tampered.zip"
        with zipfile.ZipFile(good_zip, "r") as zin, zipfile.ZipFile(tampered, "w") as zout:
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename.startswith("pdfs/"):
                    data = data + b"CORRUPTED_BYTES"
                zout.writestr(info, data)

        rver = c.post("/api/data/backups/verify", json={"filename": "tampered.zip"})
        assert rver.status_code == 422
        rres = c.post("/api/data/backups/restore", json={"filename": "tampered.zip"})
        assert rres.status_code == 422
        # Live data completely unchanged.
        assert c.get(f"/api/documents/{did}").status_code == 200
        s = h.app.state.db.query_one("SELECT final_translation FROM sentences WHERE sentence_id=?", (sid,))
        assert s["final_translation"].startswith("人工精修后的核心结论")

        # Zip Slip malicious archive rejected, no file outside extracted directory.
        evil = bdir / "evil.zip"
        with zipfile.ZipFile(evil, "w") as z:
            z.writestr("../../evil_pwned.txt", "pwned")
        revil = c.post("/api/data/backups/restore", json={"filename": "evil.zip"})
        assert revil.status_code == 422
        assert not (tmp_path / "evil_pwned.txt").exists()
        assert not (h.app.state.config.paths.root.parent / "evil_pwned.txt").exists()

        # Backup missing a PDF referenced by DB is rejected as incomplete (not silently restoring partial library).
        missing_pdf = bdir / "missingpdf.zip"
        with zipfile.ZipFile(good_zip, "r") as zin, zipfile.ZipFile(missing_pdf, "w") as zout:
            for info in zin.infolist():
                if info.filename.startswith("pdfs/"):
                    continue  # Drop PDF file from archive!
                if info.filename == "manifest.json":
                    m = json.loads(zin.read("manifest.json").decode("utf-8"))
                    m["files"] = [f for f in m["files"] if not f["path"].startswith("pdfs/")]
                    zout.writestr(info, json.dumps(m).encode("utf-8"))
                    continue
                zout.writestr(info, zin.read(info.filename))
        rmiss = c.post("/api/data/backups/restore", json={"filename": missing_pdf.name})
        assert rmiss.status_code == 422 and rmiss.json()["code"] == "BACKUP_INCOMPLETE"

        # Upload restore via multipart works on valid backup.
        with open(good_zip, "rb") as f:
            up = c.post("/api/data/backups/upload-verify", files={"file": ("backup.zip", f, "application/zip")})
        assert up.status_code == 200 and up.json()["ok"] is True


def test_migration_success_switches_pointer_and_new_writes_go_to_new_location(make_harness, tmp_path, monkeypatch):
    with make_harness("migrate-ok") as h:
        c = h.client
        did, fid, sid = _build_rich_doc(h)
        old_root = h.app.state.config.paths.root

        # Put a fake model weight + runtime file to verify include_models hashes & copies them.
        fake_model = h.app.state.config.paths.models_dir / "dummy-test.gguf"
        fake_model.write_bytes(b"FAKE_GGUF_WEIGHTS_FOR_COPY_TEST" * 100)
        runtime_bin = h.app.state.config.paths.runtime_dir / "llama.cpp" / "llama-server"
        runtime_bin.parent.mkdir(parents=True, exist_ok=True)
        runtime_bin.write_bytes(b"#!/bin/sh\necho fake\n")

        # Create a local backup beforehand to ensure migration carries backups along.
        pre_bk = c.post("/api/data/backups")
        assert pre_bk.status_code == 201
        pre_bk_name = pre_bk.json()["filename"]

        target = tmp_path / "external-volume" / "ATData"
        # Nonexistent target is valid and should be created after verification.
        r = c.post("/api/data/migrate", json={"target_dir": str(target), "include_models": True})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["migrated"] is True and body["old_location_preserved"] is True

        # Old copy preserved intact.
        assert old_root.exists() and (old_root / "academic_translator.db").is_file()
        # New location has verified DB + PDF + model + runtime.
        assert (target / "academic_translator.db").is_file()
        assert (target / "pdfs" / f"{did}.pdf").is_file()
        assert (target / "models" / "dummy-test.gguf").read_bytes() == fake_model.read_bytes()
        assert (target / "runtime" / "llama.cpp" / "llama-server").is_file()
        assert (target / "migration_manifest.json").is_file()
        assert (target / "backups" / pre_bk_name).is_file(), "Existing backup zip was not migrated"
        assert any(b["filename"] == pre_bk_name for b in c.get("/api/data/backups").json()["items"])

        # Pointer file updated atomically.
        ptr = json.loads(h.pointer_file.read_text(encoding="utf-8"))
        assert Path(ptr["data_dir"]).resolve() == target.resolve()

        # Runtime db.path switched -> new edits land in NEW database, not old database!
        new_note = "迁移完成后写入的新备注"
        assert c.patch(f"/api/documents/{did}", json={"notes": new_note}).status_code == 200
        conn_old = sqlite3.connect(str(old_root / "academic_translator.db"))
        old_note = conn_old.execute("SELECT notes FROM documents WHERE id=?", (did,)).fetchone()[0]
        conn_old.close()
        assert old_note != new_note

        conn_new = sqlite3.connect(str(target / "academic_translator.db"))
        assert conn_new.execute("SELECT notes FROM documents WHERE id=?", (did,)).fetchone()[0] == new_note
        conn_new.close()

        # Restart path resolution via pointer file (simulate resolve_data_dir with pointer env).
        monkeypatch.delenv("ACADEMIC_TRANSLATOR_DATA_DIR", raising=False)
        monkeypatch.setenv("ACADEMIC_TRANSLATOR_POINTER_FILE", str(h.pointer_file))
        from app.config import resolve_data_dir

        resolved, locked = resolve_data_dir()
        assert resolved == target.resolve() and locked is False

        # Reader still opens page and manual edit from new location.
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        assert pg["items"][0]["source_text"]


def test_migration_failure_paths_preserve_original_and_clean_staging(make_harness, tmp_path, monkeypatch):
    with make_harness("migrate-fail") as h:
        c = h.client
        did, fid, sid = _build_rich_doc(h)
        old_root = h.app.state.config.paths.root.resolve()

        # 1. Relative path rejected
        assert c.post("/api/data/migrate", json={"target_dir": "relative/dir"}).status_code == 400
        # 2. Non-empty target rejected
        non_empty = tmp_path / "non-empty"
        non_empty.mkdir()
        (non_empty / "keep.txt").write_text("user file")
        r_ne = c.post("/api/data/migrate", json={"target_dir": str(non_empty)})
        assert r_ne.status_code == 400 and (non_empty / "keep.txt").is_file()
        # 3. Nested target inside current data dir rejected
        assert c.post("/api/data/migrate", json={"target_dir": str(old_root / "nested")}).status_code == 400
        # 4. Root or home target rejected
        assert c.post("/api/data/migrate", json={"target_dir": "/"}).status_code == 400

        # 5. Simulated mid-copy corruption -> copy verification fails, pointer NOT written, db.path stays old, staging cleaned.
        import app.services.data_manager as dm_mod

        real_copy = dm_mod.copy_with_hash
        state = {"corrupted_once": False}

        def bad_copy(src, dst, chunk_size=4 * 1024 * 1024):
            size, digest = real_copy(src, dst, chunk_size)
            if str(src).endswith(".pdf") and not state["corrupted_once"]:
                state["corrupted_once"] = True
                with open(dst, "ab") as f:
                    f.write(b"DISK_CORRUPTION")  # modify bytes on disk after hash -> independent re-hash catches it!
            return size, digest

        monkeypatch.setattr(dm_mod, "copy_with_hash", bad_copy)
        t_fail = tmp_path / "target-corrupt-fail"
        r_fail = c.post("/api/data/migrate", json={"target_dir": str(t_fail)})
        assert r_fail.status_code == 500
        assert not h.pointer_file.exists()  # Pointer never switched
        assert Path(h.app.state.db.path).resolve() == (old_root / "academic_translator.db").resolve()
        assert c.get(f"/api/documents/{did}").status_code == 200  # App still works on original data
        assert not t_fail.exists()  # Partial target copy cleaned
        assert not list(t_fail.parent.glob("*.at-migrating-*"))  # Staging cleaned
        assert not list(tmp_path.glob("*.at-migrating-*"))

        # 6. Failure AFTER staging rename & pointer switch (fault injection in live post-switch check) -> full rollback to old.
        monkeypatch.setattr(dm_mod, "copy_with_hash", real_copy)
        dm = h.app.state.data_manager
        real_rebind = dm._rebind_all

        def fault_on_new_rebind(paths):
            if Path(paths.root).resolve() == (tmp_path / "target-switch-fail").resolve():
                # Simulate runtime failure right after switching db.path/pointer
                real_rebind(paths)
                raise RuntimeError("injected failure after pointer switch")
            return real_rebind(paths)

        monkeypatch.setattr(dm, "_rebind_all", fault_on_new_rebind)
        t_sw = tmp_path / "target-switch-fail"
        r_sw = c.post("/api/data/migrate", json={"target_dir": str(t_sw)})
        assert r_sw.status_code == 500
        assert not h.pointer_file.exists()
        assert Path(h.app.state.db.path).resolve() == (old_root / "academic_translator.db").resolve()
        assert not t_sw.exists()
        # Original document and edits still fully readable.
        s = h.app.state.db.query_one("SELECT final_translation FROM sentences WHERE sentence_id=?", (sid,))
        assert s["final_translation"].startswith("人工精修后的核心结论")


def test_export_strips_pdf_control_characters_for_docx_markdown_and_pdf(make_harness):
    """Regression: PDF text layers containing NUL/C0/form-feed/noncharacters must never 500 DOCX XML."""
    from app.services.exporter import clean_export_text

    assert clean_export_text("a\x00b\x07c\x0bd\x0ce\x1ff\uffffg") == "abc d\nefg"

    with make_harness("export-ctrl") as h:
        c = h.client
        did, fid, sid = _build_rich_doc(h)
        db = h.app.state.db
        with db.connect(write=True) as conn:
            conn.execute(
                "UPDATE sentences SET source_text=?, final_translation=? WHERE sentence_id=?",
                (
                    "Before\x00 control and\x0bform\x0cfeed\x1fend.",
                    "含控制符\x00译文\x0c换行测试\uffff结束。",
                    sid,
                ),
            )
            conn.execute(
                "UPDATE documents SET title=?, authors=? WHERE id=?",
                ("Control\x00 Title\x0cTest", "Au\x07thor\x00", did),
            )

        # DOCX must succeed in all modes and contain zero forbidden control characters.
        for mode in ("bilingual", "zh", "en"):
            r = c.get(f"/api/documents/{did}/export", params={"format": "docx", "mode": mode})
            assert r.status_code == 200, f"docx {mode} failed: {r.status_code} {r.text[:200]}"
            out_p = h.tmp_path / f"ctrl_{mode}.docx"
            out_p.write_bytes(r.content)
            d = DocxDocument(str(out_p))
            xml_bytes = d.part.blob
            for raw_bad in (b"\x00", b"\x07", b"\x0b", b"\x0c", b"\x1f"):
                assert raw_bad not in xml_bytes, f"raw control byte {raw_bad!r} in document.xml"
            full = "\n".join(p.text for p in d.paragraphs)
            for bad in ("\x00", "\x07", "\x0b", "\x0c", "\x1f", "\uffff"):
                assert bad not in full, f"forbidden char {bad!r} remained in DOCX {mode}"
            if mode != "en":
                assert "含控制符" in full and "换行测试" in full
            if mode != "zh":
                assert "and form" in full and "form\nfeed" in full

        # Markdown must succeed and carry no raw control characters.
        r_md = c.get(f"/api/documents/{did}/export", params={"format": "markdown", "mode": "bilingual"})
        assert r_md.status_code == 200, f"markdown failed: {r_md.status_code} {r_md.text[:200]}"
        md_text = r_md.content.decode("utf-8")
        for bad in ("\x00", "\x07", "\x0b", "\x0c", "\x1f", "\uffff"):
            assert bad not in md_text
        assert "含控制符" in md_text

        # PDF must succeed too.
        r_pdf = c.get(f"/api/documents/{did}/export", params={"format": "pdf", "mode": "bilingual"})
        assert r_pdf.status_code == 200, f"pdf failed: {r_pdf.status_code} {r_pdf.text[:200]}"
        pdf_path = h.tmp_path / "ctrl.pdf"
        pdf_path.write_bytes(r_pdf.content)
        pdoc = pymupdf.open(str(pdf_path))
        assert pdoc.page_count >= 1
        pdoc.close()
