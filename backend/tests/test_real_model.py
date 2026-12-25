from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import httpx
import psutil
import pymupdf
import pytest

from app.config import AppPaths, PROJECT_ROOT

pytestmark = pytest.mark.real_model


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


def _make_realistic_paper_pdf() -> bytes:
    doc = pymupdf.open()
    for pno in range(3):
        page = doc.new_page(width=595, height=842)
        page.insert_text((48, 22), "Journal of Applied Machine Intelligence", fontsize=8)
        page.insert_text((290, 822), str(pno + 1), fontsize=9)

    p0 = doc.load_page(0)
    p0.insert_text((52, 60), "Context-Aware Scientific Document Translation", fontsize=16)
    p0.insert_textbox(
        pymupdf.Rect(52, 85, 540, 770),
        "Abstract. Scientific document translation requires preserving citations, equations, and domain terminology. "
        "We present a local-first bilingual reading system that runs entirely on consumer hardware [1]. "
        "In controlled experiments on 1,200 research papers, our approach maintains 98.4% citation fidelity. "
        "Unlike cloud-based services, all inference happens on the user's device without uploading sensitive manuscripts. "
        "Figure 1 illustrates the overall architecture of our pipeline. The model achieves a BLEU score of 42.7 points.",
        fontsize=10.5,
    )

    p1 = doc.load_page(1)
    p1.insert_text((52, 58), "1. Methodology", fontsize=13)
    p1.insert_textbox(
        pymupdf.Rect(52, 80, 540, 770),
        "Existing neural machine translation systems often fail to respect document-level context (Smith et al., 2023). "
        "Specifically, ambiguous pronouns and recurring technical terms are frequently translated inconsistently across pages. "
        "To mitigate this issue, we constrain decoding with a terminology dictionary and contextual embeddings [2, 3]. "
        "Each source sentence is assigned a persistent identifier so bilingual alignment never relies on array positions. "
        "Mathematical expressions such as $E = mc^2$ are protected during decoding and restored afterwards. "
        "The inference latency grows linearly with the number of generated tokens at approximately 14 tokens/s on Apple M1.",
        fontsize=10.5,
    )

    p2 = doc.load_page(2)
    p2.insert_text((52, 58), "2. Results and Conclusion", fontsize=13)
    p2.insert_textbox(
        pymupdf.Rect(52, 80, 540, 560),
        "Table 2 reports quantitative results across three scientific domains. Our method improves human preference by 17.3% over baseline models. "
        "Manual corrections are never overwritten by subsequent background translation attempts, ensuring user trust. "
        "We believe local-first architectures represent a practical direction for privacy-sensitive academic workflows. "
        "Additional details and reproducible benchmarks are available at https://doi.org/10.5555/hymt3.academic.",
        fontsize=10.5,
    )
    p2.insert_text((52, 580), "References", fontsize=12)
    p2.insert_textbox(
        pymupdf.Rect(52, 600, 540, 760),
        "[1] Smith, J., and Brown, K. (2023). Neural machine translation in science. Journal of AI Research, 75, 201-230. https://doi.org/10.1000/jair.2023.75",
        fontsize=9,
    )
    doc.set_metadata({"title": "Context-Aware Scientific Document Translation", "author": "Zhang San"})
    data = doc.tobytes()
    doc.close()
    return data


