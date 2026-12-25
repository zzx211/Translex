from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pymupdf

from conftest import parse_and_translate_sync
from app.services.layout_service import LayoutService, _is_math_line
from app.services.pdf_parser import REF_LABEL_ANY_RE, merge_visual_line_dicts, parse_pdf
from app.services.protection import is_non_sentence_label
from app.services.translator import local_heading_translation, looks_untranslated


def _mk_line(text_spans, bbox):
    return {
        "dir": (1.0, 0.0),
        "bbox": list(bbox),
        "spans": text_spans,
    }


def _sp(text, x0, y0, x1, y1, oy, size, font="URWPalladioL-Roma"):
    return {"text": text, "bbox": [x0, y0, x1, y1], "origin": (x0, oy), "size": size, "font": font, "color": 0, "flags": 0}


def test_visual_line_fragment_merge_math_and_column_guard():
    # 'F x' split from 'β is the primary readout...' across two PDF blocks (LaTeX F^x_beta).
    l_fx = _mk_line([
        _sp("F", 312.0, 690.59, 318.11, 700.09, 698.02, 9.5, "CMMI10"),
        _sp("x", 319.43, 689.58, 323.74, 696.23, 694.57, 6.65, "CMMI7"),
    ], [312.0, 689.58, 323.74, 700.09])
    l_rest = _mk_line([
        _sp("β", 318.11, 695.72, 322.42, 702.37, 700.71, 6.65, "CMMI7"),
        _sp("is the primary readout and every table co-reports the", 328.09, 691.2, 564.0, 700.7, 698.02, 9.5, "URWPalladioL-Roma"),
    ], [318.11, 691.2, 564.0, 703.39])

    merged = merge_visual_line_dicts([(49, 15, l_fx), (50, 0, l_rest)])
    assert len(merged) == 1, merged
    m = merged[0]
    assert m["owner_bi"] == 50
    assert "primary readout" in m["text"] and "co-reports" in m["text"]
    # Merged line is prose, never misclassified as standalone math line.
    assert not _is_math_line(m["text"], "URWPalladioL-Roma")
    assert m["origin_y"] > 697.0  # main baseline anchored on body text baseline

    # Section number (11pt) + small-caps title (8.8pt) on identical baseline with space gap merge.
    n1 = _mk_line([_sp("4.4.4", 312.0, 291.37, 333.13, 300.87, 300.87, 11.0, "NimbusSanL-Bold")], [312.0, 291.37, 333.13, 300.87])
    t1 = _mk_line([_sp("Cross-Task Architectural Transferability", 342.63, 291.37, 506.06, 300.87, 300.87, 8.8, "NimbusSanL-Bold")], [342.63, 291.37, 506.06, 300.87])
    sec_m = merge_visual_line_dicts([(1, 0, n1), (1, 1, t1)])
    assert len(sec_m) == 1
    assert sec_m[0]["text"].startswith("4.4.4 ") and "Transferability" in sec_m[0]["text"]

    # Never merge across left/right columns even on identical baseline.
    lc = _mk_line([_sp("Left column sentence end", 48.0, 100.0, 300.0, 110.0, 108.0, 10.0)], [48.0, 100.0, 300.0, 110.0])
    rc = _mk_line([_sp("Right column sentence start", 312.0, 100.0, 564.0, 110.0, 108.0, 10.0)], [312.0, 100.0, 564.0, 110.0])
    cols = merge_visual_line_dicts([(2, 0, lc), (3, 0, rc)])
    assert len(cols) == 2

    # Inline dimension math inside prose stays prose.
    assert not _is_math_line("Given an input image I ∈ R3×H×W, the backbone extracts features.", "URWPalladioL-Roma")


def test_heading_labels_and_untranslated_checks():
    assert local_heading_translation("1 INTRODUCTION") == "1 引言"
    assert local_heading_translation("REFERENCES") == "参考文献"
    assert local_heading_translation("4.2 EXPERIMENTS") == "4.2 实验"
    assert local_heading_translation("3.4 Outward Reference") is None
    assert not is_non_sentence_label("2 RELATED WORK")
    assert not is_non_sentence_label("4 EXPERIMENTS")
    assert is_non_sentence_label("GAP Sigmoid Conv Conv")
    assert looks_untranslated("1 INTRODUCTION", "1 INTRODUCTION")
    assert looks_untranslated("REFERENCES", "REFERENCES")
    assert not looks_untranslated("1 INTRODUCTION", "1 引言")


