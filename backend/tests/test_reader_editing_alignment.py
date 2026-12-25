from __future__ import annotations

import pytest

from conftest import make_pdf_bytes, parse_and_translate_sync


def _setup_translated_doc(h):
    data = make_pdf_bytes(
        [
            "Alpha models learn rich features. Beta models generalize to new domains with high accuracy. Gamma models reduce training cost significantly."
        ],
        title="Editing Test Paper",
    )
    return parse_and_translate_sync(h, data, "edit.pdf")


def test_sentence_required_fields_and_edit_history_undo_restore_machine(make_harness):
    with make_harness("edit1") as h:
        c = h.client
        doc = _setup_translated_doc(h)
        assert doc["status"] == "completed"
        pg = c.get(f"/api/documents/{doc['id']}/pages/1").json()
        item = pg["items"][0]
        sid = item["sentence_ids"][0]

        row = h.app.state.db.query_one("SELECT * FROM sentences WHERE sentence_id=?", (sid,))
        for field in (
            "sentence_id", "document_id", "page_number", "source_text", "machine_translation",
            "edited_translation", "final_translation", "is_manually_edited", "updated_at",
        ):
            assert field in row

        machine_before = row["machine_translation"]
        # Edit 1
        r1 = c.patch(f"/api/sentences/{sid}", json={"text": "第一次人工译文。", "base_revision": row["revision"]})
        assert r1.status_code == 200
        s1 = r1.json()
        assert s1["edited_translation"] == "第一次人工译文。"
        assert s1["final_translation"] == "第一次人工译文。"
        assert s1["machine_translation"] == machine_before
        assert s1["is_manually_edited"] == 1

        # Edit 2
        r2 = c.patch(f"/api/sentences/{sid}", json={"text": "第二次人工译文。", "base_revision": s1["revision"]})
        s2 = r2.json()
        assert s2["revision"] > s1["revision"]

        # Stale revision conflict returns current row without overwriting.
        stale = c.patch(f"/api/sentences/{sid}", json={"text": "过期窗口覆盖", "base_revision": s1["revision"]})
        assert stale.status_code == 409
        assert stale.json()["code"] == "REVISION_CONFLICT"
        assert stale.json()["details"]["current"]["final_translation"] == "第二次人工译文。"

        # Empty text rejected with suggestion to restore machine.
        assert c.patch(f"/api/sentences/{sid}", json={"text": "  "}).status_code == 400

        # Undo twice walks back to original machine translation.
        u1 = c.post(f"/api/sentences/{sid}/undo")
        assert u1.status_code == 200 and u1.json()["final_translation"] == "第一次人工译文。"
        u2 = c.post(f"/api/sentences/{sid}/undo")
        assert u2.status_code == 200 and u2.json()["final_translation"] == machine_before
        assert u2.json()["is_manually_edited"] == 0
        u3 = c.post(f"/api/sentences/{sid}/undo")
        assert u3.status_code == 400  # Nothing left to undo

        # Edit again then restore machine.
        c.patch(f"/api/sentences/{sid}", json={"text": "再改一次。"})
        rm = c.post(f"/api/sentences/{sid}/restore-machine")
        assert rm.status_code == 200
        assert rm.json()["final_translation"] == machine_before
        assert rm.json()["edited_translation"] is None
        assert rm.json()["is_manually_edited"] == 0

        # Restore specific history version.
        hist = c.get(f"/api/sentences/{sid}/history").json()["items"]
        assert len(hist) >= 4
        target = next(hst for hst in hist if hst["new_final_translation"] == "第二次人工译文。")
        rv = c.post(f"/api/sentences/{sid}/history/restore", json={"history_id": target["id"]})
        assert rv.status_code == 200 and rv.json()["final_translation"] == "第二次人工译文。"

        # Background machine result after manual edit never overwrites it.
        reader = h.app.state.reader_service
        h.client.portal.call(_save_bg, reader, sid, "后台机器新译文")
        cur = c.get(f"/api/documents/{doc['id']}/pages/1").json()
        target_item = [it for it in cur["items"] if sid in it["sentence_ids"]][0]
        assert target_item["translation"] == "第二次人工译文。"


async def _save_bg(reader, sid, text):
    return reader.save_machine_result(sid, text)


def test_retranslate_lock_semantics_with_model(make_harness):
    with make_harness("retrans") as h:
        c = h.client
        doc = _setup_translated_doc(h)
        pg = c.get(f"/api/documents/{doc['id']}/pages/1").json()
        item = pg["items"][0]
        sid = item["sentence_ids"][0]
        c.patch(f"/api/sentences/{sid}", json={"text": "我锁定的珍贵译文"})

        # Default retranslate updates machine only, keeps manual final.
        r = c.post(f"/api/sentences/{sid}/retranslate", json={"replace_manual": False})
        assert r.status_code == 200, r.text
        s = r.json()["sentence"]
        assert s["final_translation"] == "我锁定的珍贵译文"
        assert s["is_manually_edited"] == 1
        assert s["machine_translation"] and "我锁定的珍贵译文" not in s["machine_translation"]

        # Explicit overwrite requires flag, then undo recovers manual text.
        r2 = c.post(f"/api/sentences/{sid}/retranslate", json={"replace_manual": True})
        assert r2.status_code == 200
        s2 = r2.json()["sentence"]
        assert s2["final_translation"] != "我锁定的珍贵译文" and s2["is_manually_edited"] == 0
        undo = c.post(f"/api/sentences/{sid}/undo").json()
        assert undo["final_translation"] == "我锁定的珍贵译文"


