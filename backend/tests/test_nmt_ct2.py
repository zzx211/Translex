from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services.nmt_service import (
    CTranslate2NMTProvider,
    NMT_FILES,
    NMT_MARKER_NAME,
    NMT_REVISION,
    NMT_SUBDIR,
    NMT_PROVIDER,
    join_nmt_pieces,
    nmt_model_installed,
    segment_text_for_nmt,
)
from app.services.translator import BatchItem, TranslationEngine

# Local pre-seeded weights for fast offline real-model tests (never inside repo).
_SEED_MODEL_DIR = Path(os.environ.get("TRANSLEX_TEST_NMT_WEIGHTS_DIR", "/tmp/ct2-bench-venv/model"))


def _seed_weights_into(models_dir: Path) -> Path:
    target = models_dir / NMT_SUBDIR
    target.mkdir(parents=True, exist_ok=True)
    if _SEED_MODEL_DIR.is_dir() and (_SEED_MODEL_DIR / "model.bin").is_file():
        for f in NMT_FILES:
            src = _SEED_MODEL_DIR / f["name"]
            dst = target / f["name"]
            if src.is_file() and not dst.exists():
                shutil.copy2(src, dst)
        (target / NMT_MARKER_NAME).write_text(json.dumps({"revision": NMT_REVISION}), encoding="utf-8")
    return target


# ---------- Fast offline unit tests (no weights required) ----------


def test_segment_and_splice_preserves_urls_dois_latex_and_citations():
    src = (
        "Our method improves accuracy by 12.5% [1, 2], see https://github.com/example/repo "
        "and https://doi.org/10.1000/xyz123 or $\\alpha = \\sum_i x_i^2$."
    )
    pieces = segment_text_for_nmt(src)
    # Simulate identity NMT on prose pieces only; verify round-trip losslessness and that literals never go to NMT.
    sent_to_nmt = []
    out_pieces = []
    for is_lit, content in pieces:
        if is_lit or not any(ch.isalpha() and ch.isascii() for ch in content):
            out_pieces.append((True, content))
        else:
            sent_to_nmt.append(content)
            out_pieces.append((False, content))

    joined_all_nmt = " ".join(sent_to_nmt)
    for forbidden in ("https://", "10.1000", "$\\alpha", "[1, 2]"):
        assert forbidden not in joined_all_nmt, f"{forbidden} must never be sent to OPUS-MT: {sent_to_nmt}"

    joined = join_nmt_pieces(out_pieces)
    for lit in ("https://github.com/example/repo", "https://doi.org/10.1000/xyz123", "$\\alpha = \\sum_i x_i^2$", "[1, 2]"):
        assert joined.count(lit) == 1, f"literal {lit} must appear exactly once: {joined}"
    assert "Our method improves accuracy by 12.5%" in joined


def test_nmt_chinese_punctuation_polish_never_touches_literals():
    pieces = [
        (False, "我们的方法实现了 95.4% 的精确度"),
        (True, "[1]"),
        (False, ", 这比先前的方法提高了 3.2%."),
        (True, "https://example.com/a,b"),
        (False, "."),
    ]
    out = join_nmt_pieces(pieces)
    assert "[1]，" in out
    assert "https://example.com/a,b" in out  # literal comma untouched (not turned into fullwidth ，)
    assert "a，b" not in out


def test_nmt_pre_filter_and_engine_batch_with_stub_provider():
    class StubNMT(CTranslate2NMTProvider):
        kind = "ct2_nmt"

        def __init__(self):
            self.received: list[str] = []

        async def translate_texts(self, texts, beam_size=None):
            self.received.extend(texts)
            return ["" for _ in texts]

    stub = StubNMT()
    engine = TranslationEngine(stub)
    items = [
        BatchItem("f1", "E = mc^2", kind="formula"),
        BatchItem("h1", "Introduction", kind="heading"),
        BatchItem("p1", "The encoder achieves 94.2% accuracy on ImageNet [3], details at https://arxiv.org/abs/1234.", kind="paragraph"),
    ]

    # Deterministic stub: returns fluent-looking Chinese for any prose segment
    async def fake_translate(texts, beam_size=None):
        stub.received.extend(texts)
        return ["编码器实现了" for _ in texts]

    stub.translate_texts = fake_translate  # type: ignore[method-assign]
    outs, failures = asyncio.run(engine.translate_batch(items))
    assert failures == {}
    assert len(outs) == 3
    by_id = {o.sentence_id: o.translation for o in outs}
    assert by_id["f1"] == "E = mc^2"
    assert by_id["h1"] == "引言"
    assert "[3]" in by_id["p1"] and "https://arxiv.org/abs/1234" in by_id["p1"]
    assert all("arxiv.org" not in s and "[3]" not in s for s in stub.received)


