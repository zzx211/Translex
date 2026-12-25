"""Prepare real Attention PDF + real translations from on-disk data dir snapshot copy (zero HTTP dependency).

Never writes to user's data directory: copies SQLite DB (+WAL/SHM) to a temp folder and opens the copy.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

out_pdf = Path(sys.argv[1])
out_map = Path(sys.argv[2])

ptr_path = Path(os.environ.get("ACADEMIC_TRANSLATOR_POINTER_FILE") or (Path.home() / ".academic-translator" / "data-location.json"))
data_dir = Path.home() / "Library" / "Application Support" / "AcademicTranslator"
if os.environ.get("TRANSLEX_DATA_DIR"):
    data_dir = Path(os.environ["TRANSLEX_DATA_DIR"])
elif ptr_path.is_file():
    data_dir = Path(json.loads(ptr_path.read_text(encoding="utf-8"))["data_dir"])

tmp = Path(tempfile.mkdtemp(prefix="snapshot-db-copy-"))
try:
    src_db = data_dir / "academic_translator.db"
    dst_db = tmp / "snapshot.db"
    shutil.copy2(src_db, dst_db)
    for suffix in ("-wal", "-shm"):
        side = Path(str(src_db) + suffix)
        if side.is_file():
            shutil.copy2(side, Path(str(dst_db) + suffix))
    conn = sqlite3.connect(str(dst_db))
    conn.row_factory = sqlite3.Row

    att = conn.execute(
        "SELECT id, file_path, page_count, title, original_filename FROM documents WHERE deleted_at IS NULL AND (title LIKE '%Attention Is All You Need%' OR original_filename LIKE '%1706%') ORDER BY created_at LIMIT 1"
    ).fetchone()
    if att is None:
        raise RuntimeError("Attention paper not found in data_dir database copy")
    file_rel = att["file_path"] or f"{att['id']}.pdf"
    pdf_path = Path(file_rel) if str(file_rel).startswith("/") else (data_dir / file_rel)
    if not pdf_path.is_file():
        pdf_path = data_dir / "pdfs" / f"{att['id']}.pdf"
    shutil.copy2(pdf_path, out_pdf)

    pairs = []
    for r in conn.execute("SELECT source_text, final_translation, translation_status FROM sentences WHERE document_id=?", (att["id"],)):
        st = (r["source_text"] or "").strip()
        zh = (r["final_translation"] or "").strip()
        if st and zh and r["translation_status"] in ("completed", "preserved"):
            pairs.append({"source": st, "zh": zh, "preserved": r["translation_status"] == "preserved"})
    for fl in conn.execute("SELECT source_text, translation FROM figure_labels WHERE document_id=? AND origin != 'marker'", (att["id"],)):
        st = (fl["source_text"] or "").strip()
        zh = (fl["translation"] or "").strip()
        if st and zh:
            pairs.append({"source": "FL:" + st, "zh": zh, "preserved": False})
    conn.close()
    out_map.write_text(json.dumps(pairs, ensure_ascii=False), encoding="utf-8")
    print(f"Prepared real PDF and {len(pairs)} real translation pairs (from local disk copy)")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