def test_alignment_split_merge_edit_undo_reset_and_export(make_harness):
    with make_harness("align") as h:
        c = h.client
        doc = _setup_translated_doc(h)
        did = doc["id"]
        pg0 = c.get(f"/api/documents/{did}/pages/1").json()
        # Pick two consecutive single-sentence groups in same paragraph.
        s1 = pg0["items"][1]["sentence_ids"][0]
        s2 = pg0["items"][2]["sentence_ids"][0]
        orig_t1 = pg0["items"][1]["translation"]
        orig_t2 = pg0["items"][2]["translation"]

        # 1:N split on first sentence group: find its group id
        g1 = pg0["items"][1]
        sp = c.post(f"/api/documents/{did}/alignments/{g1['id']}/split", json={"parts": ["第一部分含义。", "第二部分补充。"]})
        assert sp.status_code == 200, sp.text

        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        linked = [it for it in pg1["items"] if s1 in it["sentence_ids"]]
        assert len(linked) == 2  # Both target segments map to the SAME source sentence ID.
        assert all(it["is_split"] for it in linked)
        assert linked[0]["translation"] == "第一部分含义。"
        assert linked[1]["translation"] == "第二部分补充。"

        # Edit one split part via group endpoint.
        eg = c.patch(f"/api/documents/{did}/alignments/{linked[0]['id']}", json={"text": "第一部分精修。"})
        assert eg.status_code == 200
        pg1b = c.get(f"/api/documents/{did}/pages/1").json()
        linked_b = [it for it in pg1b["items"] if s1 in it["sentence_ids"]]
        assert linked_b[0]["translation"] == "第一部分精修。"
        # Per-sentence field reflects combined parts too.
        srow = h.app.state.db.query_one("SELECT edited_translation FROM sentences WHERE sentence_id=?", (s1,))
        assert "第一部分精修。" in srow["edited_translation"]

        # Undo group edit restores previous part text.
        ug = c.post(f"/api/documents/{did}/alignments/{linked[0]['id']}/undo")
        assert ug.status_code == 200
        pg1c = c.get(f"/api/documents/{did}/pages/1").json()
        assert [it for it in pg1c["items"] if s1 in it["sentence_ids"]][0]["translation"] == "第一部分含义。"

        # Reset alignment back to 1:1.
        rs = c.post(f"/api/documents/{did}/alignments/reset", json={"group_id": linked[0]["id"]})
        assert rs.status_code == 200
        pg_reset = c.get(f"/api/documents/{did}/pages/1").json()
        assert sum(1 for it in pg_reset["items"] if s1 in it["sentence_ids"]) == 1

        # N:1 merge two adjacent sentences.
        # Find group containing s1 and the group containing s2 after reset.
        it_s1 = next(it for it in pg_reset["items"] if s1 in it["sentence_ids"])
        # Use consecutive items indexes dynamically.
        idx = [i for i, it in enumerate(pg_reset["items"]) if it["id"] == it_s1["id"]][0]
        pair = [pg_reset["items"][idx]["sentence_ids"][0], pg_reset["items"][idx + 1]["sentence_ids"][0]]
        m = c.post(f"/api/documents/{did}/alignments/merge", json={"sentence_ids": pair})
        assert m.status_code == 200, m.text
        merged_id = m.json()["merged_group_id"]

        pg_m = c.get(f"/api/documents/{did}/pages/1").json()
        merged_item = next(it for it in pg_m["items"] if it["id"] == merged_id)
        assert merged_item["is_group"] and len(merged_item["sentence_ids"]) == 2
        assert merged_item["source_text"].count(" ") >= 1

        # Export reflects merged custom translation (N:1 mapping).
        e = c.patch(f"/api/documents/{did}/alignments/{merged_id}", json={"text": "合并后的完整中文意思。"})
        assert e.status_code == 200
        md = c.get(f"/api/documents/{did}/export", params={"format": "markdown", "mode": "zh"})
        assert md.status_code == 200
        assert "合并后的完整中文意思。" in md.text

        # Reset merged group restores separate 1:1 groups.
        c.post(f"/api/documents/{did}/alignments/reset", json={"group_id": merged_id})
        pg_after = c.get(f"/api/documents/{did}/pages/1").json()
        for sid in pair:
            assert sum(1 for it in pg_after["items"] if sid in it["sentence_ids"]) == 1


