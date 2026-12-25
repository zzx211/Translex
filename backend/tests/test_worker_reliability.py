from __future__ import annotations

import json
import threading
import time
import types
import asyncio

import pytest

from app.services.providers import ModelError
from conftest import ScriptedProvider, make_pdf_bytes, upload_pdf, parse_and_translate_sync, extract_batch_payload


def _multi_page_pdf(pages: int = 3, marker: str = "P"):
    texts = []
    for i in range(pages):
        texts.append(
            f"{marker}{i+1} first sentence describes experiment {i+1} in detail. "
            f"{marker}{i+1} second sentence reports 12.{i}% accuracy improvement [1]. "
            f"{marker}{i+1} third sentence concludes section {i+1} convincingly."
        )
    return make_pdf_bytes(texts, title=f"Multi Page {marker}")


def _upload_and_wait_parsed(h, data, filename="multi.pdf"):
    doc = upload_pdf(h.client, data, filename)
    did = doc["id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        d = h.client.get(f"/api/documents/{did}").json()
        if d["parse_status"] == "ready":
            return d
        time.sleep(0.05)
    raise AssertionError("parse did not complete")


def test_background_auto_translate_and_sse_incremental_and_offline_reading(make_harness):
    events = []

    class RecorderProvider(ScriptedProvider):
        async def chat(self, messages, **kwargs):
            # Delay second page sentences slightly to observe incremental page-1 availability.
            payload = extract_batch_payload(messages) if kwargs.get("json_mode", True) else None
            if payload:
                if any("P2" in t["text"] for t in payload["translations"]):
                    await asyncio.sleep(0.6)
            return await super().chat(messages, **kwargs)

    provider = RecorderProvider()
    with make_harness("bg-auto", auto_start_worker=True, provider=provider) as h:
        c = h.client

        # Use TestClient HTTP SSE stream in a background thread.
        sse_lines = []
        stop_sse = threading.Event()

        def read_sse():
            with c.stream("GET", "/api/events", timeout=3.0) as resp:
                for line in resp.iter_lines():
                    if stop_sse.is_set():
                        break
                    if line.startswith("event:"):
                        sse_lines.append(line)

        t_sse = threading.Thread(target=read_sse, daemon=True)
        t_sse.start()
        time.sleep(0.2)

        doc = _upload_and_wait_parsed(h, _multi_page_pdf(3), "stream.pdf")
        did = doc["id"]
        # Page 1 should complete while page 2 is still translating/sleeping or pending.
        saw_partial = False
        deadline = time.time() + 15
        while time.time() < deadline:
            d = c.get(f"/api/documents/{did}").json()
            if d["completed_pages"] >= 1 and d["status"] == "translating":
                saw_partial = True
                # Completed page readable immediately with Chinese translations.
                p1 = c.get(f"/api/documents/{did}/pages/1").json()
                assert p1["page"]["status"] == "completed"
                assert any("中文译文" in (it["translation"] or "") for it in p1["items"])
                break
            if d["status"] == "completed":
                break
            time.sleep(0.04)
        assert saw_partial, "Did not observe page 1 completed before whole document finished"

        final = h.wait_doc_status(did, {"completed"}, timeout=20)
        assert final["completed_pages"] == 3 and final["failed_pages"] == 0

        # Pause model provider (offline) -> completed translations remain fully readable.
        provider.reachable = False
        p1_after = c.get(f"/api/documents/{did}/pages/1").json()
        assert p1_after["page"]["status"] == "completed"
        assert all(it["translation"] for it in p1_after["items"])
        assert c.get(f"/api/documents/{did}").status_code == 200

        # Upload another doc while model offline -> task pauses model_unavailable (no lost content, no fake failure).
        doc2 = upload_pdf(c, _multi_page_pdf(1, "Q"), "offline.pdf")
        did2 = doc2["id"]
        d2 = h.wait_doc_status(did2, {"paused"}, timeout=15)
        assert d2["status"] == "paused"
        t2 = h.app.state.db.query_one("SELECT pause_reason FROM translation_tasks WHERE document_id=?", (did2,))
        assert t2["pause_reason"] in ("model_unavailable", "model_offline")

        # Restore model connectivity -> auto-resume watcher resumes without user intervention.
        provider.reachable = True
        d2_done = h.wait_doc_status(did2, {"completed"}, timeout=25)
        assert d2_done["status"] == "completed"

        stop_sse.set()
        t_sse.join(timeout=3)
        joined = " ".join(sse_lines)
        assert "page.updated" in joined or "document.parsed" in joined


def test_pause_user_resume_and_restart_resume_no_completed_page_retranslated(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.config import AppConfig, AppPaths

    data_dir = tmp_path / "shared-data"
    pointer = tmp_path / "pointer.json"
    prov1 = ScriptedProvider()

    async def slow_second(entry, n):
        if any("R2" in i for i in entry["ids"]):
            # Only slow on batch containing P2/R2 tokens; default provider handles output.
            await asyncio.sleep(0.4)
        return None

    # Use simple marker in source text to gate second page.
    gate_event = threading.Event()
    # gate_event stays CLOSED (clear); page 1 has no S2_ so passes freely, page 2 blocks on gate.

    async def responder(entry, n):
        # Check original protected source in messages for marker page tag S2_.
        content = entry["messages"][-1]["content"]
        if "S2_" in content:
            await asyncio.to_thread(gate_event.wait, 5.0)
        return None

    prov1.responder = responder

    pages = [
        "S1_ alpha result improves accuracy by 10%. S1_ second sentence explains method details clearly.",
        "S2_ beta result improves accuracy by 20%. S2_ second sentence extends evaluation across datasets.",
        "S3_ gamma result improves accuracy by 30%. S3_ second sentence summarizes future directions well.",
    ]
    pdf_bytes = make_pdf_bytes(pages, title="Resume Paper")

    with make_harness("restart-1", auto_start_worker=True, provider=prov1, tmp_dir=None) if False else _harness_at(tmp_path / "a", data_dir, pointer, prov1, True) as h1:
        doc = _upload_and_wait_parsed(h1, pdf_bytes, "resume.pdf")
        did = doc["id"]
        c1 = h1.client
        # Wait until page 1 completed and page 2 in-flight blocked on gate.
        deadline = time.time() + 10
        while time.time() < deadline:
            d = c1.get(f"/api/documents/{did}").json()
            s2_translating = h1.app.state.db.query_one(
                "SELECT COUNT(*) AS c FROM sentences WHERE document_id=? AND page_number=2 AND translation_status='translating'", (did,)
            )["c"]
            if d["completed_pages"] == 1 and s2_translating > 0:
                break
            time.sleep(0.05)
        else:
            raise AssertionError("Expected page 1 completed and page 2 in-flight before simulated crash")

        p1_before = c1.get(f"/api/documents/{did}/pages/1").json()
        p1_machine = {it["sentence_ids"][0]: it["machine_translation"] for it in p1_before["items"]}
        calls_before_restart = len(prov1.calls)
        # Snapshot provider calls count per page 1 sentences BEFORE restart.
        p1_sids = set(p1_machine.keys())
        prov1.calls.clear()

        # Simulate crash: exit TestClient abruptly (lifespan stop cancels tasks; stop() requeues running tasks).
    # App 1 closed. Now start App 2 on SAME SQLite data directory with a fresh provider (process restart simulation).
    prov2 = ScriptedProvider()
    prov2.calls.clear()
    with _harness_at(tmp_path / "b", data_dir, pointer, prov2, True) as h2:
        c2 = h2.client
        d_final = None
        deadline = time.time() + 15
        while time.time() < deadline:
            d = c2.get(f"/api/documents/{did}").json()
            if d["status"] == "completed":
                d_final = d
                break
            time.sleep(0.1)
        assert d_final is not None, f"Did not resume after restart: {c2.get(f'/api/documents/{did}').json()}"

        # Page 1 sentences never re-requested to model after restart.
        requested_after = set()
        for call in prov2.calls:
            requested_after.update(call.get("ids") or [])
        assert not (p1_sids & requested_after), "Completed page 1 sentences were retranslated!"

        # Page 1 content unchanged after restart.
        p1_after = c2.get(f"/api/documents/{did}/pages/1").json()
        for it in p1_after["items"]:
            if it["sentence_ids"][0] in p1_machine:
                assert it["machine_translation"] == p1_machine[it["sentence_ids"][0]]


from contextlib import contextmanager


@contextmanager
def _harness_at(subdir, data_dir, pointer, provider, auto_worker):
    from app.main import create_app
    from app.config import AppConfig, AppPaths
    from fastapi.testclient import TestClient

    subdir.mkdir(parents=True, exist_ok=True)
    cfg = AppConfig(
        paths=AppPaths(data_dir).ensure(),
        locked_by_env=True,
        pointer_file=pointer,
        auto_start_worker=auto_worker,
        warmup_model=False,
    )
    app = create_app(cfg)
    app.state.model_manager.provider_override = provider
    with TestClient(app) as client:
        class H:
            pass

        h = H()
        h.app = app
        h.client = client
        yield h


def test_manual_edit_during_inflight_model_request_never_overwritten(make_harness):
    gate = threading.Event()
    gate.clear()
    entered_model = threading.Event()

    async def responder(entry, n):
        content = entry["messages"][-1]["content"]
        if "CrucialRaceToken" in content:
            entered_model.set()
            await asyncio.to_thread(gate.wait, 8.0)
        return None

    provider = ScriptedProvider(responder=responder)
    with make_harness("race-edit", auto_start_worker=True, provider=provider) as h:
        c = h.client
        pdf = make_pdf_bytes(["CrucialRaceToken finding shows 33.3% improvement in benchmark tasks."], title="Race Paper")
        doc = upload_pdf(c, pdf, "race.pdf")
        did = doc["id"]
        assert entered_model.wait(timeout=10), "Model call never started"

        # Find sentence id while model call blocked.
        row = h.app.state.db.query_one("SELECT sentence_id, revision FROM sentences WHERE document_id=? AND source_text LIKE 'CrucialRaceToken%'", (did,))
        sid = row["sentence_id"]

        # User edits sentence concurrently via API while model is mid-generation.
        r = c.patch(f"/api/sentences/{sid}", json={"text": "用户在推理过程中修改的译文", "base_revision": row["revision"]})
        assert r.status_code == 200
        assert r.json()["is_manually_edited"] == 1

        # Let model respond now.
        gate.set()
        d = h.wait_doc_status(did, {"completed"}, timeout=15)
        srow = h.app.state.db.query_one("SELECT * FROM sentences WHERE sentence_id=?", (sid,))
        assert srow["final_translation"] == "用户在推理过程中修改的译文"
        assert srow["edited_translation"] == "用户在推理过程中修改的译文"
        assert srow["is_manually_edited"] == 1
        # Machine translation also recorded for future reference without clobbering human.
        assert srow["machine_translation"] and srow["machine_translation"] != "用户在推理过程中修改的译文"
        hist_sources = [hst["source"] for hst in h.app.state.db.query_all("SELECT source FROM edit_history WHERE sentence_id=?", (sid,))]
        assert "machine_background" in hist_sources


def test_trash_during_inflight_request_discards_result_and_cancels_task(make_harness):
    gate = threading.Event()
    entered = threading.Event()

    async def responder(entry, n):
        if "TrashRaceToken" in entry["messages"][-1]["content"]:
            entered.set()
            await asyncio.to_thread(gate.wait, 8.0)
        return None

    provider = ScriptedProvider(responder=responder)
    with make_harness("race-trash", auto_start_worker=True, provider=provider) as h:
        c = h.client
        doc = upload_pdf(c, make_pdf_bytes(["TrashRaceToken unique sentence content for deletion race."]), "trashrace.pdf")
        did = doc["id"]
        assert entered.wait(timeout=10)
        # Soft delete while model in flight.
        assert c.delete(f"/api/documents/{did}").status_code == 200
        gate.set()
        time.sleep(0.6)
        t = h.app.state.db.query_one("SELECT status FROM translation_tasks WHERE document_id=? ORDER BY created_at DESC LIMIT 1", (did,))
        assert t["status"] == "cancelled"
        srow = h.app.state.db.query_one("SELECT machine_translation FROM sentences WHERE document_id=?", (did,))
        # Result produced after trash was NOT written to trashed document.
        assert srow["machine_translation"] is None


def test_move_folder_during_translation_keeps_same_task_and_finishes(make_harness):
    gate = threading.Event()
    entered = threading.Event()

    async def responder(entry, n):
        if "MoveRaceToken" in entry["messages"][-1]["content"]:
            entered.set()
            await asyncio.to_thread(gate.wait, 8.0)
        return None

    provider = ScriptedProvider(responder=responder)
    with make_harness("race-move", auto_start_worker=True, provider=provider) as h:
        c = h.client
        fid = c.post("/api/folders", json={"name": "新文件夹"}).json()["id"]
        doc = upload_pdf(c, make_pdf_bytes(["MoveRaceToken sentence continues translating while moved."]), "move.pdf")
        did = doc["id"]
        assert entered.wait(timeout=10)
        task_before = h.app.state.db.query_one("SELECT id FROM translation_tasks WHERE document_id=?", (did,))["id"]
        assert c.patch(f"/api/documents/{did}", json={"folder_id": fid}).status_code == 200
        gate.set()
        d = h.wait_doc_status(did, {"completed"}, timeout=10)
        assert d["folder_id"] == fid
        tasks_after = h.app.state.db.query_all("SELECT id FROM translation_tasks WHERE document_id=?", (did,))
        assert len(tasks_after) == 1 and tasks_after[0]["id"] == task_before


def test_user_pause_not_auto_resumed_by_model_watcher_and_resume_works(make_harness):
    gate = threading.Event()
    gate.set()

    async def responder(entry, n):
        await asyncio.sleep(0.25)
        return None

    provider = ScriptedProvider(responder=responder)
    with make_harness("user-pause", auto_start_worker=True, provider=provider) as h:
        c = h.client
        doc = upload_pdf(c, _multi_page_pdf(3, "U"), "pause.pdf")
        did = doc["id"]
        # Pause right after parse produces an active task (model batch sleeps 0.25s so guaranteed in-flight).
        deadline = time.time() + 10
        while time.time() < deadline:
            if h.app.state.db.query_one("SELECT 1 AS x FROM translation_tasks WHERE document_id=? AND status='running'", (did,)):
                break
            time.sleep(0.02)
        p = c.post(f"/api/documents/{did}/task/pause")
        assert p.status_code == 200
        # Ensure worker loop observes pause (releases page states, exits task loop).
        deadline = time.time() + 5
        while time.time() < deadline:
            with h.app.state.db.connect(write=True) as conn:
                pass
            t = h.app.state.db.query_one("SELECT status, pause_reason FROM translation_tasks WHERE document_id=?", (did,))
            busy = h.app.state.worker._active_ops
            if t and t["status"] == "paused" and busy == 0:
                break
            time.sleep(0.05)
        time.sleep(0.8)
        t = h.app.state.db.query_one("SELECT status, pause_reason FROM translation_tasks WHERE document_id=?", (did,))
        assert t["status"] == "paused" and t["pause_reason"] == "user"
        assert c.get(f"/api/documents/{did}").json()["status"] == "paused"

        # Resume completes remaining pages (provider responder gate set -> instant).
        gate.set()
        r = c.post(f"/api/documents/{did}/task/resume")
        assert r.status_code == 200
        final = h.wait_doc_status(did, {"completed"}, timeout=15)
        assert final["status"] == "completed"


def test_model_crash_auto_restart_recovers_mid_batch(make_harness):
    state = {"crashed": False, "restart_calls": 0}

    async def responder(entry, n):
        if entry["json_mode"] and any("CrashMeToken" in t.get("text", "") for t in extract_batch_payload(entry["messages"])["translations"]) and not state["crashed"]:
            state["crashed"] = True
            raise ModelError("crash", "模型进程异常退出")
        return None

    provider = ScriptedProvider(responder=responder)

    with make_harness("crash-recover", auto_start_worker=True, provider=provider) as h:
        mm = h.app.state.model_manager

        async def fake_restart():
            state["restart_calls"] += 1
            # Simulate restart bringing model back healthy (responder no longer raises once crashed flag set).
            return True, ""

        mm.restart_after_crash = fake_restart

        doc = upload_pdf(h.client, make_pdf_bytes(["CrashMeToken sentence triggers model crash recovery test. Another good sentence here."]), "crash.pdf")
        did = doc["id"]
        final = h.wait_doc_status(did, {"completed"}, timeout=15)
        assert final["status"] == "completed"
        assert state["restart_calls"] >= 1


def test_persistent_model_offline_pauses_and_auto_resumes_on_recovery(make_harness):
    provider = ScriptedProvider()
    with make_harness("offline-pause", auto_start_worker=True, provider=provider) as h:
        c = h.client
        # Document 1 completes while online.
        doc1 = parse_and_translate_sync(h, _multi_page_pdf(1, "OK"), "ok.pdf")
        assert doc1["status"] == "completed"

        # Now model goes offline; upload doc 2 -> task pauses with model_unavailable.
        provider.reachable = False
        doc2 = upload_pdf(c, make_pdf_bytes(["Offline waiting sentence number one. Another waits too."]), "wait.pdf")
        d2 = h.wait_doc_status(doc2["id"], {"paused"}, timeout=15)
        assert d2["status"] == "paused"

        # Model comes back -> trigger on_ready callback exactly as model install/start does.
        provider.reachable = True
        h.client.portal.call(h.app.state.worker.notify_model_ready)
        final = h.wait_doc_status(doc2["id"], {"completed"}, timeout=15)
        assert final["status"] == "completed"


def test_low_memory_guard_pauses_and_resumes_when_memory_recovers(make_harness, monkeypatch):
    provider = ScriptedProvider()
    with make_harness("lowmem", auto_start_worker=True, provider=provider) as h:
        real_vm = __import__("psutil").virtual_memory

        def fake_vm_low():
            r = real_vm()
            return types.SimpleNamespace(
                total=r.total, available=200 * 1024 * 1024, percent=r.percent, used=r.used, free=r.free
            )

        monkeypatch.setattr("app.services.worker.psutil.virtual_memory", fake_vm_low)
        doc = upload_pdf(h.client, _multi_page_pdf(1, "LM"), "lm.pdf")
        d = h.wait_doc_status(doc["id"], {"paused"}, timeout=15)
        assert d["status"] == "paused"
        t = h.app.state.db.query_one("SELECT pause_reason, last_error FROM translation_tasks WHERE document_id=?", (doc["id"],))
        assert t["pause_reason"] == "low_memory"
        assert "内存" in t["last_error"]

        monkeypatch.setattr("app.services.worker.psutil.virtual_memory", real_vm)
        h.client.portal.call(h.app.state.worker.notify_model_ready)
        final = h.wait_doc_status(doc["id"], {"completed"}, timeout=15)
        assert final["status"] == "completed"


def test_single_sentence_persistent_failure_isolated_and_retry_completes_doc(make_harness):
    state = {"poison": True}

    async def responder(entry, n):
        payload = extract_batch_payload(entry["messages"]) if entry["json_mode"] else None
        out = []
        if not entry["json_mode"]:
            if state["poison"] and "BrokenPoisonToken" in entry["messages"][-1]["content"]:
                return "坏译文没有数字也没有占位符 __AC99__"  # invalid leftover token
            return "单句兜底正常译文。"
        for t in payload["translations"]:
            if state["poison"] and "BrokenPoisonToken" in t["text"]:
                # Drop numeric 77.7 intentionally -> fails numeric check all retries.
                out.append({"id": t["id"], "text": "这句故意漏掉关键数值。"})
            else:
                out.append({"id": t["id"], "text": f"正常译文包含数值：{t['text']} 的中文。"})
        return json.dumps({"translations": out}, ensure_ascii=False)

    provider = ScriptedProvider(responder=responder)
    with make_harness("partial-fail", auto_start_worker=True, provider=provider) as h:
        c = h.client
        pdf = make_pdf_bytes(
            [
                "Normal opening sentence introduces context clearly.",
                "BrokenPoisonToken raises 77.7% metric in experiments.",
            ],
            title="Partial Failure Paper",
        )
        doc = upload_pdf(c, pdf, "partial.pdf")
        did = doc["id"]
        final = h.wait_doc_status(did, {"needs_review"}, timeout=25)
        assert final["status"] == "needs_review"
        assert final["failed_pages"] >= 1

        pg = c.get(f"/api/documents/{did}/pages/1").json()
        good_items = [it for it in pg["items"] if "BrokenPoisonToken" not in it["source_text"]]
        assert good_items and all(it["translation"] for it in good_items)  # Completed sentences on failed page saved!

        # Retry failed pages after model fixed -> document completes.
        state["poison"] = False
        rr = c.post(f"/api/documents/{did}/task/retry")
        assert rr.status_code == 200
        done = h.wait_doc_status(did, {"completed"}, timeout=20)
        assert done["status"] == "completed" and done["failed_pages"] == 0


def test_priority_page_jumps_queue(make_harness):
    provider = ScriptedProvider()
    provider.reachable = False
    pages = [
        "PageTagOne_ opening sentence for page one has clear meaning.",
        "PageTagTwo_ opening sentence for page two has clear meaning.",
        "PageTagThree_ opening sentence for page three has clear meaning.",
    ]
    with make_harness("priority", auto_start_worker=True, provider=provider) as h:
        c = h.client
        doc = upload_pdf(c, make_pdf_bytes(pages, title="Prio Markers"), "prio.pdf")
        did = doc["id"]
        h.wait_doc_status(did, {"paused"}, timeout=10)
        rp = c.post(f"/api/documents/{did}/pages/3/prioritize")
        assert rp.status_code == 200

        order_seen = []

        async def spy(entry, n):
            if entry["json_mode"]:
                payload = extract_batch_payload(entry["messages"])
                for t in payload["translations"]:
                    txt = t["text"]
                    if "PageTagThree_" in txt and "P3" not in order_seen:
                        order_seen.append("P3")
                    if "PageTagOne_" in txt and "P1" not in order_seen:
                        order_seen.append("P1")
            return None

        provider.responder = spy
        provider.reachable = True
        final = h.wait_doc_status(did, {"completed"}, timeout=20)
        assert final["status"] == "completed"
        assert order_seen and order_seen[0] == "P3", order_seen


def test_per_batch_progress_counters_update_while_page_still_translating(make_harness):
    observed: list[dict] = []

    class BatchProbeProvider(ScriptedProvider):
        def __init__(self):
            super().__init__()
            self.batch_calls = 0
            self.db_ref = None

        async def chat(self, messages, json_mode=True, **kwargs):
            if json_mode and self.db_ref is not None:
                self.batch_calls += 1
                if self.batch_calls == 2:
                    # Second batch request: first batch must already be committed AND counted in summary columns.
                    pg = self.db_ref.query_one("SELECT status, completed_sentences, sentence_count FROM pages WHERE page_number=1")
                    doc = self.db_ref.query_one("SELECT status AS dstatus, translated_sentences FROM documents")
                    observed.append({**dict(pg), "doc_done": int(doc["translated_sentences"] or 0), "doc_status": doc["dstatus"]})
            return await super().chat(messages, json_mode=json_mode, **kwargs)

    sentences_text = " ".join(f"Batch probe sentence number {i+1} reports {i+10}% accuracy gain [1]." for i in range(14))
    provider = BatchProbeProvider()

    with make_harness("batch-progress", auto_start_worker=True, provider=provider) as h:
        provider.db_ref = h.app.state.db
        doc = upload_pdf(h.client, make_pdf_bytes([sentences_text], title="Batch Progress Probe"), "bp.pdf")
        did = doc["id"]
        deadline = time.time() + 30
        final = None
        while time.time() < deadline:
            final = h.client.get(f"/api/documents/{did}").json()
            if final["status"] == "completed":
                break
            time.sleep(0.2)
        assert final and final["status"] == "completed", final
        assert observed, "provider never reached batch 2 request"
        first_obs = observed[0]
        assert first_obs["status"] == "translating", first_obs
        assert 0 < first_obs["completed_sentences"] < first_obs["sentence_count"], first_obs
        assert first_obs["doc_done"] == first_obs["completed_sentences"], first_obs
        # Final persisted counters match reality exactly.
        assert final["translated_sentences"] == final["total_sentences"]
