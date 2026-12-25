from __future__ import annotations

import io
import time
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw, ImageFont

from conftest import parse_and_translate_sync, upload_pdf


def _make_bitmap_figure_pdf() -> bytes:
    """PDF page with body vector text + an embedded bitmap PNG containing English labels in pixels only."""
    img = Image.new("RGB", (900, 320), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=44)
    draw.rectangle([30, 30, 870, 290], outline=(180, 190, 200), width=3)
    draw.text((60, 55), "Knowledge Transfer", fill=(20, 20, 20), font=font)
    draw.text((60, 155), "Attention Weights", fill=(20, 20, 20), font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    png_bytes = buf.getvalue()

    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((50, 50), "Neural Knowledge Transfer Evaluation", fontsize=14)
    page.insert_text((50, 85), "Our approach transfers knowledge across domains with consistent accuracy gains on benchmarks.", fontsize=10.5)
    page.insert_text((50, 103), "We report detailed ablation results and visualization of internal representations in the figure below.", fontsize=10.5)
    page.insert_image(pymupdf.Rect(70, 190, 530, 355), stream=png_bytes)
    page.insert_text((100, 375), "Figure 1. Model architecture overview", fontsize=9)
    page.insert_text((50, 420), "The experiments demonstrate robust generalization across all tested transfer scenarios.", fontsize=10.5)
    doc.set_metadata({"title": "Bitmap OCR Pipeline Study"})
    b = doc.tobytes()
    doc.close()
    return b


class _NMTLabelProvider:
    kind = "ct2_nmt"

    async def health_check(self):
        return {"reachable": True, "models": ["stub-nmt"]}

    async def translate_texts(self, texts, beam_size=None):
        out = []
        for t in texts:
            if "Knowledge" in t and "Transfer" in t:
                out.append("知识迁移")
            elif "Attention" in t or "Weights" in t:
                out.append("注意力权重")
            else:
                out.append("神经网络方法在基准测试上取得了稳定精度提升。")
        return out

    async def chat(self, messages, **kw):
        raise AssertionError("NMT provider chat must never be called for label translation")

    async def close(self):
        pass


def test_all_three_routes_default_zero_ocr_and_independent_flags(make_harness, monkeypatch):
    with make_harness("ocr-policy-independent", auto_start_worker=False) as h:
        c = h.client
        layout = h.app.state.layout_service
        mm = h.app.state.model_manager
        mm.provider_override = None

        # Pretend user already downloaded OCR runtime & model weights — flags default False must STILL mean zero OCR.
        monkeypatch.setattr(layout.ocr_runtime, "is_installed", lambda: True)
        monkeypatch.setattr(layout.ocr_runtime, "activate", lambda: False)
        monkeypatch.setattr(layout.ocr_service, "resolve_files", lambda: (Path("g.gguf"), Path("m.gguf")))

        s = c.get("/api/settings").json()["settings"]["translation"]
        assert s["ocr_enabled_nmt"] is False and s["ocr_enabled_llama"] is False and s["ocr_enabled_api"] is False

        for prov in ("ct2_nmt", "llama_cpp", "external_api"):
            c.put("/api/settings", json={"model": {"provider": prov}})
            p = layout.effective_ocr_policy()
            assert p["enabled"] is False and p["missing"] == "disabled_for_route", f"{prov} default must be zero OCR: {p}"

        # Enable ONLY NMT flag -> llama & api stay False (互不影响)
        c.put("/api/settings", json={"model": {"provider": "ct2_nmt"}, "translation": {"ocr_enabled_nmt": True}})
        assert layout.effective_ocr_policy()["enabled"] is True

        c.put("/api/settings", json={"model": {"provider": "llama_cpp"}})
        p_llm = layout.effective_ocr_policy()
        assert p_llm["enabled"] is False and p_llm["flag_key"] == "ocr_enabled_llama", p_llm

        # Enable llama flag -> api still False; NMT flag stays True
        c.put("/api/settings", json={"translation": {"ocr_enabled_llama": True}, "model": {"provider": "external_api"}})
        assert layout.effective_ocr_policy()["enabled"] is False  # api flag still False

        c.put("/api/settings", json={"translation": {"ocr_enabled_api": True}})
        assert layout.effective_ocr_policy()["enabled"] is True

        # Disable NMT flag -> llama and api remain True
        c.put("/api/settings", json={"translation": {"ocr_enabled_nmt": False}})
        tr = c.get("/api/settings").json()["settings"]["translation"]
        assert tr["ocr_enabled_nmt"] is False and tr["ocr_enabled_llama"] is True and tr["ocr_enabled_api"] is True

        # Non-boolean rejected
        assert c.put("/api/settings", json={"translation": {"ocr_enabled_api": "yes"}}).status_code == 400

        # Intel build policy: never OCR and reason text contains no 'llama' or 'ocr' words
        monkeypatch.setattr("app.config.supports_local_llama", lambda: False)
        pi = layout.effective_ocr_policy()
        assert pi["enabled"] is False
        assert "llama" not in pi["reason"].lower() and "ocr" not in pi["reason"].lower(), pi["reason"]


def test_default_all_routes_zero_ocr_even_with_runtime_installed(make_harness, monkeypatch):
    data = _make_bitmap_figure_pdf()
    with make_harness("ocr-default-zero", auto_start_worker=False) as h:
        c = h.client
        layout = h.app.state.layout_service
        mm = h.app.state.model_manager
        monkeypatch.setattr(layout.ocr_runtime, "is_installed", lambda: True)
        monkeypatch.setattr(layout.ocr_runtime, "activate", lambda: False)
        mm.provider_override = _NMTLabelProvider()

        doc = parse_and_translate_sync(h, data, "zero-ocr.pdf")
        assert doc.get("status") == "completed", doc
        did = doc["id"]
        pm = c.get(f"/api/documents/{did}/pages/1?lite=1")
        assert pm.status_code == 200
        assert pm.json()["layout_flags"]["ocr_needed"] is False
        time.sleep(0.4)
        ocr_labels = h.app.state.db.query_all("SELECT * FROM figure_labels WHERE document_id=? AND origin='ocr'", (did,))
        assert ocr_labels == []


def test_enabled_ocr_route_bitmap_to_vector_pdf_pipeline(make_harness, monkeypatch):
    """Enable OCR on NMT route only -> pixel English -> real detection/recognition -> NMT label translation -> vector PDF."""
    import rapidocr_onnxruntime as rmod

    data = _make_bitmap_figure_pdf()
    with make_harness("ocr-e2e-bitmap", auto_start_worker=False) as h:
        c = h.client
        layout = h.app.state.layout_service
        mm = h.app.state.model_manager
        monkeypatch.setattr(layout.ocr_runtime, "is_installed", lambda: True)
        monkeypatch.setattr(layout.ocr_runtime, "activate", lambda: False)
        monkeypatch.setattr(layout.ocr_service, "resolve_files", lambda: (Path("g.gguf"), Path("m.gguf")))
        mm.provider_override = _NMTLabelProvider()

        # Simulate GLM-OCR crop recognition using real RapidOCR pixel recognition inside the mock so no llama process spawns.
        recognizer = rmod.RapidOCR()

        async def fake_glm_recognize(png_bytes: bytes) -> str:
            arr = np.array(Image.open(io.BytesIO(png_bytes)).convert("RGB"))
            out, _ = recognizer(arr)
            return " ".join(str(e[1]) for e in (out or []))

        monkeypatch.setattr(layout.ocr_service, "recognize_text", fake_glm_recognize)

        # Only enable NMT OCR flag (llama/api flags untouched and False)
        r = c.put("/api/settings", json={"translation": {"ocr_enabled_nmt": True}})
        assert r.status_code == 200, r.text

        doc = upload_pdf(c, data, "bitmap-labels.pdf")
        did = doc["id"]
        from app.services.pdf_parser import parse_pdf

        pdf_path = h.app.state.doc_service.pdf_path_for({"file_path": f"{did}.pdf"})
        parsed = parse_pdf(pdf_path, "bitmap-labels", True)
        job = h.app.state.db.query_one("SELECT * FROM parse_jobs WHERE document_id=? ORDER BY created_at DESC LIMIT 1", (did,))
        if job:
            with h.app.state.db.connect(write=True) as conn:
                conn.execute("UPDATE parse_jobs SET status='running' WHERE id=?", (job["id"],))
                conn.execute("UPDATE documents SET parse_status='parsing' WHERE id=?", (did,))
            h.app.state.worker._persist_parsed_document(dict(job), parsed)

        geom = layout._raw_geometry(did, 1)
        assert geom["raster_regions"]

        # Trigger via real production thread-safe path (GET page meta via to_thread -> schedule_ocr_for_page)
        pm = c.get(f"/api/documents/{did}/pages/1?lite=1")
        assert pm.status_code == 200

        deadline = time.monotonic() + 60
        done = False
        while time.monotonic() < deadline:
            if layout._is_ocr_done(did, 1):
                done = True
                break
            time.sleep(0.3)
        assert done, "background bitmap OCR did not finish within 60s"

        labels = h.app.state.db.query_all(
            "SELECT origin, source_text, translation FROM figure_labels WHERE document_id=? AND page_number=1 ORDER BY origin, label_id",
            (did,),
        )
        ocr_labels = [l for l in labels if l["origin"] == "ocr"]
        print("\nBitmap OCR labels found:", [(l["source_text"], l["translation"]) for l in ocr_labels])
        assert len(ocr_labels) >= 1

        vr = c.get(f"/api/documents/{did}/translated-vector-page/1")
        assert vr.status_code == 200 and vr.content[:4] == b"%PDF"
        vdoc = pymupdf.open(stream=vr.content, filetype="pdf")
        vtext = vdoc[0].get_text().replace(" ", "").replace("\n", "")
        vdoc.close()
        matched_zh = any((l["translation"] or "").replace(" ", "")[:3] in vtext for l in ocr_labels if l["translation"])
        assert matched_zh, f"translated OCR label not drawn in single-page vector PDF! text={vtext[:400]} labels={ocr_labels}"


def test_ocr_runtime_real_download_opt_in():
    import asyncio, os, shutil, tempfile
    from app.config import AppPaths
    from app.services.ocr_runtime import OCRRuntimeService

    if os.environ.get("TRANSLEX_RUN_NETWORK_TESTS") != "1":
        pytest.skip("Opt-in network test (set TRANSLEX_RUN_NETWORK_TESTS=1 to download OCR runtime)")

    tmp = Path(tempfile.mkdtemp(prefix="ocr-rt-test-"))
    paths = AppPaths(tmp).ensure()
    rt = OCRRuntimeService(paths)

    async def run_it():
        rt.start_install()
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            await asyncio.sleep(1.0)
            if not rt.status()["installing"]:
                break
        st = rt.status()
        assert st["installed"], f"install failed: {st}"
        assert rt.is_installed()

    asyncio.run(run_it())
    shutil.rmtree(tmp, ignore_errors=True)
