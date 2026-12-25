from __future__ import annotations

from pathlib import Path

import pymupdf

from conftest import make_scanned_pdf_bytes, parse_and_translate_sync, upload_pdf


def test_page_image_render_cache_etag_and_bboxes(make_harness):
    with make_harness("page-images") as h:
        c = h.client
        doc = parse_and_translate_sync(h, Path("nonexistent").read_bytes() if False else _sample_pdf(), "img.pdf")
        did = doc["id"]

        r = c.get(f"/api/documents/{did}/pages/1/image?dpi=120")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("image/jpeg")
        assert r.content[:2] == b"\xff\xd8"  # JPEG magic
        assert len(r.content) > 5000
        etag = r.headers.get("etag")
        assert etag

        # Disk cache file created
        cache_files = list((h.app.state.config.paths.root / "cache" / "pages").glob("*.jpg"))
        assert len(cache_files) == 1

        # ETag 304 works
        r304 = c.get(f"/api/documents/{did}/pages/1/image?dpi=120", headers={"If-None-Match": etag})
        assert r304.status_code == 304

        # Invalid page number returns 404
        assert c.get(f"/api/documents/{did}/pages/99/image").status_code == 404

        # Summaries carry original PDF page width/height for continuous placeholder layout.
        sums = c.get(f"/api/documents/{did}/pages").json()["items"]
        assert len(sums) >= 1 and sums[0]["width"] > 0 and sums[0]["height"] > 0

        # source_parts carry PDF point bboxes so clicking original PDF sentence maps to translation.
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        parts = [p for it in pg["items"] for p in it["source_parts"]]
        assert parts and all(p.get("bbox") and len(p["bbox"]) == 4 for p in parts)


def test_scanned_page_image_still_renders_original_bitmap(make_harness):
    with make_harness("scanned-img") as h:
        c = h.client
        doc = upload_pdf(c, make_scanned_pdf_bytes(1), "scan.pdf")
        # Render original PDF page image does not depend on translation or text layer.
        r = c.get(f"/api/documents/{doc['id']}/pages/1/image")
        assert r.status_code == 200 and len(r.content) > 5000

        # Cache clear removes rendered images too and reports freed files.
        cc = c.post("/api/data/clear-export-cache").json()
        assert cc["removed_files"] >= 1
        assert list((h.app.state.config.paths.root / "cache" / "pages").glob("*.jpg")) == []


def _sample_pdf() -> bytes:
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_textbox(pymupdf.Rect(50, 80, 540, 300), "First original sentence for PDF image rendering. Second sentence with 42% accuracy [1].", fontsize=11)
    b = doc.tobytes()
    doc.close()
    return b


def test_sentence_bboxes_are_sentence_precise_and_cover_cross_page(make_harness):
    doc_pdf = pymupdf.open()
    p1 = doc_pdf.new_page(width=595, height=842)
    p1.insert_textbox(pymupdf.Rect(52, 50, 540, 75), "Precision Alignment Study", fontsize=15)
    p1.insert_textbox(
        pymupdf.Rect(52, 110, 540, 250),
        "Alpha sentence opens the study cleanly. Beta sentence reports 37.2% gain [2]. Gamma sentence closes this paragraph firmly.",
        fontsize=11,
    )
    p1.insert_textbox(
        pymupdf.Rect(52, 690, 540, 775),
        "Cross boundary experiment demonstrates that sentence identity survives page transitions with transfor-",
        fontsize=11,
    )
    p2 = doc_pdf.new_page(width=595, height=842)
    p2.insert_textbox(
        pymupdf.Rect(52, 50, 540, 95),
        "mer architecture without losing any numerical detail 99.1%.",
        fontsize=11,
    )
    pdf_bytes = doc_pdf.tobytes()
    doc_pdf.close()

    with make_harness("sentence-bboxes") as h:
        c = h.client
        doc = parse_and_translate_sync(h, pdf_bytes, "precise-bbox.pdf")
        did = doc["id"]

        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        sb1 = pg1["sentence_bboxes"]
        alpha = next(it for it in pg1["items"] if "Alpha sentence" in it["source_text"])
        beta = next(it for it in pg1["items"] if "Beta sentence" in it["source_text"])
        gamma = next(it for it in pg1["items"] if "Gamma sentence" in it["source_text"])

        a_rects = sb1[alpha["sentence_ids"][0]]
        b_rects = sb1[beta["sentence_ids"][0]]
        g_rects = sb1[gamma["sentence_ids"][0]]
        assert a_rects and b_rects and g_rects

        # Sentences flow inline on shared lines; their word-derived line boxes must be pairwise disjoint.
        def overlaps(r1, r2):
            return not (r1[2] <= r2[0] or r2[2] <= r1[0] or r1[3] <= r2[1] or r2[3] <= r1[1])

        all_rects = a_rects + b_rects + g_rects
        for i, r1 in enumerate(all_rects):
            for r2 in all_rects[i + 1:]:
                assert not overlaps(r1, r2), (r1, r2)
        assert all((r[3] - r[1]) < 40 for r in all_rects)

        # Clicking inside Beta's first line rect maps to Beta and ONLY Beta.
        target = b_rects[0]
        px, py = (target[0] + target[2]) / 2, (target[1] + target[3]) / 2
        hits = [
            sid for sid, rects in sb1.items()
            if any(r[0] <= px <= r[2] and r[1] <= py <= r[3] for r in rects)
        ]
        assert hits == [beta["sentence_ids"][0]]

        # Cross-page sentence has exact bbox on page 2 for its continuation segment too.
        cross = next(
            it for it in pg1["items"]
            if "Cross boundary" in it["source_text"]
        )
        csid = cross["sentence_ids"][0]
        assert cross.get("end_page_number", 1) > 1
        pg2 = c.get(f"/api/documents/{did}/pages/2").json()
        assert csid in pg2["sentence_bboxes"], list(pg2["sentence_bboxes"].keys())
        c_rects_p2 = pg2["sentence_bboxes"][csid]
        assert all(r[1] < 120 for r in c_rects_p2)  # at top of page 2
