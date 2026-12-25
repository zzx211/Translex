from __future__ import annotations

import time

from conftest import make_pdf_bytes, parse_and_translate_sync


def test_background_retranslate_returns_immediately_and_finishes_via_job(make_harness, monkeypatch):
    with make_harness("bg_retrans") as h:
        c = h.client
        data = make_pdf_bytes(
            ["Alpha models learn rich features. Beta models generalize to new domains with high accuracy."],
            title="NonBlocking Retranslate Test",
        )
        doc = parse_and_translate_sync(h, data, "bg_retrans.pdf")
        did = doc["id"]
        pg = c.get(f"/api/documents/{did}/pages/1").json()
        sid = pg["items"][0]["sentence_ids"][0]
        before = h.app.state.db.query_one("SELECT updated_at FROM sentences WHERE sentence_id=?", (sid,))["updated_at"]

        worker = h.app.state.worker
        orig_fn = worker.retranslate_sentences_now
        finished = {"done": False}

        async def slow_retranslate(doc_id, sentence_ids, force_replace_manual=False):
            import asyncio

            await asyncio.sleep(2.0)
            res = await orig_fn(doc_id, sentence_ids, force_replace_manual=force_replace_manual)
            finished["done"] = True
            return res

        monkeypatch.setattr(worker, "retranslate_sentences_now", slow_retranslate)

        t0 = time.monotonic()
        r = c.post(f"/api/sentences/{sid}/retranslate", json={"replace_manual": False, "background": True})
        dt = time.monotonic() - t0
        assert r.status_code == 200, r.text
        assert r.json().get("started") is True
        assert dt < 0.6, f"background retranslate must return immediately, took {dt:.3f}s"
        assert finished["done"] is False  # Inference still running in background

        # Duplicate submission while running is deduplicated and also returns immediately.
        r_dup = c.post(f"/api/sentences/{sid}/retranslate", json={"replace_manual": False, "background": True})
        assert r_dup.status_code == 200 and r_dup.json().get("already_running") is True

        # Background job completes on its own within a few seconds and persists machine result (updated_at changes).
        deadline = time.time() + 8.0
        while time.time() < deadline and not finished["done"]:
            time.sleep(0.1)
        assert finished["done"] is True, "background retranslation never finished"

        deadline = time.time() + 3.0
        new_ts = before
        while time.time() < deadline:
            new_ts = h.app.state.db.query_one("SELECT updated_at FROM sentences WHERE sentence_id=?", (sid,))["updated_at"]
            if new_ts != before:
                break
            time.sleep(0.1)
        assert new_ts != before


def test_page_retranslate_does_not_deadlock_when_page_already_translating(make_harness):
    with make_harness("pg_retrans_stuck") as h:
        c = h.client
        data = make_pdf_bytes(
            ["Alpha models learn rich features. Beta models generalize to new domains with high accuracy."],
            title="Page Retranslate Stuck Status Test",
        )
        doc = parse_and_translate_sync(h, data, "pg_stuck.pdf")
        did = doc["id"]
        # Simulate page stuck in 'translating' status (e.g. leftover from interrupted task).
        with h.app.state.db.connect(write=True) as conn:
            conn.execute("UPDATE pages SET status='translating' WHERE document_id=? AND page_number=1", (did,))

        t0 = time.monotonic()
        r = c.post(f"/api/documents/{did}/pages/1/retranslate", json={"include_manual": False})
        dt = time.monotonic() - t0
        assert r.status_code == 202, r.text
        assert dt < 1.0
        assert r.json().get("started") is True

        # Must reach a terminal reconciled page status (not stuck in 'translating') within 10s.
        deadline = time.time() + 10.0
        status = "translating"
        while time.time() < deadline:
            pg = h.app.state.db.query_one(
                "SELECT status FROM pages WHERE document_id=? AND page_number=1", (did,)
            )
            status = pg["status"] if pg else ""
            if status != "translating":
                break
            time.sleep(0.15)
        assert status != "translating", f"page stuck in translating: {status}"