def test_default_provider_is_ct2_nmt_and_switches_stop_local_llama(make_harness):
    with make_harness("nmt-default", auto_start_worker=False) as h:
        c = h.client
        mm = h.app.state.model_manager
        mm.provider_override = None

        s = c.get("/api/settings").json()["settings"]["model"]
        assert s["provider"] == "ct2_nmt"
        assert s["nmt_beam_size"] == 2
        assert s["nmt_auto_download"] is True

        sleep_proc2 = None
        # Start from llama_cpp provider with a running fake llama process, then switch to ct2_nmt (default auto_stop=True).
        c.put("/api/settings", json={"model": {"provider": "llama_cpp"}})
        sleep_proc = subprocess.Popen(["sleep", "30"])
        mm._process = sleep_proc
        mm.base_url = "http://127.0.0.1:59992/v1"
        mm.state = "running"
        try:
            with patch.object(mm, "_start_server_locked", new=AsyncMock(side_effect=AssertionError("llama must NOT start for NMT"))):
                r = c.put("/api/settings", json={"model": {"provider": "ct2_nmt", "nmt_beam_size": 1}})
                assert r.status_code == 200, r.text
                sleep_proc.wait(timeout=5)
                assert sleep_proc.poll() is not None

                # auto_stop_llama=false (user chose 保留运行 in dialog) must NOT stop old process, and NMT checks never kill it.
                c.put("/api/settings", json={"model": {"provider": "llama_cpp"}})
                sleep_proc2 = subprocess.Popen(["sleep", "30"])
                mm._process = sleep_proc2
                mm.base_url = "http://127.0.0.1:59992/v1"
                mm.state = "running"
                c.put("/api/settings?auto_stop_llama=false", json={"model": {"provider": "ct2_nmt"}})
                time.sleep(0.2)
                assert sleep_proc2.poll() is None, "auto_stop_llama=false must keep previous process running"

                # Switching settings provider to ct2_nmt via PUT stops local llama and never starts it in ensure/start_server.
                async def _checks():
                    ok, msg = await mm.start_server()
                    # start_server in NMT mode tries ensure_available_for_worker -> model not installed in temp dir
                    # so it raises ModelError offline unless auto-download mocked; assert it never calls _start_server_locked.
                    _ = (ok, msg)

                # Direct ensure_available_for_worker with auto_download=False -> clean message, never starts llama, never kills kept process.
                c.put("/api/settings", json={"model": {"nmt_auto_download": False}})
                ok, msg = asyncio.run(mm.ensure_available_for_worker())
                assert ok is False and "尚未下载" in msg
                if sleep_proc2 is not None:
                    assert sleep_proc2.poll() is None, "NMT ensure_available_for_worker must not kill kept llama process"
                st = asyncio.run(mm.get_status())
                assert st["provider"] == "ct2_nmt"
                assert st["provider_setting"] == "ct2_nmt"
                assert st["nmt_installed"] is False
                assert st["state"] == "not_installed"
                # start_server in NMT mode must not spawn llama (expect ModelError for missing model, not llama start).
                from app.services.providers import ModelError
                with pytest.raises(ModelError):
                    asyncio.run(mm.start_server())
                assert mm._process is sleep_proc2 and sleep_proc2.poll() is None
        finally:
            if sleep_proc.poll() is None:
                sleep_proc.kill()
                sleep_proc.wait(timeout=5)
            if sleep_proc2 is not None and sleep_proc2.poll() is None:
                sleep_proc2.kill()
                sleep_proc2.wait(timeout=5)


