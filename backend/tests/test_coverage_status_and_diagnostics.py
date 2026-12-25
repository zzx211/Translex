from __future__ import annotations

from app.services.document_service import recompute_document_stats, serialize_document
from app.services.translator import _numeric_counter, BatchItem, TranslationEngine
from app.services.protection import protect_text
from app.utils import new_id, utc_now, json_dumps


def _seed_document_with_sentences(h, doc_id: str, total: int, failed: int, failed_pages_to_mark: int = 0, title: str = "覆盖率测试文献"):
    """Seed 10 pages and `total` sentences (the last `failed` ones in failed state), plus optional failed page flags."""
    now = utc_now()
    db = h.app.state.db
    page_ids = [new_id() for _ in range(10)]
    with db.connect(write=True) as conn:
        conn.execute(
            "INSERT INTO documents(id, title, original_filename, file_path, page_count, status, parse_status, "
            "total_sentences, translated_sentences, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (doc_id, title, f"{doc_id}.pdf", f"{doc_id}.pdf", 10, "failed", "ready", total, total - failed, now, now),
        )
        for i, pid in enumerate(page_ids, start=1):
            conn.execute(
                "INSERT INTO pages(page_id, document_id, page_number, status, sentence_count, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (pid, doc_id, i, "failed" if i <= failed_pages_to_mark else "completed", 0, now),
            )
        for idx in range(total):
            is_failed_idx = idx >= (total - failed)
            # Concentrate failed sentences onto the first `failed_pages_to_mark` pages so page coverage
            # and sentence coverage diverge strongly.
            pn = (((idx - (total - failed)) % max(1, failed_pages_to_mark)) + 1) if is_failed_idx else (idx % 10) + 1
            pid = page_ids[pn - 1]
            is_failed = idx >= (total - failed)
            conn.execute(
                "INSERT INTO sentences(sentence_id, document_id, page_number, end_page_number, page_id, order_index, "
                "source_text, machine_translation, final_translation, translation_status, warning, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"{doc_id}-s{idx}",
                    doc_id,
                    pn,
                    pn,
                    pid,
                    idx,
                    f"Source sentence number {idx} with content.",
                    None if is_failed else f"第 {idx} 句译文。",
                    None if is_failed else f"第 {idx} 句译文。",
                    "failed" if is_failed else "completed",
                    "遗漏或改动了数值：17。请确保这些数值原样出现在译文中且数值不变。" if is_failed else None,
                    now,
                    now,
                ),
            )
        recompute_document_stats(conn, doc_id)


def test_sentence_coverage_thresholds_not_page_coverage(make_harness):
    with make_harness("cov-thresholds") as h:
        # A) 98.0% sentence coverage (20 failed out of 1000, all on 8 pages -> page coverage only 20%):
        # Must display completed (>= 98%), NOT partial failure (sentence coverage, NOT page coverage).
        _seed_document_with_sentences(h, "doc-a98", total=1000, failed=20, failed_pages_to_mark=8, title="98%覆盖率文献")
        # B) 95% coverage -> also completed in UI, failure reasons logged in Settings -> Advanced endpoint.
        _seed_document_with_sentences(h, "doc-b95", total=1000, failed=50, failed_pages_to_mark=5, title="95%覆盖率文献")
        # C) 85% sentence coverage with all 150 failed sentences on just 1 page (page coverage 90%) -> needs_review.
        _seed_document_with_sentences(h, "doc-c85", total=1000, failed=150, failed_pages_to_mark=1, title="85%覆盖率文献")
        assert h.client.get("/api/documents/doc-c85").json()["completed_pages"] == 9  # 90% page coverage!

        list_resp = h.client.get("/api/documents?status_filter=all&limit=50").json()
        by_id = {it["id"]: it for it in list_resp["items"]}
        assert by_id["doc-a98"]["status"] == "completed"
        assert by_id["doc-a98"]["sentence_coverage"] == 98.0
        assert by_id["doc-b95"]["status"] == "completed"
        assert by_id["doc-b95"]["sentence_coverage"] == 95.0
        assert by_id["doc-c85"]["status"] == "needs_review"
        assert by_id["doc-c85"]["sentence_coverage"] == 85.0

        # Filter dropdown: needs_review contains only C; completed contains A and B, not C.
        rev_ids = {it["id"] for it in h.client.get("/api/documents?status_filter=needs_review").json()["items"]}
        comp_ids = {it["id"] for it in h.client.get("/api/documents?status_filter=completed").json()["items"]}
        assert "doc-c85" in rev_ids and "doc-a98" not in rev_ids and "doc-b95" not in rev_ids
        assert "doc-a98" in comp_ids and "doc-b95" in comp_ids and "doc-c85" not in comp_ids

        # Settings -> Advanced diagnostics endpoint exposes B's failure reasons & log fields (read-only).
        diag = h.client.get("/api/diagnostics/translation-issues")
        assert diag.status_code == 200, diag.text
        payload = diag.json()
        assert "log_lines" in payload and isinstance(payload["log_lines"], list)
        d_items = {it["id"]: it for it in payload["items"]}
        assert "doc-b95" in d_items and d_items["doc-b95"]["status"] == "completed"
        assert d_items["doc-b95"]["status_label"] == "已完成"
        assert d_items["doc-b95"]["incomplete_sentences"] == 50
        assert any("数值" in r for r in d_items["doc-b95"]["reasons"])
        assert d_items["doc-c85"]["status"] == "needs_review"
        assert d_items["doc-c85"]["status_label"] == "待确认"


