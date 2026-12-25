from __future__ import annotations

import asyncio
import json
import os
import time
from io import BytesIO
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw
from fastapi.testclient import TestClient

from conftest import AppHarness, make_pdf_bytes, parse_and_translate_sync
from app.services.instance_guard import DataDirInstanceGuard, InstanceLockError
from app.services.layout_service import _looks_like_author_names
from app.services.providers import ModelError


def _two_page_layout_pdf() -> bytes:
    doc = pymupdf.open()
    p = doc.new_page(width=595, height=842)
    p.insert_text((90, 48), "Layout Preserving Translation Study", fontsize=16)
    p.insert_text((118, 74), "Yao Yuan, Wutao Liu, Pan Gao and Jie Qin", fontsize=10)
    p.insert_text((132, 92), "Nanjing University of Aeronautics and Astronautics", fontsize=9.5)
    p.insert_text((145, 108), "ayuan@example.edu.cn, jieqin@example.edu.cn", fontsize=9)
    p.insert_text((52, 138), "Abstract", fontsize=11)
    p.insert_textbox(
        pymupdf.Rect(52, 154, 543, 238),
        "Unsupervised detection benefits from cross domain cues. Our framework transfers knowledge without manual labels. Experiments demonstrate consistent gains across three benchmarks.",
        fontsize=10,
    )
    p.insert_textbox(
        pymupdf.Rect(52, 262, 286, 515),
        "Left column proposes a progressive curriculum strategy for target adaptation. The module refines pseudo labels iteratively and avoids confirmation bias during early training. Quantitative results validate each design choice clearly.",
        fontsize=10,
    )
    p.insert_textbox(
        pymupdf.Rect(315, 262, 545, 515),
        "Right column evaluates network generalization under domain shift. We compare against supervised baselines with identical backbones. Ablation studies confirm robustness under severe illumination changes.",
        fontsize=10,
    )
    p.insert_text((60, 560), "(12)", fontsize=11)
    p.insert_textbox(
        pymupdf.Rect(52, 590, 286, 745),
        "Following sections describe implementation details and training schedules. All models are optimized using standard settings.",
        fontsize=10,
    )

    p2 = doc.new_page(width=595, height=842)
    p2.insert_textbox(
        pymupdf.Rect(52, 80, 543, 320),
        "Second page continues the experimental analysis with additional datasets. Table values remain unchanged when preserved automatically. Conclusions summarize the main findings clearly.",
        fontsize=11,
    )
    doc.set_metadata({"title": "Layout Preserving Translation Study"})
    b = doc.tobytes()
    doc.close()
    return b


def test_instance_guard_exclusive_and_release(tmp_path):
    d = tmp_path / "lib"
    g1 = DataDirInstanceGuard(d)
    g2 = DataDirInstanceGuard(d)
    g1.acquire(18701)
    try:
        assert (d / "instance-info.json").is_file()
        info = json.loads((d / "instance-info.json").read_text(encoding="utf-8"))
        assert info["port"] == 18701
        with pytest.raises(InstanceLockError):
            g2.acquire(18702)
        # Failed acquire never clobbers the live instance's info file or lock.
        assert json.loads((d / "instance-info.json").read_text(encoding="utf-8"))["port"] == 18701
    finally:
        g1.release()
    # After release another instance can take over immediately.
    g2.acquire(18703)
    try:
        assert json.loads((d / "instance-info.json").read_text(encoding="utf-8"))["port"] == 18703
    finally:
        g2.release()
    assert not (d / "instance-info.json").exists()


def test_instance_guard_rebind_paths_moves_lock_transactionally(tmp_path):
    d_old = tmp_path / "old-lib"
    d_new = tmp_path / "new-lib"
    d_new.mkdir(parents=True)
    g = DataDirInstanceGuard(d_old)
    g.acquire(18711)
    try:
        g.rebind_paths(d_new)
        # Old lock released, new lock held by same guard.
        other_old = DataDirInstanceGuard(d_old)
        other_old.acquire(18712)
        other_old.release()
        other_new = DataDirInstanceGuard(d_new)
        with pytest.raises(InstanceLockError):
            other_new.acquire(18713)
        assert json.loads((d_new / "instance-info.json").read_text(encoding="utf-8"))["port"] == 18711
    finally:
        g.release()