def test_search_both_languages_and_reading_position_records(make_harness):
    with make_harness("search-pos") as h:
        c = h.client
        doc = _setup_translated_doc(h)
        did = doc["id"]

        # Search English
        s_en = c.get(f"/api/documents/{did}/search", params={"q": "Beta"}).json()
        assert len(s_en["items"]) >= 1 and s_en["items"][0]["matched_in"] in ("source", "both")
        # Search Chinese
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        edit = c.patch(f"/api/sentences/{pg['items'][0]['sentence_ids'][0]}", json={"text": "独特中文关键词斑马纹。"}).json()
        s_zh = c.get(f"/api/documents/{did}/search", params={"q": "斑马纹"}).json()
        assert len(s_zh["items"]) == 1 and "斑马纹" in s_zh["items"][0]["snippet"]

        # Reading position & session history
        rp = c.patch(
            f"/api/documents/{did}/reading-position",
            json={"page_number": 1, "scroll_ratio": 0.42, "client_session_id": "browser-tab-1", "duration_delta": 35},
        )
        assert rp.status_code == 200
        d = c.get(f"/api/documents/{did}").json()
        assert d["last_page"] == 1 and abs(d["scroll_ratio"] - 0.42) < 1e-6
        assert d["last_read_at"] is not None
        assert len(d["reading_sessions"]) == 1 and d["reading_sessions"][0]["duration_seconds"] >= 35

        # Recent view shows read document.
        recent = c.get("/api/documents", params={"view": "recent"}).json()
        assert any(x["id"] == did for x in recent["items"])


def test_split_merge_reset_preserve_exact_original_page_order(make_harness):
    with make_harness("align-order") as h:
        c = h.client
        doc = parse_and_translate_sync(
            h,
            make_pdf_bytes(
                [
                    "First sentence opens the section. Second sentence gives evidence. "
                    "Third sentence compares baselines. Fourth sentence explains mechanism. Fifth sentence closes findings."
                ],
                title="Order Preservation",
            ),
            "order.pdf",
        )
        did = doc["id"]
        pg0 = c.get(f"/api/documents/{did}/pages/1").json()
        para_items = [it for it in pg0["items"] if it["kind"] == "paragraph"]
        assert len(para_items) >= 5, [it["source_text"] for it in pg0["items"]]
        orig_src_seq = [it["source_text"] for it in pg0["items"]]
        orig_sids = [s for it in pg0["items"] for s in it["sentence_ids"]]

        # 1) Split a LATER paragraph sentence (not first item on page!) -> parts sit in its original position.
        target = para_items[3]  # 4th sentence of paragraph, well after title/heading
        t_idx = [i for i, it in enumerate(pg0["items"]) if it["id"] == target["id"]][0]
        sp = c.post(f"/api/documents/{did}/alignments/{target['id']}/split", json={"parts": ["第四句前半译法。", "第四句后半补充。"]})
        assert sp.status_code == 200, sp.text
        pg1 = c.get(f"/api/documents/{did}/pages/1").json()
        expected_split_src = orig_src_seq[:t_idx] + [target["source_text"], target["source_text"]] + orig_src_seq[t_idx + 1:]
        assert [it["source_text"] for it in pg1["items"]] == expected_split_src

        # 2) Reset ONLY that split group -> full page returns to exact original order, no jump to top!
        first_split_gid = next(it["id"] for it in pg1["items"] if it["id"] in sp.json()["group_ids"])
        rs = c.post(f"/api/documents/{did}/alignments/reset", json={"group_id": first_split_gid})
        assert rs.status_code == 200
        pg2 = c.get(f"/api/documents/{did}/pages/1").json()
        assert [it["source_text"] for it in pg2["items"]] == orig_src_seq
        assert [s for it in pg2["items"] for s in it["sentence_ids"]] == orig_sids

        # 3) Merge two middle adjacent sentences -> merged group stays at first sentence's position.
        pg2_items = [it for it in pg2["items"] if it["id"] in {x["id"] for x in para_items}]
        # Refresh from fresh page items list to get unsplit group IDs.
        cur_items = c.get(f"/api/documents/{did}/pages/1").json()["items"]
        p_items = [it for it in cur_items if it["kind"] == "paragraph" and not it["is_group"]]
        m1, m2 = p_items[1], p_items[2]
        mg = c.post(f"/api/documents/{did}/alignments/merge", json={"sentence_ids": [m1["sentence_ids"][0], m2["sentence_ids"][0]]})
        assert mg.status_code == 200, mg.text
        pg3 = c.get(f"/api/documents/{did}/pages/1").json()
        expected_merged_sids = []
        skip_next = False
        for i, it in enumerate(cur_items):
            if skip_next:
                skip_next = False
                continue
            if it["id"] == m1["id"]:
                expected_merged_sids.append([m1["sentence_ids"][0], m2["sentence_ids"][0]])
                skip_next = True
            else:
                expected_merged_sids.append(it["sentence_ids"])
        assert [it["sentence_ids"] for it in pg3["items"]] == expected_merged_sids

        # 4) Reset merged group -> exact original order restored again.
        rs2 = c.post(f"/api/documents/{did}/alignments/reset", json={"group_id": mg.json()["merged_group_id"]})
        assert rs2.status_code == 200
        pg4 = c.get(f"/api/documents/{did}/pages/1").json()
        assert [it["source_text"] for it in pg4["items"]] == orig_src_seq
        assert [s for it in pg4["items"] for s in it["sentence_ids"]] == orig_sids