def test_confirm_completion_and_retry_reset(make_harness):
    with make_harness("cov-confirm") as h:
        _seed_document_with_sentences(h, "doc-conf", total=200, failed=60, failed_pages_to_mark=3, title="待确认文献")
        r0 = h.client.get("/api/documents/doc-conf")
        assert r0.status_code == 200
        assert r0.json()["status"] == "needs_review"

        # User confirms as completed -> persists as completed and survives recompute.
        rc = h.client.post("/api/documents/doc-conf/confirm-completion", json={})
        assert rc.status_code == 200, rc.text
        assert rc.json()["status"] == "completed"
        assert rc.json()["completion_confirmed"] == 1

        db = h.app.state.db
        with db.connect(write=True) as conn:
            recompute_document_stats(conn, "doc-conf")
        assert h.client.get("/api/documents/doc-conf").json()["status"] == "completed"

        # Undo confirmation -> back to needs_review.
        ru = h.client.post("/api/documents/doc-conf/confirm-completion", json={"confirmed": False})
        assert ru.status_code == 200 and ru.json()["status"] == "needs_review"

        # Confirm again then trigger retry-failed -> confirmation reset to 0, failed sentences reset to pending, task active.
        h.client.post("/api/documents/doc-conf/confirm-completion", json={})
        rt = h.client.post("/api/documents/doc-conf/task/retry")
        assert rt.status_code == 200, rt.text
        doc_after_retry = h.client.get("/api/documents/doc-conf").json()
        assert doc_after_retry["completion_confirmed"] == 0
        assert doc_after_retry["status"] == "translating"  # queued retry task active
        with db.connect(write=False) as conn:
            pend_cnt = conn.execute(
                "SELECT COUNT(*) FROM sentences WHERE document_id=? AND translation_status='pending'", ("doc-conf",)
            ).fetchone()[0]
            confirmed_flag = conn.execute(
                "SELECT completion_confirmed FROM documents WHERE id=?", ("doc-conf",)
            ).fetchone()[0]
        assert pend_cnt == 60
        assert confirmed_flag == 0

        # Clean queued tasks so teardown is immediate with no worker work.
        with db.connect(write=True) as conn:
            conn.execute("UPDATE translation_tasks SET status='cancelled' WHERE document_id=?", ("doc-conf",))
            recompute_document_stats(conn, "doc-conf")


def test_17m_compact_suffix_equivalence_with_1700wan():
    src = (
        "We also trained it in a semi-supervised setting, using the larger high-confidence and "
        "BerkleyParser corpora from with approximately 17M sentences [37]."
    )
    cnt = _numeric_counter(src)
    assert "17000000" in cnt and "17" not in cnt, cnt

    prot = protect_text(src)
    eng = TranslationEngine(provider=None, prompt_profile="hy_mt3")
    item = BatchItem("s1", src, "paragraph")

    # Model translates 17M faithfully as '1700万' (and keeps citation token) -> must PASS validation.
    zh_wan = "我们还在半监督设置下训练了它，使用了更大规模的高置信度和 BerkleyParser 语料库，约有 1700 万个句子 __AC0__。"
    restored, err = eng._validate_item_translation(item, zh_wan, {"s1": prot})
    assert err is None, err
    assert restored and "1700 万" in restored or "1700万" in restored

    # Model keeps '17M' verbatim in Chinese -> also passes.
    zh_keep_m = "我们还在半监督设置下训练了它，使用高置信度和 BerkleyParser 语料库，约 17M 个句子 __AC0__。"
    _, err2 = eng._validate_item_translation(item, zh_keep_m, {"s1": prot})
    assert err2 is None, err2