def test_second_backend_same_data_dir_refused(tmp_path):
    shared = tmp_path / "shared"
    with AppHarness(shared) as h1:
        assert h1.client.get("/api/health").json()["ok"] is True
        h2 = AppHarness(shared)
        with pytest.raises(Exception) as excinfo:
            with TestClient(h2.app):
                pass
        assert "实例锁" in str(excinfo.value) or "已有" in str(excinfo.value)
        # First backend is completely unharmed and still serves requests.
        assert h1.client.get("/api/health").json()["ok"] is True
        assert list(h1.app.state.db.query_one("PRAGMA integrity_check").values())[0] == "ok"


def test_failed_pages_auto_retry_preserves_numbers_and_recovers(make_harness):
    with make_harness("failed-retry") as h:
        c = h.client
        d = parse_and_translate_sync(h, _two_page_layout_pdf(), "layout.pdf")
        assert d["parse_status"] == "ready"
        did = d["id"]
        db = h.app.state.db

        # Reproduce real user DB state: pages 1 marked failed with numeric-table and ordinary failed rows.
        row_num = db.query_one(
            "SELECT sentence_id, page_id FROM sentences WHERE document_id=? AND page_number=1 AND is_manually_edited=0 ORDER BY order_index ASC LIMIT 1",
            (did,),
        )
        row_txt = db.query_one(
            "SELECT sentence_id FROM sentences WHERE document_id=? AND page_number=1 AND is_manually_edited=0 ORDER BY order_index DESC LIMIT 1",
            (did,),
        )
        numeric_src = "M ↓ Fβ ↑ Eξ ↑ M ↓ Fβ ↑ Eξ ↑ LVNet 2019 F .021 .751 .92 .015 .628 .845 MJRB 2022 F .016 .802 .933 .010 .707 .890"
        from app.services.protection import is_dense_numeric_data
        assert is_dense_numeric_data(numeric_src)
        with db.connect(write=True) as conn:
            conn.execute("UPDATE pages SET status='failed', completed_at=NULL WHERE page_id=?", (row_num["page_id"],))
            conn.execute(
                "UPDATE sentences SET source_text=?, kind='paragraph', translation_status='failed', final_translation=NULL WHERE sentence_id=?",
                (numeric_src, row_num["sentence_id"]),
            )
            conn.execute(
                "UPDATE sentences SET translation_status='failed', final_translation=NULL WHERE sentence_id=?",
                (row_txt["sentence_id"],),
            )
            conn.execute("UPDATE translation_tasks SET status='queued', current_page=1 WHERE document_id=?", (did,))

        provider = h.provider
        provider.calls.clear()

        async def drain():
            for _ in range(5):
                t = db.query_one("SELECT * FROM translation_tasks WHERE document_id=? AND status IN ('queued','running')", (did,))
                if not t:
                    return
                with db.connect(write=True) as conn:
                    conn.execute("UPDATE translation_tasks SET status='running' WHERE id=?", (t["id"],))
                await h.app.state.worker._run_translation_task(t["id"], did)

        c.portal.call(drain)
        p1 = c.get(f"/api/documents/{did}/pages/1").json()["page"]
        assert p1["status"] == "completed", p1.get("error_message")
        num_after = db.query_one("SELECT translation_status, final_translation FROM sentences WHERE sentence_id=?", (row_num["sentence_id"],))
        assert num_after["translation_status"] == "preserved"
        assert num_after["final_translation"] == numeric_src
        # Numeric table row was never sent to the LLM.
        all_prompts = " ".join(m["content"] for call in provider.calls for m in call["messages"])
        assert numeric_src not in all_prompts
        t_after = db.query_one("SELECT status FROM translation_tasks WHERE document_id=? ORDER BY created_at DESC LIMIT 1", (did,))
        assert t_after["status"] == "completed"