def _build_complex_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((55, 60), "Robust Cross Block Study", fontsize=16)
    p1.insert_text((55, 95), "1 INTRODUCTION", fontsize=11)
    p1.insert_textbox(
        pymupdf.Rect(55, 112, 540, 165),
        "Alpha crossblockstudy part one explains the baseline method clearly and introduces the core problem definition.",
        fontsize=10,
    )
    p1.insert_textbox(
        pymupdf.Rect(55, 175, 540, 215),
        "Beta continuation of crossblockstudy verifies that page bboxes span separate PDF blocks accurately.",
        fontsize=10,
    )
    p2 = doc.new_page(width=595, height=842)
    p2.insert_textbox(
        pymupdf.Rect(55, 80, 540, 230),
        "References\n[Achanta et al., 2009] Radhakrishna Achanta, Sheila S. Hemami. Frequency tuned salient region detection. In CVPR, 2009.\n[Brox and Malik, 2010] Thomas Brox and Jitendra Malik. Object segmentation by long term analysis. In ECCV, 2010.\n",
        fontsize=9.5,
    )
    doc.set_metadata({"title": "Robust Cross Block Study"})
    data = doc.tobytes()
    doc.close()
    return data


def test_parser_reference_split_heading_split_and_multiblock_bboxes(make_harness):
    pdf_bytes = _build_complex_pdf_bytes()
    parsed = parse_pdf_bytes = None
    # 1. Direct parser assertions.
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        tf.write(pdf_bytes)
        tmp_pdf = tf.name
    try:
        pr = parse_pdf(tmp_pdf, "complex", True)
    finally:
        Path(tmp_pdf).unlink(missing_ok=True)

    kinds = [s.kind for s in pr.sentences]
    assert "reference" in kinds
    ref_sents = [s for s in pr.sentences if s.kind == "reference"]
    assert len(ref_sents) >= 2, [s.source_text for s in ref_sents]
    assert all(s.preserve_by_default for s in ref_sents)
    # Individual bibliography entries separated, not one giant multi-entry blob.
    assert not any("[Achanta" in s.source_text and "Brox and Malik" in s.source_text for s in ref_sents)
    # References heading separated cleanly (no 'References [Achanta...' paragraph).
    assert not any(s.source_text.startswith("References [") for s in pr.sentences if s.kind == "paragraph")
    heads = [s for s in pr.sentences if s.kind == "heading"]
    assert any(s.source_text.strip().lower() == "references" for s in heads)

    # 2. End-to-end via API: sentence_bboxes span separate PDF blocks and layout renders all prose groups.
    with make_harness("realign-multiblock") as h:
        c = h.client
        doc = parse_and_translate_sync(h, pdf_bytes, "complex.pdf")
        did = doc["id"]
        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        sb1 = pg1["sentence_bboxes"]
        alpha = next(it for it in pg1["items"] if "Alpha crossblockstudy" in it["source_text"])
        a_rects = sb1[alpha["sentence_ids"][0]]
        assert len(a_rects) >= 2
        assert min(r[1] for r in a_rects) < 135 and max(r[3] for r in a_rects) > 130

        layout = h.app.state.layout_service
        for pn in (1, 2):
            geom = layout._raw_geometry(did, pn)
            assert geom["units"], f"page {pn} produced zero layout units"
            all_g = [g for u in geom["units"] for g in u["group_ids"]]
            assert len(all_g) == len(set(all_g)), "alignment group drawn twice"
            # Drawn lines from different units never overlap.
            drawn = []
            for u in geom["units"]:
                assert u.get("exact_fs")
                text, _, so = layout._unit_text_and_spans(u, geom["items_by_id"], geom.get("preserved_emails") or [])
                lay = layout._compute_unit_layout(u, text, font_style_override=so, page_w=geom["width"])
                for dline in lay["lines"]:
                    fsz = lay["fs"]
                    drawn.append((u["unit_id"], pymupdf.Rect(dline["x"], dline["y"] - fsz * 0.86, dline["x"] + dline["w"], dline["y"] + fsz * 0.22)))
            for i in range(len(drawn)):
                for j in range(i + 1, len(drawn)):
                    if drawn[i][0] == drawn[j][0]:
                        continue
                    inter = drawn[i][1] & drawn[j][1]
                    assert inter.is_empty or inter.height < 2.0 or inter.width < 3.0, f"overlap on p{pn}: {drawn[i]} vs {drawn[j]}"

        # Page 2 references preserved in exported dual PDF right side (English bibliographic entries kept).
        pdf_bytes_exp = layout.build_dual_layout_pdf(did, 2, 2)
        with pymupdf.open(stream=pdf_bytes_exp, filetype="pdf") as out_pdf:
            pg = out_pdf.load_page(0)
            right_txt = pg.get_text(clip=pymupdf.Rect(pg.rect.width / 2, 0, pg.rect.width, pg.rect.height))
            assert "Achanta" in right_txt or "Brox" in right_txt