def test_nmt_install_endpoint_honours_auto_stop_llama_keep_choice(make_harness):
    from app.services.providers import ModelError

    with make_harness("nmt-install-autostop", auto_start_worker=False) as h:
        c = h.client
        mm = h.app.state.model_manager
        mm.provider_override = None
        c.put("/api/settings", json={"model": {"provider": "llama_cpp"}})

        kept_proc = subprocess.Popen(["sleep", "30"])
        mm._process = kept_proc
        mm.base_url = "http://127.0.0.1:59993/v1"
        mm.state = "running"

        # Pipeline fails fast at the first download file (after the llama release point) — zero network I/O.
        abort_dl = AsyncMock(side_effect=ModelError("bad_response", "stub stop before network"))
        try:
            with patch.object(mm, "_stream_download", new=abort_dl):
                r = c.post("/api/nmt/install?auto_stop_llama=false")
                assert r.status_code == 202, r.text
                for _ in range(60):
                    if not mm.download.get("active") and mm.install_task is not None and mm.install_task.done():
                        break
                    time.sleep(0.05)
                assert kept_proc.poll() is None, "NMT download with auto_stop_llama=false must not kill kept llama process"
                assert c.get("/api/settings").json()["settings"]["model"]["provider"] == "ct2_nmt"

                # Default auto_stop_llama=true stops llama before downloading.
                c.put("/api/settings?auto_stop_llama=false", json={"model": {"provider": "llama_cpp"}})
                kept_proc2 = subprocess.Popen(["sleep", "30"])
                mm._process = kept_proc2
                mm.base_url = "http://127.0.0.1:59993/v1"
                mm.state = "running"
                try:
                    r2 = c.post("/api/nmt/install")
                    assert r2.status_code == 202, r2.text
                    kept_proc2.wait(timeout=5)
                    assert kept_proc2.poll() is not None
                    for _ in range(60):
                        if mm.install_task is not None and mm.install_task.done():
                            break
                        time.sleep(0.05)
                finally:
                    if kept_proc2.poll() is None:
                        kept_proc2.kill()
                        kept_proc2.wait(timeout=5)
        finally:
            if kept_proc.poll() is None:
                kept_proc.kill()
                kept_proc.wait(timeout=5)
            mm._process = None
            mm.base_url = None


def test_nmt_install_pipeline_atomic_staging_and_sha_verified():
    from app.config import AppPaths
    from app.db import Database
    from app.services.settings_service import SettingsService

    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"nmt-inst-{time.time_ns()}"
    paths = AppPaths(tmp).ensure()
    db = Database(paths.db_file)
    db.init_schema()
    st = SettingsService(db)
    from app.services.model_manager import ModelManager

    mm2 = ModelManager(paths, db, st, None)
    sha_by_size = {int(f["size"]): f["sha256"] for f in NMT_FILES}

    async def fake_stream2(url, part_file, expected_size, expected_sha256, cancel, **kwargs):
        part_file.write_bytes(b"a" * expected_size)

    async def fake_hash(path: Path):
        return sha_by_size[path.stat().st_size]

    async def fake_test2():
        return {"ok": True, "sample_zh": "测试中文通过", "latency_ms": 12}

    async def run_it():
        with patch.object(mm2, "_stream_download", side_effect=fake_stream2), patch.object(mm2, "_sha256_file", side_effect=fake_hash), patch.object(mm2, "run_self_test", side_effect=fake_test2):
            mm2.start_nmt_install()
            await asyncio.wait_for(mm2.install_task, timeout=15)
        assert nmt_model_installed(mm2.paths.models_dir), "installed marker and files must be in place"
        assert st.get_group("model")["provider"] == "ct2_nmt"
        assert mm2.download["percent"] == 100.0 and mm2.download["active"] is False
        assert (nmt_model_dir_target := mm2.paths.models_dir / NMT_SUBDIR).is_dir()
        assert not (mm2.paths.models_dir / "ct2" / ".opus-mt-en-zh-int8.staging").exists()

    asyncio.run(run_it())
    shutil.rmtree(tmp, ignore_errors=True)
    _ = NMT_PROVIDER


@pytest.mark.skipif(os.environ.get("TRANSLEX_RUN_NETWORK_TESTS") != "1", reason="Opt-in network test (set TRANSLEX_RUN_NETWORK_TESTS=1)")
def test_nmt_real_download_from_huggingface_opt_in():
    """Fresh empty model dir -> ensure_available_for_worker downloads 80MB via SHA-256 pipeline and self-tests."""
    from app.config import AppPaths
    from app.db import Database
    from app.services.settings_service import SettingsService
    from app.services.model_manager import ModelManager

    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"nmt-real-dl-{time.time_ns()}"
    paths = AppPaths(tmp).ensure()
    db = Database(paths.db_file)
    db.init_schema()
    st = SettingsService(db)
    assert st.get_group("model")["provider"] == "ct2_nmt"
    mm = ModelManager(paths, db, st, None)

    async def run_it():
        try:
            ok, msg = await asyncio.wait_for(mm.ensure_available_for_worker(), timeout=120)
            assert ok, msg
            assert nmt_model_installed(paths.models_dir)
            assert mm._process is None, "NMT must never spawn llama-server process"
        finally:
            await mm.shutdown()

    asyncio.run(run_it())
    shutil.rmtree(tmp, ignore_errors=True)


# ---------- Real CTranslate2 + OPUS-MT inference tests (skipped only if weights unavailable offline) ----------