def test_non_sentence_label_auto_preserved_and_placed_units_never_overlap(make_harness):
    from app.services.protection import is_non_sentence_label

    assert is_non_sentence_label("GAP Sigmoid Conv Conv")
    assert not is_non_sentence_label("Our method improves accuracy by 12.5% on datasets.")
    assert not is_non_sentence_label("Unified Unsupervised Salient Object Detection via Knowledge Transfer")
    assert not is_non_sentence_label("Exportable Scientific Results")
    from app.services.protection import is_table_header_list_row
    from app.services.translator import _numeric_counter
    assert is_non_sentence_label("GAP Sigmoid Conv Conv") and not is_table_header_list_row("Exportable Scientific Results")
    assert not is_table_header_list_row("1 INTRODUCTION D")
    assert is_table_header_list_row("Methods TR DAVIS-S (92) HRSOD-TE (400) UHRSD-TE (988)")
    assert is_table_header_list_row("DIS-TE1 DIS-TE2 DIS-TE3 DIS-TE4 DIS-VD Image GT BiRefNet-V2 PDFNet DiffDIS MVANet BiRefNet InSPyReNet GenPercept IS-Net")
    for zh_ok in ("在 Hugging Face 上超过 2700 万次下载", "在 Hugging Face 上超过两千七百万次下载", "超过 2.7 千万次下载"):
        sc, dc = _numeric_counter("more than 27 million downloads on Hugging Face"), _numeric_counter(zh_ok)
        assert all(dc.get(k, 0) >= v for k, v in sc.items()), (zh_ok, sc, dc)

    with make_harness("label-preserve") as h:
        c = h.client
        d = parse_and_translate_sync(h, _two_page_layout_pdf(), "lblrow.pdf")
        did = d["id"]
        db = h.app.state.db
        srow = db.query_one("SELECT sentence_id, page_id FROM sentences WHERE document_id=? AND page_number=1 ORDER BY order_index ASC LIMIT 1", (did,))
        with db.connect(write=True) as conn:
            conn.execute(
                "UPDATE sentences SET source_text='GAP Sigmoid Conv Conv', kind='paragraph', translation_status='failed', final_translation=NULL WHERE sentence_id=?",
                (srow["sentence_id"],),
            )
            conn.execute("UPDATE pages SET status='failed' WHERE page_id=?", (srow["page_id"],))
            conn.execute("UPDATE translation_tasks SET status='queued' WHERE document_id=?", (did,))
        h.provider.calls.clear()

        async def drain_once():
            t = db.query_one("SELECT * FROM translation_tasks WHERE document_id=? AND status IN ('queued','running')", (did,))
            with db.connect(write=True) as conn:
                conn.execute("UPDATE translation_tasks SET status='running' WHERE id=?", (t["id"],))
            await h.app.state.worker._run_translation_task(t["id"], did)

        c.portal.call(drain_once)
        after = db.query_one("SELECT translation_status, final_translation FROM sentences WHERE sentence_id=?", (srow["sentence_id"],))
        assert after["translation_status"] == "preserved" and after["final_translation"] == "GAP Sigmoid Conv Conv"
        assert db.query_one("SELECT status FROM pages WHERE page_id=?", (srow["page_id"],))["status"] == "completed"
        all_prompts = " ".join(m["content"] for call in h.provider.calls for m in call["messages"])
        assert "GAP Sigmoid Conv Conv" not in all_prompts

        # Every unit in _raw_geometry has exact_fs locked and simulated drawn lines never overlap other units.
        layout = h.app.state.layout_service
        geom = layout._raw_geometry(did, 1)
        items_by_id = {it["id"]: it for it in c.get(f"/api/documents/{did}/pages/1").json()["items"]}
        drawn_rects = []
        for u in geom["units"]:
            assert u.get("exact_fs"), "unit must have exact_fs locked by placement pass"
            text, _, so = layout._unit_text_and_spans(u, items_by_id, geom.get("preserved_emails") or [])
            lay = layout._compute_unit_layout(u, text, font_style_override=so, page_w=geom["width"])
            for dline in lay["lines"]:
                fsz = lay["fs"]
                drawn_rects.append((u["unit_id"], pymupdf.Rect(dline["x"], dline["y"] - fsz * 0.86, dline["x"] + dline["w"], dline["y"] + fsz * 0.22)))
        for i in range(len(drawn_rects)):
            for j in range(i + 1, len(drawn_rects)):
                if drawn_rects[i][0] == drawn_rects[j][0]:
                    continue
                inter = drawn_rects[i][1] & drawn_rects[j][1]
                assert inter.is_empty or inter.height < 2.0 or inter.width < 3.0, f"placed lines overlap: {drawn_rects[i]} vs {drawn_rects[j]}"


