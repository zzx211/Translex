from __future__ import annotations

from pathlib import Path

import pymupdf

from app.services.pdf_parser import parse_pdf
from app.services.sentence_splitter import split_sentences
from conftest import (
    make_cross_page_pdf_bytes,
    make_pdf_bytes,
    make_scanned_pdf_bytes,
    make_two_column_pdf_bytes,
    parse_and_translate_sync,
    upload_pdf,
)


def test_two_column_reading_order(tmp_path):
    p = tmp_path / "twocol.pdf"
    p.write_bytes(make_two_column_pdf_bytes())
    res = parse_pdf(p, "twocol")
    texts = [s.source_text for s in res.sentences]
    joined = " | ".join(texts)
    li1 = joined.index("Left column first paragraph")
    li2 = joined.index("Left column second paragraph")
    ri1 = joined.index("Right column first paragraph")
    ri2 = joined.index("Right column second paragraph")
    assert li1 < li2 < ri1 < ri2, joined
    # Running header and page number filtered on page 1 (3 pages sample triggers header detection).
    assert not any("Running Journal Header" in s.source_text for s in res.sentences)


def test_cross_page_sentence_merged_once_and_continuations_api(make_harness):
    with make_harness("cross") as h:
        c = h.client
        doc = parse_and_translate_sync(h, make_cross_page_pdf_bytes(), "cross.pdf")
        did = doc["id"]
        assert doc["parse_status"] == "ready"
        assert doc["page_count"] == 3

        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        pg2 = c.get(f"/api/documents/{did}/pages/2").json()
        pg3 = c.get(f"/api/documents/{did}/pages/3").json()

        # Cross-page sentence has single logical row, starts on page 1 and ends on page 2.
        cross = [s for s in h.app.state.db.query_all("SELECT * FROM sentences WHERE document_id=?", (did,)) if s["end_page_number"] > s["page_number"]]
        assert len(cross) == 1, cross
        s = cross[0]
        assert "transformer architecture without losing context." in s["source_text"]
        assert s["source_text"].count("transformer") == 1

        refs = h.app.state.db.query_all("SELECT * FROM sentence_page_refs WHERE sentence_id=? ORDER BY page_number", (s["sentence_id"],))
        assert [r["page_number"] for r in refs] == [1, 2]

        # Page 1 displays it once with complete text; page 2 does NOT re-translate it in items, lists continuation.
        assert sum(1 for it in pg1["items"] if s["sentence_id"] in it["sentence_ids"]) == 1
        assert all(s["sentence_id"] not in it["sentence_ids"] for it in pg2["items"])
        assert any(cont["sentence_id"] == s["sentence_id"] for cont in pg2["continuations"])
        assert pg2["page"]["status"] == "completed"  # own sentence on page 2 translated, continuation not failed

        # Header/footer not translated into sentences.
        assert not any("International Journal of Neural Computing" == it["source_text"] for it in pg1["items"])
        # References default preserved original (not sent to model).
        ref_items = [it for it in pg3["items"] if it["kind"] == "reference"]
        assert len(ref_items) >= 1
        assert ref_items[0]["translation"] == ref_items[0]["source_text"]
        assert ref_items[0]["translation_status"] == "preserved"
        assert "https://doi.org/10.1000/test123" in ref_items[0]["translation"]
        # TOC preserved from PDF bookmarks.
        assert any(t["title"].startswith("References") for t in doc["toc"])


def test_running_headers_hyphenation_and_abbreviations(tmp_path):
    p = tmp_path / "hf.pdf"
    doc = pymupdf.open()
    for i in range(4):
        pg = doc.new_page()
        pg.insert_text((40, 20), "Proceedings of ACL 2026", fontsize=8)
        pg.insert_text((280, 820), str(i + 1), fontsize=9)
    doc[0].insert_textbox(pymupdf.Rect(50, 60, 545, 300), "J. R. Smith et al. reported Fig. 2 with 3.14% error (e.g., on test sets). This inter-national collaboration works well.", fontsize=11)
    doc[0].insert_textbox(pymupdf.Rect(50, 310, 545, 400), "This collabora-\ntion spans labs. Results improved.", fontsize=11)
    doc.save(str(p))
    doc.close()

    res = parse_pdf(p, "hf")
    all_src = " ".join(s.source_text for s in res.sentences)
    assert "Proceedings of ACL" not in all_src
    # Soft wrap hyphen joined: collabora- + tion -> collaboration
    assert "collaboration spans labs" in all_src
    # Sentence split respects e.g., Fig., initials, decimal.
    s0 = [s.source_text for s in res.sentences if "J. R. Smith" in s.source_text]
    assert len(s0) == 1
    assert "e.g.," in s0[0] and "Fig. 2" in s0[0]


def test_sentence_splitter_edge_cases():
    text = "Dr. Li et al. (2024) found p < 0.05 using Fig. 3.5 and Eq. 7 [12, 15]. Next result is 4.096x faster! Is it robust? Yes."
    parts = split_sentences(text)
    assert len(parts) == 4, parts
    assert parts[0].endswith("[12, 15].") or "[12, 15]" in parts[0]
    assert parts[2] == "Is it robust?"