def test_migration_trash_old_option(make_harness, tmp_path, monkeypatch):
    import app.services.data_manager as dm_mod

    # Case A: default trash_old=False keeps old copy intact (safety backup semantics).
    fake_trash_a = tmp_path / "FakeTrashA"
    monkeypatch.setattr(dm_mod, "_macos_trash_dir", lambda: fake_trash_a)
    with make_harness("mig-keep") as h:
        c = h.client
        doc = parse_and_translate_sync(h, _build_complex_pdf_bytes(), "mig.pdf")
        old_root = h.app.state.config.paths.root.resolve()
        target = tmp_path / "target-keep" / "Data"
        r = c.post("/api/data/migrate", json={"target_dir": str(target), "include_models": False, "trash_old": False})
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["migrated"] is True and b["old_location_preserved"] is True and b["old_moved_to_trash"] is False
        assert old_root.is_dir() and (old_root / "academic_translator.db").is_file()
        assert not fake_trash_a.exists() or not list(fake_trash_a.iterdir())

    # Case B: trash_old=True moves old directory to Trash (recoverable), never touches real ~/.Trash.
    fake_trash_b = tmp_path / "FakeTrashB"
    monkeypatch.setattr(dm_mod, "_macos_trash_dir", lambda: fake_trash_b)
    with make_harness("mig-trash") as h:
        c = h.client
        doc = parse_and_translate_sync(h, _build_complex_pdf_bytes(), "mig2.pdf")
        did = doc["id"]
        old_root = h.app.state.config.paths.root.resolve()
        target = tmp_path / "target-trash" / "Data"
        r = c.post("/api/data/migrate", json={"target_dir": str(target), "include_models": False, "trash_old": True})
        assert r.status_code == 200, r.text
        b = r.json()
        assert b["migrated"] is True
        assert b["old_moved_to_trash"] is True and b["old_location_preserved"] is False
        assert b["trash_path"] and Path(b["trash_path"]).parent.resolve() == fake_trash_b.resolve()
        assert "废纸篓" in b["message"]
        # Original path no longer exists; backup is recoverable inside fake trash.
        assert not old_root.exists()
        trash_copy = Path(b["trash_path"])
        assert (trash_copy / "academic_translator.db").is_file()
        assert (trash_copy / "pdfs" / f"{did}.pdf").is_file()
        # New location is authoritative: subsequent writes land in new DB, NOT the trashed backup DB.
        note_new = "迁移移废纸篓后写入的新备注XYZ"
        assert c.patch(f"/api/documents/{did}", json={"notes": note_new}).status_code == 200
        conn_new = sqlite3.connect(str(target / "academic_translator.db"))
        assert conn_new.execute("SELECT notes FROM documents WHERE id=?", (did,)).fetchone()[0] == note_new
        conn_new.close()
        conn_trash = sqlite3.connect(str(trash_copy / "academic_translator.db"))
        assert conn_trash.execute("SELECT notes FROM documents WHERE id=?", (did,)).fetchone()[0] != note_new
        conn_trash.close()
        ptr = json.loads(h.pointer_file.read_text(encoding="utf-8"))
        assert Path(ptr["data_dir"]).resolve() == target.resolve()


def test_realign_api_preserves_manual_edits_and_translations(make_harness):
    with make_harness("realign-api") as h:
        c = h.client
        doc = parse_and_translate_sync(h, _build_complex_pdf_bytes(), "realign.pdf")
        did = doc["id"]
        page_ids_before = {
            r["page_number"]: r["page_id"]
            for r in h.app.state.db.query_all("SELECT page_number, page_id FROM pages WHERE document_id=?", (did,))
        }
        srow = h.app.state.db.query_one(
            "SELECT sentence_id, revision, source_text FROM sentences WHERE document_id=? AND kind='paragraph' ORDER BY order_index LIMIT 1",
            (did,),
        )
        sid = srow["sentence_id"]
        manual_text = "我的人工精修译文在任何版式对齐后都必须保留。"
        ru = c.patch(f"/api/sentences/{sid}", json={"text": manual_text, "base_revision": srow["revision"]})
        assert ru.status_code == 200, ru.text

        # Active task conflict guard: queue a fake running task -> 409.
        with h.app.state.db.connect(write=True) as conn:
            conn.execute(
                "INSERT INTO translation_tasks(id, document_id, status, priority, current_page, completed_pages, failed_pages, total_pages, attempt_count, created_at, updated_at) "
                "VALUES ('fake-task-active', ?, 'running', 0, 1, 0, 0, 1, 0, '2026-01-01', '2026-01-01')",
                (did,),
            )
        conflict = c.post(f"/api/documents/{did}/realign")
        assert conflict.status_code == 409
        with h.app.state.db.connect(write=True) as conn:
            conn.execute("DELETE FROM translation_tasks WHERE id='fake-task-active'")

        r = c.post(f"/api/documents/{did}/realign")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["realigned"] is True
        assert body["manual_kept"] >= 1

        m_after = h.app.state.db.query_one("SELECT final_translation, is_manually_edited, translation_status FROM sentences WHERE source_text=? AND document_id=?", (srow["source_text"], did))
        assert m_after is not None and m_after["is_manually_edited"] == 1 and m_after["final_translation"] == manual_text
        # Most unchanged body translations transplanted (no wholesale retranslation).
        total_para = h.app.state.db.query_one("SELECT COUNT(*) c FROM sentences WHERE document_id=? AND kind='paragraph'", (did,))["c"]
        assert body["transplanted"] >= max(1, int(total_para * 0.6))

        page_ids_after = {
            r2["page_number"]: r2["page_id"]
            for r2 in h.app.state.db.query_all("SELECT page_number, page_id FROM pages WHERE document_id=?", (did,))
        }
        assert page_ids_after == page_ids_before
        # Reader endpoints and layout rendering still healthy after realign.
        pg1 = c.get(f"/api/documents/{did}/pages/1")
        assert pg1.status_code == 200 and pg1.json()["items"]
        img_r = c.get(f"/api/documents/{did}/translated-pages/1/image?dpi=100")
        assert img_r.status_code == 200 and img_r.content[:2] == b"\xff\xd8"