@pytest.mark.skipif(not (_SEED_MODEL_DIR / "model.bin").is_file(), reason="Pre-seeded OPUS-MT CT2 weights not present")
def test_real_ct2_nmt_translation_preserves_protected_literals(tmp_path):
    models_dir = tmp_path / "models"
    target = _seed_weights_into(models_dir)
    assert nmt_model_installed(models_dir)

    provider = CTranslate2NMTProvider(target, beam_size=2, threads=6)
    items = [
        BatchItem("s1", "Dichotomous image segmentation aims to separate foreground from background [1], see https://doi.org/10.1000/xyz123.", "paragraph"),
        BatchItem("s2", "The loss is computed as $\\mathcal{L} = \\sum_i (y_i - \\hat{y}_i)^2$ over all pixels [2, 3].", "paragraph"),
        BatchItem("s3", "We achieve 95.4% accuracy on ImageNet, outperforming previous baselines by 2.1%.", "paragraph"),
    ]
    t0 = time.perf_counter()
    outs, failures = asyncio.run(TranslationEngine(provider).translate_batch(items))
    dt = time.perf_counter() - t0
    print(f"\nREAL CT2 NMT: 3 sentences translated in {dt*1000:.0f} ms (including model load): {[o.translation for o in outs]}")

    assert failures == {}
    assert len(outs) == 3
    assert all(len(o.translation) > 4 for o in outs)
    assert "https://doi.org/10.1000/xyz123" in outs[0].translation
    assert "[1]" in outs[0].translation
    assert "。[1]" not in outs[0].translation, f"Chinese period must not precede citation [1]: {outs[0].translation}"
    assert "$\\mathcal{L} = \\sum_i (y_i - \\hat{y}_i)^2$" in outs[1].translation, outs[1].translation
    assert "[2, 3]" in outs[1].translation
    assert "。[2" not in outs[1].translation
    assert "95.4%" in outs[2].translation and "2.1%" in outs[2].translation


@pytest.mark.skipif(not (_SEED_MODEL_DIR / "model.bin").is_file(), reason="Pre-seeded OPUS-MT CT2 weights not present")
def test_real_ct2_nmt_full_pdf_end_to_end_via_worker(make_harness):
    """Full document pipeline with default provider=ct2_nmt, zero provider_override, real worker translation."""
    import pymupdf
    from app.services.pdf_parser import parse_pdf

    with make_harness("nmt-real-e2e", auto_start_worker=True, warmup_model=False) as h:
        c = h.client
        app = h.app
        mm = app.state.model_manager
        # Disable ScriptedProvider override so default ct2_nmt route is genuinely exercised.
        mm.provider_override = None
        _seed_weights_into(app.state.config.paths.models_dir)
        assert nmt_model_installed(app.state.config.paths.models_dir)

        # Build a realistic 12-page paper PDF with citations and URLs.
        pdf = pymupdf.open()
        for p in range(12):
            page = pdf.new_page(width=595, height=842)
            page.insert_text((50, 55), f"{p+1} Experimental Evaluation of Dense Retrieval Models", fontsize=12)
            for b in range(10):
                y = 85 + b * 62
                lines = [
                    f"Our retrieval encoder improves precision by {92 + b * 0.3:.1f}% on benchmark {p+1} compared with baseline methods [1, 2].",
                    "The model maps queries and documents into a shared dense space using bidirectional attention layers for fast nearest neighbor search [3].",
                ]
                page.insert_text((50, y), lines[0][:82], fontsize=10)
                page.insert_text((50, y + 13), lines[0][82:], fontsize=10)
                page.insert_text((50, y + 30), lines[1][:82], fontsize=10)
                page.insert_text((50, y + 43), lines[1][82:], fontsize=10)
        pdf_bytes = pdf.tobytes()
        pdf.close()

        r = c.post("/api/documents/upload", files={"file": ("nmt-paper.pdf", pdf_bytes, "application/pdf")})
        assert r.status_code in (200, 201), r.text
        did = r.json()["id"]

        deadline = time.monotonic() + 90
        final_doc = None
        t_start = time.monotonic()
        while time.monotonic() < deadline:
            d = c.get(f"/api/documents/{did}").json()
            if d.get("status") in ("completed", "partial", "needs_confirmation", "failed", "paused"):
                final_doc = d
                break
            time.sleep(0.3)
        elapsed = time.monotonic() - t_start
        assert final_doc is not None, "document did not finish in 90s under real CTranslate2 NMT"

        pg_count = c.get(f"/api/documents/{did}/pages/1").json()["page_count"]
        completed_pages = final_doc.get("completed_pages") or 0
        total_s = final_doc.get("total_sentences") or 0
        done_s = final_doc.get("translated_sentences") or 0
        print(
            f"\nREAL PDF E2E NMT: pages={pg_count} completed_pages={completed_pages} status={final_doc.get('status')} "
            f"sentences={done_s}/{total_s} coverage={final_doc.get('sentence_coverage')}% wall={elapsed:.2f}s"
        )
        assert completed_pages == 12, f"expected all 12 pages completed, got {completed_pages} (status={final_doc.get('status')})"
        assert final_doc.get("status") in ("completed", "needs_confirmation")
        assert total_s > 100 and done_s >= int(total_s * 0.95)

        # Verify formula/citation preservation on page 1 translated content.
        p1 = c.get(f"/api/documents/{did}/pages/1?lite=1").json()
        zh_texts = " ".join((it.get("translation") or "") for it in p1["items"])
        assert "[1, 2]" in zh_texts or "[1]" in zh_texts, f"citations must survive verbatim: {zh_texts[:300]}"

        # Assert llama-server was NEVER spawned during NMT translation.
        ps = subprocess.check_output(["ps", "-axo", "pid=,command="], text=True)
        ours = [l for l in ps.splitlines() if "llama-server" in l and str(app.state.config.paths.root) in l]
        assert not ours, f"NMT must never spawn llama-server: {ours}"

        _ = parse_pdf