def test_formula_and_reference_preservation_and_manual_edit(make_harness):
    with make_harness("formula-ref") as h:
        c = h.client
        pdf = pymupdf.open()
        p = pdf.new_page()
        p.insert_text((50, 50), "Mathematical Foundations", fontsize=17)
        p.insert_textbox(pymupdf.Rect(50, 80, 540, 140), "We optimize the following objective function on training data.", fontsize=11)
        p.insert_textbox(pymupdf.Rect(60, 150, 540, 180), "L(theta) = sum_i log p(y_i | x_i, theta) = 3.14159", fontsize=12)
        p.insert_text((50, 220), "References", fontsize=14)
        p.insert_textbox(pymupdf.Rect(50, 240, 540, 300), "[1] Doe, J. (2022). Math models. https://doi.org/10.1000/math1", fontsize=9)
        b = pdf.tobytes()
        pdf.close()

        doc = parse_and_translate_sync(h, b, "math.pdf")
        did = doc["id"]
        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        formulas = [it for it in pg1["items"] if it["kind"] == "formula"]
        assert formulas and formulas[0]["translation_status"] == "preserved"
        assert "3.14159" in formulas[0]["source_text"]
        assert formulas[0]["translation"] == formulas[0]["source_text"]

        refs = [it for it in pg1["items"] if it["kind"] == "reference"]
        assert refs and refs[0]["translation_status"] == "preserved"
        # Reference can still be manually edited by explicit user action.
        rid = refs[0]["sentence_ids"][0]
        u = c.patch(f"/api/sentences/{rid}", json={"text": "人工校订参考文献说明。"})
        assert u.status_code == 200 and u.json()["final_translation"] == "人工校订参考文献说明。"


def test_scanned_pdf_rejected_without_blank_translation(make_harness):
    with make_harness("scan", auto_start_worker=True) as h:
        c = h.client
        data = make_scanned_pdf_bytes(2)
        doc = upload_pdf(c, data, "scanned.pdf")
        did = doc["id"]
        d = h.wait_doc_status(did, {"needs_review", "completed"}, timeout=15)

        assert d["parse_status"] == "ready"  # Parsing succeeded structurally, pages flagged failed for text layer
        assert d["status"] == "needs_review"  # 0 extractable sentences (<90%) -> grey 待确认, never red failure
        assert "扫描" in (d["error_message"] or "") and "OCR" in (d["error_message"] or "")
        assert d["total_sentences"] == 0
        assert d["translated_sentences"] == 0
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        assert pg["page"]["status"] == "failed"
        assert "扫描" in (pg["page"]["error_message"] or "")
        assert pg["items"] == []
        # No translation task queued to burn model on empty content.
        tasks = h.app.state.db.query_all("SELECT * FROM translation_tasks WHERE document_id=?", (did,))
        assert tasks == []
        # Original PDF retained.
        assert (h.app.state.config.paths.pdf_dir / f"{did}.pdf").is_file()


def test_partially_scanned_pdf_translates_text_pages_and_isolates_scanned_pages(make_harness):
    with make_harness("mixed-scan") as h:
        c = h.client
        src_img = pymupdf.open()
        sp = src_img.new_page()
        sp.insert_text((50, 50), "bitmap words", fontsize=12)
        pix = sp.get_pixmap(dpi=100)

        pdf = pymupdf.open()
        for i in range(3):
            pg = pdf.new_page(width=595, height=842)
            pg.insert_text((50, 20), "Mixed Journal Running Head", fontsize=8)
            pg.insert_text((280, 825), str(i + 1), fontsize=9)
        pdf[0].insert_textbox(pymupdf.Rect(50, 70, 540, 300), "Page one has readable English text with 42.5% accuracy. Models generalize well.", fontsize=11)
        pdf[1].insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=pix)
        pdf[2].insert_textbox(pymupdf.Rect(50, 70, 540, 300), "Page three is also readable text and completes normally.", fontsize=11)
        data = pdf.tobytes()

        doc = parse_and_translate_sync(h, data, "mixed.pdf")
        did = doc["id"]
        # Page 2 fails due missing text layer, pages 1 and 3 still translated!
        assert doc["completed_pages"] == 2, doc
        assert doc["failed_pages"] == 1
        # Sentence-level coverage rule (user requirement): 3/3 extractable sentences translated = 100% (>=98%),
        # so document shows completed rather than partial page failure; scanned page 2 stays failed at page level.
        assert doc["status"] == "completed"
        assert c.get(f"/api/documents/{did}/pages/1").json()["page"]["status"] == "completed"
        assert c.get(f"/api/documents/{did}/pages/1").json()["items"][0]["translation"]
        p2 = c.get(f"/api/documents/{did}/pages/2").json()
        assert p2["page"]["status"] == "failed" and "扫描" in p2["page"]["error_message"]
        assert c.get(f"/api/documents/{did}/pages/3").json()["page"]["status"] == "completed"