def test_justified_word_by_word_lines_merge_in_exact_left_to_right_order():
    # Reproduces BiRefNet page 2 bullet 2: PyMuPDF emits one `line` per word on an identical baseline
    # (origin_y = 709.56) with stretched ~10.7pt spaces and tiny top-edge jitter (702.58 vs 702.74).
    oy = 709.56
    specs = [
        ("•", 62.25, 704.36, 66.14, 715.88, 6.65, "CMSY7", 33),
        ("Implementing", 77.54, 702.74, 137.30, 712.24, 9.5, "URWPalladioL-Roma", 33),
        ("locality", 148.02, 702.58, 176.16, 712.08, 9.5, "URWPalladioL-Ital", 33),
        ("and", 186.89, 702.74, 202.97, 712.24, 9.5, "URWPalladioL-Roma", 33),
        ("selectivity,", 213.69, 702.58, 254.77, 712.24, 9.5, "URWPalladioL-Ital", 33),
        ("we", 265.51, 702.74, 277.98, 712.24, 9.5, "URWPalladioL-Roma", 33),
        ("re-", 288.71, 702.74, 300.0, 712.24, 9.5, "URWPalladioL-Roma", 33),
        # Right column on same baseline separated by 12pt gutter must NOT merge in.
        ("our comparison;", 312.0, 702.58, 380.0, 712.24, 9.5, "URWPalladioL-Roma", 40),
    ]
    indexed = []
    for i, (txt, x0, y0, x1, y1, sz, font, bi) in enumerate(specs):
        indexed.append((bi, i, _mk_line([_sp(txt, x0, y0, x1, y1, oy, sz, font)], [x0, y0, x1, y1])))
    merged = merge_visual_line_dicts(indexed, page_width=612.0)
    left_lines = [m for m in merged if m["bbox"][0] < 305]
    right_lines = [m for m in merged if m["bbox"][0] >= 305]
    assert len(left_lines) == 1, left_lines
    assert left_lines[0]["text"] == "• Implementing locality and selectivity, we re-"
    assert len(right_lines) == 1 and right_lines[0]["text"] == "our comparison;"


def test_figure_labels_not_gap_merged_across_wide_spaces():
    # Two figure labels inside an image rect with a 10pt gap should stay separate label boxes.
    l1 = _mk_line([_sp("BiRefNet", 209.2, 100.0, 245.0, 109.5, 108.0, 9.5)], [209.2, 100.0, 245.0, 109.5])
    l2 = _mk_line([_sp("PDFNet", 255.2, 100.0, 286.0, 109.5, 108.0, 9.5)], [255.2, 100.0, 286.0, 109.5])
    merged = merge_visual_line_dicts(
        [(1, 0, l1), (2, 0, l2)],
        img_bboxes=[[40.0, 40.0, 560.0, 180.0]],
        page_width=612.0,
    )
    assert len(merged) == 2, merged


def _make_two_col_cross_page_col_pdf(path: Path, left_l1: str, left_l2: str, right_l1: str, right_l2: str) -> None:
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    # Populate left column top-to-bottom so order_page_blocks recognizes a standard two-column layout.
    for i in range(14):
        y = 60.0 + i * 38.0
        pg.insert_text((48, y), f"Left column body line {i} with ordinary English words inside.", fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 709.5), left_l1, fontsize=9.5, fontname="helv")
    pg.insert_text((62.2, 709.5), "•", fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 721.0), left_l2, fontsize=9.5, fontname="helv")
    pg.insert_text((312.0, 236.0), right_l1, fontsize=9.5, fontname="helv")
    pg.insert_text((312.0, 247.5), right_l2, fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 282.0), "• Next bullet item starts cleanly with capital letter.", fontsize=9.5, fontname="helv")
    # Place next bullet in left column above tail so it does not interfere with bottom-left tail.
    doc.save(str(path))
    doc.close()