def test_nmt_figure_labels_use_direct_nmt_translation_not_prompt():
    """NMT provider must never receive Chinese JSON prompts via chat(); label text goes through literal-safe NMT."""
    import tempfile

    class RecordingNMT:
        kind = "ct2_nmt"

        def __init__(self):
            self.texts_seen: list[str] = []
            self.chat_called = False

        async def chat(self, *a, **k):
            self.chat_called = True
            return "NOT_JSON"

        async def translate_texts(self, texts, beam_size=None):
            self.texts_seen.extend(texts)
            return ["知识迁移" for _ in texts]

    from app.config import AppPaths
    from app.db import Database
    from app.services.layout_service import LayoutService
    from datetime import datetime, timezone

    tmp = Path(tempfile.mkdtemp(prefix="nmt-label-unit-"))
    now = datetime.now(timezone.utc).isoformat()
    paths = AppPaths(tmp).ensure()
    db = Database(paths.db_file)
    db.init_schema()
    with db.connect(write=True) as conn:
        cols_d = [r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall() if r["notnull"] and r["dflt_value"] is None and r["pk"] == 0]
        vals_d = {c: (now if "at" in c else "x") for c in cols_d}
        vals_d.update({"id": "d1", "title": "T", "original_filename": "t.pdf", "file_path": "d1.pdf", "sha256": "abc", "page_count": 1, "parse_status": "ready", "status": "completed"})
        ks = list(vals_d)
        conn.execute(f"INSERT INTO documents({','.join(ks)}) VALUES ({','.join('?' for _ in ks)})", [vals_d[k] for k in ks])
        cols_l = [r["name"] for r in conn.execute("PRAGMA table_info(figure_labels)").fetchall() if r["notnull"] and r["dflt_value"] is None and r["pk"] == 0]
        vals_l = {c: (now if "at" in c else "x") for c in cols_l}
        vals_l.update({"label_id": "lbl-1", "document_id": "d1", "page_number": 1, "source_text": "Knowledge Transfer https://example.com/fig", "bbox_json": "[10,10,120,25]", "origin": "vector", "is_manually_edited": 0})
        ks = list(vals_l)
        conn.execute(f"INSERT INTO figure_labels({','.join(ks)}) VALUES ({','.join('?' for _ in ks)})", [vals_l[k] for k in ks])

    prov = RecordingNMT()

    class MM:
        def get_translation_provider(self):
            return prov

    layout = LayoutService.__new__(LayoutService)
    layout.db = db
    layout.model_manager = MM()
    layout._emit = lambda *a, **k: None

    asyncio.run(layout._translate_pending_figure_labels("d1", 1))
    row = db.query_one("SELECT translation FROM figure_labels WHERE label_id='lbl-1'")
    assert prov.chat_called is False, "NMT must not be called via prompt chat for labels"
    assert row["translation"] and "知识迁移" in row["translation"] and "https://example.com/fig" in row["translation"]
    assert all("__AC" not in s and "翻译" not in s for s in prov.texts_seen), f"prompts/placeholders leaked into NMT input: {prov.texts_seen}"
    shutil.rmtree(tmp, ignore_errors=True)