def test_persistent_failure_auto_retry_is_bounded(make_harness):
    from conftest import ScriptedProvider

    def responder(entry, n):
        payload_txt = entry["messages"][-1]["content"]
        if "NEVERZHXYZ" in payload_txt and entry["json_mode"]:
            data = json.loads(payload_txt)
            out = [{"id": t["id"], "text": t["text"]} for t in data.get("translations", [])]
            return json.dumps({"translations": out}, ensure_ascii=False)
        return None

    with make_harness("bounded-retry", provider=ScriptedProvider(responder=responder)) as h:
        c = h.client
        pdf = make_pdf_bytes([
            "Alpha normal sentence works fine. NEVERZHXYZ stubborn phrase remains untranslated forever here."
        ])
        d = parse_and_translate_sync(h, pdf, "stubborn.pdf")
        did = d["id"]
        db = h.app.state.db
        srow = db.query_one("SELECT sentence_id, page_id FROM sentences WHERE document_id=? AND source_text LIKE '%NEVERZHXYZ%'", (did,))
        assert srow is not None
        with db.connect(write=True) as conn:
            conn.execute("UPDATE sentences SET translation_status='failed', final_translation=NULL WHERE sentence_id=?", (srow["sentence_id"],))
            conn.execute("UPDATE pages SET status='failed' WHERE page_id=?", (srow["page_id"],))
            conn.execute("UPDATE translation_tasks SET status='queued' WHERE document_id=?", (did,))
        h.provider.calls.clear()

        async def drain_once():
            t = db.query_one("SELECT * FROM translation_tasks WHERE document_id=? AND status IN ('queued','running')", (did,))
            with db.connect(write=True) as conn:
                conn.execute("UPDATE translation_tasks SET status='running' WHERE id=?", (t["id"],))
            await h.app.state.worker._run_translation_task(t["id"], did)

        # Must terminate on its own without infinite retries on the failed page.
        c.portal.call(drain_once)
        assert len(h.provider.calls) < 120
        t_after = db.query_one("SELECT status FROM translation_tasks WHERE document_id=?", (did,))
        assert t_after["status"] in ("failed", "completed")