def test_same_page_cross_column_list_continuation_merges_once(tmp_path: Path):
    pdf_path = tmp_path / "crosscol.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    for i in range(15):
        y = 60.0 + i * 32.0
        pg.insert_text((48, y), f"Left column ordinary prose line {i} ends here.", fontsize=9.5, fontname="helv")
        # Right column text starts below a top figure region (y >= 300) so the continuation block at
        # y=236 is placed as the FIRST right-column body block (like BiRefNet page 2).
        if i >= 9:
            pg.insert_text((312, 300.0 + (i - 9) * 32.0), f"Right column lower prose line {i} ends.", fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 709.5), "Implementing locality and selectivity, we inject", fontsize=9.5, fontname="helv")
    pg.insert_text((62.2, 709.5), "•", fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 721.0), "detail into the decoder block with a", fontsize=9.5, fontname="helv")
    pg.insert_text((312.0, 236.0), "lightweight compressor, and a guided gate decides", fontsize=9.5, fontname="helv")
    pg.insert_text((312.0, 247.5), "where raw detail enters the decoder features.", fontsize=9.5, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()
    parsed = parse_pdf(pdf_path, "crosscol", True)
    hits = [s for s in parsed.sentences if "Implementing locality and selectivity" in s.source_text]
    assert len(hits) == 1, [(s.kind, s.source_text) for s in parsed.sentences]
    s = hits[0]
    assert s.kind == "list_item"
    assert "with a lightweight compressor" in s.source_text
    assert s.source_text.rstrip().endswith("decoder features.")
    assert s.page_number == s.end_page_number
    assert len(s.segments) == 1 and s.segments[0][0] == s.page_number


def test_same_page_cross_column_no_merge_when_left_tail_is_terminal(tmp_path: Path):
    pdf_path = tmp_path / "crosscol_neg.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    for i in range(15):
        y = 60.0 + i * 32.0
        pg.insert_text((48, y), f"Left column ordinary prose line {i} ends here.", fontsize=9.5, fontname="helv")
        if i >= 9:
            pg.insert_text((312, 300.0 + (i - 9) * 32.0), f"Right column lower prose line {i} also ends.", fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 709.5), "This bullet already states one complete idea clearly.", fontsize=9.5, fontname="helv")
    pg.insert_text((62.2, 709.5), "•", fontsize=9.5, fontname="helv")
    pg.insert_text((77.5, 721.0), "It needs nothing more and finishes right here.", fontsize=9.5, fontname="helv")
    pg.insert_text((312.0, 236.0), "lightweight compressor starts a separate lowercase note", fontsize=9.5, fontname="helv")
    pg.insert_text((312.0, 247.5), "about filters and channels in the encoder block.", fontsize=9.5, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()
    parsed = parse_pdf(pdf_path, "crosscol_neg", True)
    s_left = [s for s in parsed.sentences if "This bullet already states" in s.source_text]
    s_right = [s for s in parsed.sentences if "lightweight compressor starts a separate" in s.source_text]
    assert len(s_left) == 1 and len(s_right) == 1
    assert "lightweight compressor" not in s_left[0].source_text


def test_reference_entries_not_split_by_author_initial_periods(tmp_path: Path):
    pdf_path = tmp_path / "refs_initials.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((312, 60), "REFERENCES", fontsize=10, fontname="hebo")
    lines = [
        (312.0, 90.0, "[53] C. He, R. Zhang, D.-P."),
        (330.0, 100.0, "Fan, K. Li, and S. Farsiu, “RUN: Reversible unfolding,” in ICML, 2025."),
        (312.0, 116.0, "[54] Z. Luo, N. Liu, and J. Han, “VSCode-v2,” IEEE TPAMI, 2026."),
    ]
    for x, y, t in lines:
        pg.insert_text((x, y), t, fontsize=8, fontname="helv")
    pg2 = doc.new_page(width=612, height=792)
    u_lines = [
        (315.0, 60.0, "[Liet al., 2014] Yin Li, Xiaodi Hou, Christof Koch, James M."),
        (326.0, 70.0, "Rehg, and Alan L. Yuille. The secrets of salient object segmentation."),
        (315.0, 90.0, "[Li and Yu, 2015] Guanbin Li and Yizhou Yu. Visual saliency, CVPR, 2015."),
    ]
    for x, y, t in u_lines:
        pg2.insert_text((x, y), t, fontsize=9, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()
    parsed = parse_pdf(pdf_path, "refs_initials", True)
    refs = [s for s in parsed.sentences if s.kind == "reference"]
    assert len(refs) == 4, [(r.page_number, r.source_text) for r in refs]
    assert all(REF_LABEL_ANY_RE.match(r.source_text) for r in refs)
    assert any("D.-P. Fan, K. Li" in r.source_text for r in refs)
    assert any("James M. Rehg" in r.source_text for r in refs)


def test_single_output_strips_json_struct_leaks_and_preserves_math_sets():
    from app.services.translator import looks_corrupt_json_leak, parse_model_payload, parse_single_output

    t1 = parse_single_output('• 我们将对 BiRefNet 的进展表述为通用原则——并追溯失败源于这些未满足的要求。”},{')
    assert t1 == '• 我们将对 BiRefNet 的进展表述为通用原则——并追溯失败源于这些未满足的要求。'

    t2 = parse_single_output('https://example.com 基准测试 (访问于 2026 年 10 月): 模型之一。”}]} 8 万/亿 图 表 5 和 7\n{"id":"x","text":"另一句"}')
    assert t2 == 'https://example.com 基准测试 (访问于 2026 年 10 月): 模型之一。'

    t3 = parse_single_output('{"id": "s1", "text": "这是干净的译文。"}')
    assert t3 == '这是干净的译文。'

    t4 = parse_single_output('骨干网络提取四个中间特征 {F}，阶段 s ∈ {0,1,2,3}。')
    assert '{F}' in t4 and '{0,1,2,3}' in t4

    assert looks_corrupt_json_leak('译文。”},{') is True
    assert looks_corrupt_json_leak('译文。”}]} 后面的') is True
    assert looks_corrupt_json_leak('干净的译文，包含 {F} 与 [13]。') is False

    p = parse_model_payload('{"id": "a", "text": "甲"}\n{"id": "b", "text": "乙"}', ['a', 'b'])
    assert p == {'a': '甲', 'b': '乙'}


def test_prose_clause_with_math_not_classified_as_formula():
    from app.services.protection import has_prose_clause_markers
    from app.services.pdf_parser import is_formula_text
    from app.services.layout_service import _is_math_line

    s = "s ∈ R,C×h×wr whereCr = 96for all stages."
    assert has_prose_clause_markers(s) is True
    assert is_formula_text(s, "URWPalladioL-Roma", 9.5, 9.5) is False
    assert _is_math_line(s, "URWPalladioL-Roma") is False

    # Real display equations stay math.
    assert _is_math_line("L = Lpix + Lbdr, (13)", "CMMI10") is True
    assert is_formula_text("Ps = S2D(I) ∈ R^{3k}", "CMMI10", 9.5, 9.5) is True


def test_section_number_not_stolen_by_foreign_column_baseline_group():
    # BiRefNet page 16: left '6' + 'LIMITATIONS' share baseline oy=167.01 with 11.55pt gap; right column
    # reference line sits at oy=163.95 (3.06pt higher) and would previously pull '6' into its group.
    indexed = [
        (15, 0, _mk_line([_sp("[2] D.-P. Fan, objects in clutter,", 330.0, 155.5, 564.0, 165.0, 163.95, 8.0)], [330.0, 155.5, 564.0, 165.0])),
        (7, 0, _mk_line([_sp("6", 48.28, 158.55, 54.39, 169.55, 167.01, 11.0, "NimbusSanL-Bold")], [48.28, 158.55, 54.39, 169.55])),
        (7, 1, _mk_line([
            _sp("L", 65.94, 158.55, 73.5, 169.55, 167.01, 11.0, "NimbusSanL-Bold"),
            _sp("IMITATIONS", 73.21, 160.2, 127.37, 169.55, 167.01, 8.8, "NimbusSanL-Bold"),
        ], [65.94, 158.55, 127.37, 169.55])),
    ]
    merged = merge_visual_line_dicts(indexed, page_width=612.0)
    left = [m for m in merged if m["bbox"][0] < 305]
    assert len(left) == 1 and left[0]["text"] == "6 LIMITATIONS"


def test_number_re_handles_glued_decimals_without_fractional_tail_integers():
    from app.services.translator import NUMBER_RE, _numeric_counter

    # K3 report real failures: glued decimals must yield 2.5 / 0.1, never bare '5' or '1'.
    s1 = "These architectural advances, combined with refined data and training recipes, yield an approximately2.5×improvement in overall scaling efficiency over Kimi K2 [59]."
    s2 = "Weight decay is set to0.1throughout."
    n1 = _numeric_counter(s1)
    n2 = _numeric_counter(s2)
    assert "2.5" in n1 and "5" not in n1, n1
    assert "0.1" in n2 and "1" not in n2, n2

    # Equivalent model outputs pass numeric presence.
    assert _numeric_counter("这些架构进展与数据配方使整体扩展效率提升约 2.5 倍")["2.5"] >= 1
    assert _numeric_counter("权重衰减始终设为 0.1。")["0.1"] >= 1

    # Non-glued decimals, thousands and codes behave correctly.
    assert _numeric_counter("with a1%linear warmup") == {} or "1" not in _numeric_counter("with a1%linear warmup")
    n3 = _numeric_counter("improves by 1.6points over baseline with 1,024 tokens")
    assert "1.6" in n3 and "1" not in n3 and "1024" in n3, n3
    assert "2" not in _numeric_counter("over Kimi K2 architecture")


def test_code_config_label_recognition_safe():
    from app.services.protection import is_code_config_label

    assert is_code_config_label("torch.compile flash_attn") is True
    assert is_code_config_label("1024×1024 torch eager torch.compile") is True
    assert is_code_config_label("torch eager") is True
    assert is_code_config_label("triton minitriton") is True

    # Never preserve real prose sentences or section headings.
    assert is_code_config_label("Kernel fusion improves memory locality") is False
    assert is_code_config_label("Weight decay is set to0.1throughout.") is False
    assert is_code_config_label("Attention Residuals allows each layer to attend") is False
    assert is_code_config_label("1 INTRODUCTION") is False
    assert is_code_config_label("2 RELATED WORK") is False


def test_translation_engine_preserves_code_labels_and_validates_glued_decimals():
    import asyncio
    from app.services.translator import BatchItem, TranslationEngine

    async def _run():
        class FakeProvider:
            async def chat(self, messages, **kwargs):
                payload = str(messages)
                if kwargs.get("json_mode") is False:
                    return "这些架构进展与训练策略使整体扩展效率提升约 2.5 倍 __AC0__。"
                return '{"translations": [{"id": "s1", "text": "这些架构进展与训练策略使整体扩展效率提升约 2.5 倍 __AC0__。"}, {"id": "s2", "text": "权重衰减全程设为 0.1。"}]}'

        engine = TranslationEngine(FakeProvider(), prompt_profile="hy_mt3")
        items = [
            BatchItem("s1", "These advances yield an approximately2.5×improvement over Kimi K2 [59].", "paragraph"),
            BatchItem("s2", "Weight decay is set to0.1throughout.", "paragraph"),
            BatchItem("s3", "torch.compile flash_attn", "paragraph"),
        ]
        outs, failures = await engine.translate_batch(items, max_attempts=2)
        assert failures == {}, failures
        by_id = {o.sentence_id: o.translation for o in outs}
        assert "2.5" in by_id["s1"]
        assert "0.1" in by_id["s2"]
        assert by_id["s3"] == "torch.compile flash_attn"

    asyncio.run(_run())


def test_same_page_merge_never_joins_distant_figure_legend_columns(tmp_path: Path):
    from app.services.protection import is_code_config_label

    # Left block at x=143.8 (left column) and distant right-column legend blocks at x=401.7,
    # ordered left-block first so naive 'x0 right of prev_x0' alignment would try to merge them.
    pdf_path = tmp_path / "legend_cols.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((48.0, 80.0), "Ordinary body paragraph describing benchmark kernels clearly.", fontsize=10.5, fontname="helv")
    pg.insert_text((48.0, 120.0), "Another normal sentence line with regular English words.", fontsize=10.5, fontname="helv")
    pg.insert_text((143.8, 150.0), "1024×1024", fontsize=6.0, fontname="helv")
    pg.insert_text((401.7, 152.0), "torch eager", fontsize=6.0, fontname="helv")
    pg.insert_text((401.7, 160.0), "torch.compile", fontsize=6.0, fontname="helv")
    pg.insert_text((401.7, 168.0), "triton", fontsize=6.0, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()
    parsed = parse_pdf(pdf_path, "legend_cols", True)
    texts = [s.source_text for s in parsed.sentences]
    mixed = [t for t in texts if "1024×1024" in t and "torch" in t]
    assert not mixed, texts
    # Pure code labels stay safe local-preserved labels (never retried as prose).
    assert is_code_config_label("torch.compile flash_attn") is True


def test_person_name_list_preservation_safety():
    from app.services.protection import is_person_name_list

    assert is_person_name_list("Fuxuan Gao Hongcheng Gao Jingyue Gao Tong Gao Weijia Gao") is True
    assert is_person_name_list("M. C. Jianfeng Cai Xinyuan Cai") is True
    assert is_person_name_list("The listing of contributors is in alphabetical order based on their last names") is False
    assert is_person_name_list("SiTU-GLU therefore matches SwiGLU to first order around the origin") is False
    assert is_person_name_list("Weight decay is set to0.1throughout.") is False


def test_smallcaps_header_and_lettered_appendix_references_state(tmp_path: Path):
    from app.services.pdf_parser import merge_visual_line_dicts, parse_pdf

    # Small-caps span sequence 'T'(9pt) 'ECHNICAL'(7.2pt) ' R'(9pt) 'EPORT'(7.2pt) on identical baseline
    # must read left-to-right 'TECHNICAL REPORT', never scrambled by -size sorting.
    oy = 34.09
    l1 = _mk_line([
        _sp("T", 461.33, 25.8, 466.81, 36.61, oy, 8.97),
        _sp("ECHNICAL", 467.26, 27.46, 506.62, 36.1, oy, 7.17),
        _sp(" R", 506.62, 25.8, 515.28, 36.61, oy, 8.97),
        _sp("EPORT", 515.73, 27.46, 539.78, 36.1, oy, 7.17),
    ], [461.33, 25.8, 539.78, 36.61])
    m = merge_visual_line_dicts([(0, 1, l1)], page_width=612.0)
    assert len(m) == 1 and m[0]["text"] == "TECHNICAL REPORT", m

    # Lettered appendix heading 'A Contributions' closes References state -> appendix prose translated.
    pdf_path = tmp_path / "appendix_close.pdf"
    doc = pymupdf.open()
    pg = doc.new_page(width=612, height=792)
    pg.insert_text((72, 60), "References", fontsize=12, fontname="hebo")
    pg.insert_text((72, 90), "[1] A. Author, B. Author, A paper title. In: Proc. of CVPR. 2024.", fontsize=10)
    pg.insert_text((72, 200), "A", fontsize=12, fontname="hebo")
    pg.insert_text((92, 200), "Contributions", fontsize=12, fontname="hebo")
    pg.insert_text((72, 225), "This appendix derives the updates used in our method and proves convergence.", fontsize=10)
    pg.insert_text((72, 238), "The remaining paragraphs explain the properties of our proposed estimator.", fontsize=10)
    doc.save(str(pdf_path))
    doc.close()
    parsed = parse_pdf(pdf_path, "appendix_close", True)
    refs = [s for s in parsed.sentences if s.kind == "reference"]
    assert len(refs) == 1, [(r.page_number, r.source_text) for r in refs]
    body = [s for s in parsed.sentences if "This appendix derives" in s.source_text]
    assert len(body) == 1 and body[0].kind in ("paragraph", "list_item")
    assert not body[0].preserve_by_default


def test_pseudocode_assignment_statement_kept_like_formula():
    from app.services.protection import is_pseudocode_statement
    from app.services.pdf_parser import parse_pdf

    line = "3 α ← desc_sort(s − β, axis=1)[:, k:k+1] 4 β ← desc_sort(s − α, axis=0)[mk/n: mk/n+1] 5 end"
    assert is_pseudocode_statement(line) is True
    assert is_pseudocode_statement("Weight decay is set to0.1throughout.") is False
    assert is_pseudocode_statement("The mapping x ← y is shown in the figure.") is False

    import asyncio
    from app.services.translator import BatchItem, TranslationEngine

    class _P:
        async def chat(self, messages, **kwargs):
            raise AssertionError("Pseudocode line must not be sent to LLM")

    async def _run():
        eng = TranslationEngine(_P(), prompt_profile="hy_mt3")
        outs, fails = await eng.translate_batch([BatchItem("p1", line, "paragraph")])
        assert fails == {}
        assert len(outs) == 1 and outs[0].translation == line

    asyncio.run(_run())


def test_visual_line_tail_overlap_and_inline_math_gap_member_boxes():
    """Regression: same-baseline tail fragment 'i denotes' must merge; inline math gap bridges text
    but keeps member_bboxes disjoint from the formula island; equation number '(14)' stays separate."""
    import pymupdf
    from app.services.pdf_parser import merge_visual_line_dicts

    def mk_line(x0, oy, x1, txt, fs=10.0, font="NimbusRomNo9L-Regu"):
        return {
            "dir": (1, 0), "bbox": [x0, oy - 8, x1, oy + 2],
            "spans": [{"text": txt, "size": fs, "bbox": [x0, oy - 8, x1, oy + 2], "origin": (x0, oy), "font": font, "color": 0}],
        }

    # Case 1: wide cluster then overlapping right-tail fragment on exact same baseline
    indexed = [
        (1, 0, mk_line(54, 64.0, 90, "Here, T s")),
        (1, 1, mk_line(85, 64.0, 262, "i represents the saliency texture vector, T a", font="CMMI7")),
        (1, 2, mk_line(256, 64.0, 297, "i denotes", font="CMMI7")),
    ]
    m = merge_visual_line_dicts(indexed, page_width=612.0)
    assert len(m) == 1, m
    assert "i denotes" in m[0]["text"]

    # Case 2: inline formula island between prose fragments on baseline 194.3 -> bridge text, keep gap out of member boxes
    indexed2 = [
        (2, 0, mk_line(315, 194.3, 458, "mean value, and is defined as E")),
        (2, 1, mk_line(463, 190.3, 468, "1", fs=7.0)),  # numerator on different origin
        (2, 2, mk_line(472, 186.8, 489, "PN", fs=9.0, font="CMMI7")),  # sum glyph on offset origin
        (2, 3, mk_line(462, 197.7, 469, "N", fs=7.0, font="CMMI7")),  # denominator on offset origin
        (2, 4, mk_line(483, 194.3, 558, "i=1 ϕ(i, j), where", font="NimbusRomNo9L-Regu")),
    ]
    m2 = merge_visual_line_dicts(indexed2, page_width=612.0)
    line_main = next(x for x in m2 if "mean value" in x["text"])
    assert "where" in line_main["text"], line_main["text"]
    for bx in line_main["member_bboxes"]:
        # No single member box may span across the math island (458..483) — math pixels must never be erased
        assert not (bx[0] < 466 and bx[2] > 478), f"member box covers inline math gap: {bx}"

    # Case 3: pure equation number '(14)' on right never bridged into body prose line
    indexed3 = [
        (3, 0, mk_line(54, 120.0, 240, "where I and P denote the input image")),
        (3, 1, mk_line(282, 120.0, 297, "(14)")),
    ]
    m3 = merge_visual_line_dicts(indexed3, page_width=612.0)
    texts = [x["text"] for x in m3]
    assert any("(14)" in t for t in texts) and not any("(14)" in t and "where" in t for t in texts), texts