@pytest.mark.real_model
def test_real_hy_mt3_q8_pipeline_memory_quality_and_offline_reading(tmp_path):
    workspace = PROJECT_ROOT
    binary_src = workspace / ".data" / "runtime" / "llama.cpp"
    model_src = workspace / ".data" / "models" / "Hy-MT3-1.8B-Q8_0.gguf"
    if not (binary_src / "llama-server").is_file() or not model_src.is_file():
        pytest.skip("Real Hy-MT3 Q8_0 model or llama.cpp runtime not present in .data")

    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.config import AppConfig

    data_root = tmp_path / "real-data"
    paths = AppPaths(data_root).ensure()
    # Link model & copy runtime so ModelManager runs its genuine server lifecycle.
    _link_or_copy(model_src, paths.models_dir / model_src.name)
    shutil.copytree(binary_src, paths.runtime_dir / "llama.cpp", symlinks=True, dirs_exist_ok=True)
    for f in (paths.runtime_dir / "llama.cpp").iterdir():
        if f.name == "llama-server" or f.suffix == ".dylib":
            try:
                f.chmod(f.stat().st_mode | 0o111)
            except OSError:
                pass

    cfg = AppConfig(paths=paths, locked_by_env=True, pointer_file=tmp_path / "ptr.json", auto_start_worker=True, warmup_model=False)
    app = create_app(cfg)

    metrics = {"model_file": model_src.name, "model_sha256_verified": None, "timeline": [], "rss_series_mb": []}
    t_start = time.time()
    try:
        with TestClient(app) as client:
            mm = app.state.model_manager
            # Real SHA-256 verification through ModelManager's own hash function (async).
            metrics["model_sha256"] = client.portal.call(mm._sha256_file, model_src)
            assert metrics["model_sha256"] == "03e246991a57d31fe01ac203331e032eabd327ffd0098e570411b811f6119af8"
            metrics["model_sha256_verified"] = True

            # Start real llama-server via API route (managed subprocess, random loopback port, API key).
            r_start = client.post("/api/model/start")
            assert r_start.status_code == 200, r_start.text
            st = r_start.json()
            assert st["server_running"] is True and st["owns_process"] is True
            proc = mm._process
            assert proc is not None and proc.poll() is None
            ps = psutil.Process(proc.pid)
            rss_load = round(ps.memory_info().rss / 1024**2, 1)
            metrics["rss_after_load_mb"] = rss_load

            # Verify local API key auth enforced on llama-server.
            unauth = httpx.get(f"{mm.base_url}/models", timeout=3.0)
            assert unauth.status_code in (401, 403), f"Unauthenticated request unexpectedly allowed: {unauth.status_code}"
            auth = httpx.get(f"{mm.base_url}/models", headers={"Authorization": f"Bearer {mm._api_key}"}, timeout=3.0)
            assert auth.status_code == 200
            metrics["api_key_auth_enforced"] = True

            # Real self-test translation.
            r_test = client.post("/api/model/test")
            assert r_test.status_code == 200
            test_res = r_test.json()
            metrics["self_test"] = test_res
            assert test_res["ok"] is True, test_res

            # Upload realistic paper and let REAL model translate all pages in background.
            pdf_bytes = _make_realistic_paper_pdf()
            up = client.post("/api/documents/upload", files={"file": ("hy-mt3-paper.pdf", pdf_bytes, "application/pdf")})
            assert up.status_code == 201
            did = up.json()["id"]
            t_upload = time.time()
            saw_incremental = False
            peak_rss = rss_load
            page_first_completed_at: dict[int, float] = {}

            deadline = time.time() + 600
            while time.time() < deadline:
                d = client.get(f"/api/documents/{did}").json()
                rss_now = round(ps.memory_info().rss / 1024**2, 1)
                peak_rss = max(peak_rss, rss_now)
                metrics["rss_series_mb"].append(rss_now)
                done_now = {
                    r["page_number"]
                    for r in app.state.db.query_all(
                        "SELECT page_number FROM pages WHERE document_id=? AND status='completed'", (did,)
                    )
                }
                for pn in done_now:
                    if pn not in page_first_completed_at:
                        page_first_completed_at[pn] = round(time.time() - t_upload, 1)
                if not saw_incremental and 1 in page_first_completed_at and d["status"] == "translating":
                    saw_incremental = True
                    metrics["first_page_ready_seconds"] = page_first_completed_at[1]
                if d["status"] == "completed":
                    for pn in done_now:
                        if pn not in page_first_completed_at:
                            page_first_completed_at[pn] = round(time.time() - t_upload, 1)
                    break
                if d["status"] == "paused":
                    pytest.fail(f"Real model task paused unexpectedly: {d}")
                time.sleep(1.5)

            metrics["saw_incremental_page1"] = saw_incremental
            metrics["page_first_completed_seconds"] = page_first_completed_at
            d_after = client.get(f"/api/documents/{did}").json()
            # Retry once if any single sentence hit stochastic validation failure.
            if d_after["status"] != "completed" and d_after["failed_pages"] > 0:
                client.post(f"/api/documents/{did}/task/retry")
                time.sleep(2)
                deadline2 = time.time() + 180
                while time.time() < deadline2:
                    d_after = client.get(f"/api/documents/{did}").json()
                    if d_after["status"] == "completed":
                        break
                    time.sleep(1.5)
            metrics["total_translation_seconds"] = round(time.time() - t_upload, 1)
            metrics["final_status"] = d_after["status"]
            metrics["completed_pages"] = d_after["completed_pages"]
            metrics["page_count"] = d_after["page_count"]
            metrics["translated_sentences"] = d_after["translated_sentences"]
            metrics["total_sentences"] = d_after["total_sentences"]
            assert d_after["status"] == "completed", f"Real translation did not complete: {d_after}"

            # Inspect page 1 real Chinese quality and reference preservation on page 3.
            p1 = client.get(f"/api/documents/{did}/pages/1").json()
            p1_translations = [it["translation"] for it in p1["items"] if it["kind"] in ("paragraph", "title")]
            cjk_total = sum(len([ch for ch in t if "\u4e00" <= ch <= "\u9fff"]) for t in p1_translations)
            assert cjk_total > 80, p1_translations
            metrics["page1_sample_translations"] = p1_translations[:6]

            p2 = client.get(f"/api/documents/{did}/pages/2").json()
            p2_body_zh = [it for it in p2["items"] if it["kind"] == "paragraph"]
            assert p2_body_zh and all(
                len([ch for ch in it["translation"] if "\u4e00" <= ch <= "\u9fff"]) >= 5
                for it in p2_body_zh
            ), [it["translation"] for it in p2_body_zh]
            metrics["page2_sample_translations"] = [it["translation"] for it in p2_body_zh[:3]]

            p3 = client.get(f"/api/documents/{did}/pages/3").json()
            ref_items = [it for it in p3["items"] if it["kind"] == "reference"]
            assert ref_items and all("10.1000/jair.2023.75" in it["translation"] for it in ref_items)

            # Real model manual edit protection on retranslate.
            editable = next(it for it in p1["items"] if it["kind"] == "paragraph")
            sid = editable["sentence_ids"][0]
            edited_text = "这是我在阅读时精心校订的中文译文，任何后台任务都不得覆盖它。"
            r_edit = client.patch(f"/api/sentences/{sid}", json={"text": edited_text, "base_revision": editable["revision"]})
            assert r_edit.status_code == 200

            # Non-forced retranslate refreshes machine only, keeps manual final.
            r_re1 = client.post(f"/api/sentences/{sid}/retranslate", json={"replace_manual": False})
            assert r_re1.status_code == 200, r_re1.text
            assert r_re1.json()["sentence"]["final_translation"] == edited_text
            assert r_re1.json()["sentence"]["is_manually_edited"] == 1

            # Explicit force overwrite replaces, and undo restores manual text.
            r_re2 = client.post(f"/api/sentences/{sid}/retranslate", json={"replace_manual": True})
            assert r_re2.status_code == 200, r_re2.text
            assert r_re2.json()["sentence"]["final_translation"] != edited_text
            r_undo = client.post(f"/api/sentences/{sid}/undo")
            assert r_undo.status_code == 200 and r_undo.json()["final_translation"] == edited_text

            # Extra burst of retranslations to test sustained memory stability (no leak).
            rss_pre_burst = round(ps.memory_info().rss / 1024**2, 1)
            other_items = [it for it in p1["items"] if it["sentence_ids"][0] != sid][:5]
            for it in other_items:
                rr = client.post(f"/api/sentences/{it['sentence_ids'][0]}/retranslate", json={"replace_manual": False})
                assert rr.status_code == 200
                r_now = round(ps.memory_info().rss / 1024**2, 1)
                peak_rss = max(peak_rss, r_now)
            rss_post_burst = round(ps.memory_info().rss / 1024**2, 1)
            metrics["rss_pre_burst_mb"] = rss_pre_burst
            metrics["rss_post_burst_mb"] = rss_post_burst
            metrics["rss_growth_after_warmup_mb"] = round(rss_post_burst - rss_pre_burst, 1)
            metrics["peak_rss_mb"] = peak_rss
            assert peak_rss < 3400, f"Peak model RSS too high: {peak_rss} MB"
            assert rss_post_burst - rss_pre_burst < 250, f"Suspicious RSS growth during burst: {rss_post_burst - rss_pre_burst}"

            # Stop model via API -> no orphan process -> completed docs still fully readable.
            r_stop = client.post("/api/model/stop")
            assert r_stop.status_code == 200
            time.sleep(0.5)
            assert mm._process is None
            # Verify process PID is gone.
            assert not psutil.pid_exists(proc.pid), "llama-server process still alive after stop"
            p1_offline = client.get(f"/api/documents/{did}/pages/1").json()
            assert any(it["sentence_ids"][0] == sid and it["translation"] == edited_text for it in p1_offline["items"])
            metrics["readable_after_model_stop"] = True
            metrics["elapsed_total_seconds"] = round(time.time() - t_start, 1)
    finally:
        out_dir = workspace / "docs" / "test-data"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "real_model_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