def test_layout_geometry_formula_author_protection_and_dual_pdf_export(make_harness):
    with make_harness("layout-geom") as h:
        c = h.client
        d = parse_and_translate_sync(h, _two_page_layout_pdf(), "layout.pdf")
        did = d["id"]
        layout = h.app.state.layout_service

        geom = layout._raw_geometry(did, 1)
        # Every alignment group appears in at most one unit.
        all_g = [g for u in geom["units"] for g in u["group_ids"]]
        assert len(all_g) == len(set(all_g))
        assert geom["units"]

        with pymupdf.open(str(h.app.state.doc_service.pdf_path_for(h.app.state.doc_service.get_row(did)))) as pdf:
            pg0 = pdf.load_page(0)
            for probe in ("Yao Yuan", "ayuan@example.edu.cn", "(12)"):
                r = pg0.search_for(probe)[0]
                cx, cy = (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2
                for u in geom["units"]:
                    for rr in u["redact"]:
                        rect = pymupdf.Rect(rr)
                        assert not (rect.x0 <= cx <= rect.x1 and rect.y0 <= cy <= rect.y1), f"{probe} would be redacted!"

        # Original page image endpoint supports high-DPI zoom rendering (>=230).
        r230 = c.get(f"/api/documents/{did}/pages/1/image?dpi=230")
        assert r230.status_code == 200 and r230.content[:2] == b"\xff\xd8"
        im = Image.open(BytesIO(r230.content))
        assert im.width >= int(595 * 230 / 72 * 0.95)
        # Above max returns validation error cleanly (422), not silent mismatch.
        assert c.get(f"/api/documents/{did}/pages/1/image?dpi=999").status_code == 422

        # Rendered layout page image is valid JPEG and invalidates cache on sentence edit.
        t1 = c.get(f"/api/documents/{did}/translated-pages/1/image?dpi=130")
        assert t1.status_code == 200 and t1.content[:2] == b"\xff\xd8"
        page_json = c.get(f"/api/documents/{did}/pages/1").json()
        assert "sentence_bboxes" in page_json and "translated_boxes" in page_json
        target_item = next(it for it in page_json["items"] if it["kind"] == "paragraph")
        s0 = target_item["sentence_ids"][0]
        srow = h.app.state.db.query_one("SELECT revision FROM sentences WHERE sentence_id=?", (s0,))
        edit_text = "全新人工修订后的独特译文字符串XYZ。"
        ru = c.patch(f"/api/sentences/{s0}", json={"text": edit_text, "base_revision": srow["revision"]})
        assert ru.status_code == 200, ru.text
        # Export dual layout PDF synchronously (fresh geometry/text, no stale cache issue).
        pdf_bytes = layout.build_dual_layout_pdf(did, 1, 2)
        assert pdf_bytes[:4] == b"%PDF"
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as out_pdf:
            assert len(out_pdf) == 2
            pg = out_pdf.load_page(0)
            assert pg.rect.width > 595 * 2 and abs(pg.rect.height - 842) < 1
            left_txt = pg.get_text(clip=pymupdf.Rect(0, 0, pg.rect.width / 2, pg.rect.height))
            right_txt = pg.get_text(clip=pymupdf.Rect(pg.rect.width / 2, 0, pg.rect.width, pg.rect.height))
            assert "Yao Yuan" in left_txt and "Yao Yuan" in right_txt  # author names preserved verbatim on both
            assert "ayuan@example.edu.cn" in right_txt
            assert "(12)" in right_txt
            assert edit_text in right_txt, f"edited translation missing from exported right page: {right_txt[:400]}"

        # Geometry cache reuses computation on unchanged content and invalidates when sentence text changes.
        layout2 = h.app.state.layout_service
        calls_n = {"n": 0}
        orig_compute = layout2._compute_raw_geometry

        def counting_compute(d_id, p_no):
            calls_n["n"] += 1
            return orig_compute(d_id, p_no)

        layout2._compute_raw_geometry = counting_compute
        with layout2._geom_lock:
            layout2._geom_cache.clear()
        try:
            g_a = layout2._raw_geometry(did, 1)
            g_b = layout2._raw_geometry(did, 1)
            assert calls_n["n"] == 1, f"expected cache hit on second call, got {calls_n['n']} computes"
            # Change a sentence's final_translation via API -> _page_text_sig changes -> cache miss -> recompute.
            it0 = next(it for it in c.get(f"/api/documents/{did}/pages/1").json()["items"] if it["sentence_ids"])
            s0 = it0["sentence_ids"][0]
            srev = h.app.state.db.query_one("SELECT revision FROM sentences WHERE sentence_id=?", (s0,))["revision"]
            ru2 = c.patch(f"/api/sentences/{s0}", json={"text": "触发几何缓存失效的新译文。", "base_revision": srev})
            assert ru2.status_code == 200, ru2.text
            layout2._raw_geometry(did, 1)
            assert calls_n["n"] == 2, f"expected cache invalidation after edit, got computes={calls_n['n']}"
        finally:
            layout2._compute_raw_geometry = orig_compute

        # HTTP layout-pdf export route also works.
        r_exp = c.get(f"/api/documents/{did}/export/layout-pdf?start_page=1&end_page=2")
        assert r_exp.status_code == 200 and r_exp.content[:4] == b"%PDF"


def _overlap_frac(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    area_a = max(0.01, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(0.01, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / min(area_a, area_b)


def test_translated_boxes_per_group_precise_and_after_split(make_harness):
    with make_harness("group-boxes") as h:
        c = h.client
        d = parse_and_translate_sync(h, _two_page_layout_pdf(), "gb.pdf")
        did = d["id"]
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        tb = pg["translated_boxes"]
        items = [it for it in pg["items"] if tb.get(it["id"])]
        assert len(items) >= 3
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                for a in tb[items[i]["id"]]:
                    for b in tb[items[j]["id"]]:
                        assert _overlap_frac(a, b) < 0.3, f"Overlapping group boxes for {items[i]['id']} and {items[j]['id']}"

        # Split first group and verify each part's box center resolves uniquely to that part via smallest-area hit test.
        target = items[0]
        r = c.post(f"/api/documents/{did}/alignments/{target['id']}/split", json={"parts": ["第一部分独立译文甲。", "第二部分独立译文乙。"]})
        assert r.status_code == 200, r.text
        pg2 = c.get(f"/api/documents/{did}/pages/1").json()
        tb2 = pg2["translated_boxes"]
        sids = set(target["sentence_ids"])
        parts_items = [it for it in pg2["items"] if sids & set(it["sentence_ids"])]
        assert len(parts_items) == 2
        for p in parts_items:
            assert tb2.get(p["id"]), f"missing precise translated_boxes for split group {p['id']}"

        for target_p in parts_items:
            b = tb2[target_p["id"]][0]
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            # Simulate frontend findHitBBox over all group boxes.
            best_key, best_area = None, float("inf")
            for gid, rects in tb2.items():
                if gid.startswith("fl:"):
                    continue
                for rr in rects:
                    if rr[0] - 1.5 <= cx <= rr[2] + 1.5 and rr[1] - 1.2 <= cy <= rr[3] + 1.2:
                        area = max(1.0, (rr[2] - rr[0]) * (rr[3] - rr[1]))
                        if area < best_area:
                            best_area, best_key = area, gid
            assert best_key == target_p["id"], f"clicking part box resolved to {best_key} instead of {target_p['id']}"


def test_figure_label_patch_and_author_heuristic(make_harness):
    with make_harness("flabel-patch") as h:
        c = h.client
        d = parse_and_translate_sync(h, make_pdf_bytes(["Simple paper body sentence for label patch test."]), "lbl.pdf")
        did = d["id"]
        db = h.app.state.db
        with db.connect(write=True) as conn:
            conn.execute(
                "INSERT INTO figure_labels(label_id, document_id, page_number, bbox_json, origin, source_text, translation, is_manually_edited, updated_at) "
                "VALUES('fltest1', ?, 1, '[50,50,120,70]', 'ocr', 'Deep Network', '深度网络', 0, '2026-12-23T00:00:00Z')",
                (did,),
            )
        r = c.patch(f"/api/documents/{did}/figure-labels/fltest1", json={"text": "预训练网络"})
        assert r.status_code == 200 and r.json()["translation"] == "预训练网络"
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        fl = next(x for x in pg["figure_labels"] if x["label_id"] == "fltest1")
        assert fl["translation"] == "预训练网络" and fl["is_manually_edited"] == 1
        # Non-destructive label sync must NOT wipe manual or existing labels.
        layout = h.app.state.layout_service
        layout._sync_vector_labels_to_db(did, 1)
        still = db.query_one("SELECT translation FROM figure_labels WHERE label_id='fltest1'")
        assert still is not None and still["translation"] == "预训练网络"

        assert c.patch(f"/api/documents/{did}/figure-labels/fltest1", json={"text": "  "}).status_code == 400
        assert c.patch(f"/api/documents/{did}/figure-labels/missing-id", json={"text": "x"}).status_code == 404

        assert _looks_like_author_names("Yao Yuan, Wutao Liu, Pan Gao and Jie Qin")
        assert not _looks_like_author_names("Nanjing University of Aeronautics and Astronautics")

        # Reparse must clean stale figure labels and OCR-done flags from previous geometry.
        with db.connect(write=True) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO app_settings(key, value_json, updated_at) VALUES(?, '{}', '2026-12-23T00:00:00Z')",
                (f"ocr_done:{did}:1",),
            )
        rr = c.post(f"/api/documents/{did}/reparse", json={"confirm_discard_edits": True})
        assert rr.status_code == 200, rr.text
        assert db.query_one("SELECT COUNT(*) AS c FROM figure_labels WHERE document_id=?", (did,))["c"] == 0
        assert db.query_one("SELECT COUNT(*) AS c FROM app_settings WHERE key LIKE ?", (f"ocr_done:{did}:%",))["c"] == 0


def test_cross_page_labels_unique_and_drop_cap_and_text_layer_fields(make_harness):
    from app.services.pdf_parser import reattach_drop_caps

    # Pure drop-cap reattachment case from IEEE small-caps heading ('1 INTRODUCTION' + big 'D' + 'ICHOTOMOUS').
    items = [
        {
            "lines": [("1", (48.0, 357.4, 56.0, 368.4)), ("INTRODUCTION", (65.9, 357.4, 139.8, 368.4)), ("D", (48.0, 379.3, 69.4, 406.95))],
            "text": "1 INTRODUCTION D",
            "bbox": [48.0, 357.4, 139.8, 406.95],
        },
        {
            "lines": [("ICHOTOMOUS image segmentation (DIS)", (71.1, 379.6, 300.0, 389.1)), ("seeks masks for objects", (48.0, 391.2, 280.0, 401.0))],
            "text": "ICHOTOMOUS image segmentation (DIS) seeks masks for objects",
            "bbox": [48.0, 379.6, 300.0, 401.0],
        },
    ]
    reattach_drop_caps(items)
    assert items[0]["text"] == "1 INTRODUCTION"
    assert items[1]["text"].startswith("Dichotomous image segmentation (DIS)")

    # Two pages with identical label text 'RGB' at exact same coordinates used to collide on global PK -> 409.
    doc = pymupdf.open()
    for pn in range(2):
        p = doc.new_page(width=595, height=842)
        p.insert_text((60, 60), f"Page {pn+1} study title sentence.", fontsize=12)
        p.insert_text((100, 200), "RGB", fontsize=9)
        p.insert_textbox(pymupdf.Rect(50, 250, 540, 450), "This experiment evaluates segmentation networks on benchmarks. Our method improves boundary precision consistently across datasets.", fontsize=10.5)
        if pn == 0:
            p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(50, 200, 90, 220), "uri": "https://example.com/project"})
    pdf_bytes = doc.tobytes()
    doc.close()

    with make_harness("cross-page-lbls") as h:
        c = h.client
        d = parse_and_translate_sync(h, pdf_bytes, "lbl.pdf")
        did = d["id"]
        id_sets = []
        for pn in (1, 2):
            # Warm page meta and request image repeatedly to stress sync idempotency.
            pg = c.get(f"/api/documents/{did}/pages/{pn}")
            assert pg.status_code == 200, pg.text
            j = pg.json()
            id_sets.append({fl["label_id"] for fl in j["figure_labels"]})
            for _ in range(2):
                ri = c.get(f"/api/documents/{did}/translated-pages/{pn}/image?dpi=100")
                assert ri.status_code == 200 and ri.content[:2] == b"\xff\xd8", (pn, ri.status_code, ri.text[:120])
        assert not (id_sets[0] & id_sets[1]), f"label_ids must be globally unique across pages: {id_sets}"

        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        assert len(pg1.get("text_spans") or []) > 0
        assert any(l.get("uri") == "https://example.com/project" for l in (pg1.get("links") or []))

        layout = h.app.state.layout_service
        for pn in (1, 2):
            geom = layout._raw_geometry(did, pn)
            assert len(layout._usable_units(geom)) == len(geom["units"])


def test_ocr_service_status_endpoint_and_no_auto_spawn_in_unit(make_harness):
    with make_harness("ocr-status") as h:
        st = h.client.get("/api/model/ocr/status")
        assert st.status_code == 200
        body = st.json()
        assert "installed" in body
        ocr = h.app.state.ocr_service
        resolved = ocr.resolve_files()
        if body["installed"]:
            assert resolved is not None and all(p.is_file() for p in resolved)


@pytest.mark.skipif(os.environ.get("RUN_REAL_OCR_TESTS") != "1", reason="real GLM-OCR server integration test (set RUN_REAL_OCR_TESTS=1)")
def test_real_glm_ocr_recognizes_label_and_stops_cleanly(make_harness):
    with make_harness("ocr-real") as h:
        ocr = h.app.state.ocr_service
        assert ocr.status().get("installed"), "GLM-OCR weights must already exist for gated real OCR test"
        from PIL import ImageFont

        font = ImageFont.load_default(size=42)
        img = Image.new("RGB", (700, 140), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([4, 4, 695, 135], outline=(30, 120, 60), width=3)
        draw.text((45, 42), "Knowledge Transfer", fill=(10, 10, 10), font=font)
        buf = BytesIO()
        img.save(buf, format="PNG")
        try:
            txt = h.client.portal.call(ocr.recognize_text, buf.getvalue())
            assert "Knowledge" in txt and "Transfer" in txt
        finally:
            h.client.portal.call(ocr.shutdown)
