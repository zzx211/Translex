from __future__ import annotations

import json
import re
import inspect
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

import pymupdf
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import AppConfig, AppPaths
from app.main import create_app
from app.services.providers import BaseModelProvider, ModelError


def extract_batch_payload(messages: list[dict[str, str]]) -> dict:
    content = messages[-1]["content"]
    try:
        data = json.loads(content)
        if isinstance(data, dict) and "translations" in data:
            return data
    except ValueError:
        pass
    for line in reversed(content.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                data = json.loads(line)
                if isinstance(data, dict) and "translations" in data:
                    return data
            except ValueError:
                continue
    raise ValueError(f"Test fake provider could not find payload in prompt: {content[-200:]}")


class ScriptedProvider(BaseModelProvider):
    """Test double at the model boundary for deterministic fault injection.

    Default behavior produces syntactically valid Chinese translations that preserve
    placeholders and echoes source numbers via explicit formatting.
    """

    def __init__(self, responder: Callable | None = None):
        self.responder = responder
        self.calls: list[dict[str, Any]] = []
        self.reachable = True
        self.unreachable_error = ModelError("offline", "模拟模型服务未启动")

    async def health_check(self):
        if not self.reachable:
            raise self.unreachable_error
        return {"reachable": True, "models": ["scripted"]}

    async def chat(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 1200,
        temperature: float = 0.1,
        json_mode: bool = True,
        **kwargs,
    ) -> str:
        entry = {
            "messages": messages,
            "json_mode": json_mode,
            "max_tokens": max_tokens,
            "ids": [],
        }
        self.calls.append(entry)
        if not self.reachable:
            raise self.unreachable_error

        if self.responder is not None:
            res = self.responder(entry, len(self.calls))
            if inspect.isawaitable(res):
                res = await res
            if res is not None:
                return res

        if not json_mode:
            # Plain single-sentence fallback: extract text after final colon separator.
            content = messages[-1]["content"]
            tail = content.split("不要额外解释：")[-1].strip()
            entry["ids"] = ["<single-plain>"]
            return "这是单句直译结果：" + tail

        payload = extract_batch_payload(messages)
        ids = [t["id"] for t in payload.get("translations", [])]
        entry["ids"] = ids
        out = []
        for t in payload.get("translations", []):
            src = t["text"]
            tokens = re.findall(r"__AC\d+__", src)
            rest = re.sub(r"__AC\d+__", " ", src)
            nums = re.findall(r"(?<![A-Za-z])\d+(?:\.\d+)?(?![A-Za-z])", rest)
            zh = "这是流畅自然的中文译文。" + "".join(tokens) + (" " + " ".join(nums) if nums else "")
            out.append({"id": t["id"], "text": zh})
        return json.dumps({"translations": out}, ensure_ascii=False)


class AppHarness:
    def __init__(self, tmp_path: Path, auto_start_worker: bool = False, provider=None, warmup_model: bool = False):
        self.tmp_path = tmp_path
        self.data_dir = tmp_path / "at-data"
        self.pointer_file = tmp_path / "pointer" / "data-location.json"
        self.config = AppConfig(
            paths=AppPaths(self.data_dir).ensure(),
            locked_by_env=True,
            pointer_file=self.pointer_file,
            auto_start_worker=auto_start_worker,
            warmup_model=warmup_model,
        )
        self.provider = provider or ScriptedProvider()
        self.app = create_app(self.config)
        self.app.state.model_manager.provider_override = self.provider
        self.client: TestClient | None = None

    def __enter__(self) -> "AppHarness":
        self.client = TestClient(self.app)
        self.client.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self.client is not None:
            self.client.__exit__(exc_type, exc, tb)
        self.client = None

    def wait_doc_status(self, doc_id: str, targets: set[str], timeout: float = 15.0) -> dict:
        deadline = time.time() + timeout
        last = {}
        while time.time() < deadline:
            r = self.client.get(f"/api/documents/{doc_id}")
            if r.status_code == 200:
                last = r.json()
                if last["status"] in targets and last["parse_status"] in ("ready", "failed"):
                    return last
            time.sleep(0.08)
        raise AssertionError(f"Timed out waiting for {targets}, last status: {last.get('status')}, parse: {last.get('parse_status')}, error: {last.get('error_message')}, tasks: {self.app.state.db.query_all('SELECT status, pause_reason, last_error FROM translation_tasks')}")


@pytest.fixture
def make_harness(tmp_path):
    created = []

    def factory(name: str = "case", **kwargs) -> AppHarness:
        sub = tmp_path / name
        sub.mkdir(parents=True, exist_ok=True)
        h = AppHarness(sub, **kwargs)
        created.append(h)
        return h

    yield factory

    for h in created:
        if h.client is not None:
            h.client.__exit__(None, None, None)


def make_pdf_bytes(
    pages: list[str],
    title: str = "Academic Study on Neural Retrieval",
    author: str = "Jane Doe",
    toc: list | None = None,
    font_size: float = 11,
    landscape: bool = False,
) -> bytes:
    doc = pymupdf.open()
    for text in pages:
        w, h = (842, 595) if landscape else (595, 842)
        page = doc.new_page(width=w, height=h)
        page.insert_textbox(pymupdf.Rect(50, 55, w - 50, h - 60), text, fontsize=font_size)
    if title:
        doc.set_metadata({"title": title, "author": author})
    if toc:
        doc.set_toc(toc)
    data = doc.tobytes()
    doc.close()
    return data


def make_two_column_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    # Header title full width.
    page.insert_text((60, 50), "Two Column Transformer Evaluation", fontsize=16)
    # Left column: two blocks (top and bottom). Right column: two blocks (top and bottom).
    left_top = "Left column first paragraph discusses attention scores in detail."
    left_bottom = "Left column second paragraph presents results for the left method."
    right_top = "Right column first paragraph compares baseline networks across datasets."
    right_bottom = "Right column second paragraph concludes that precision improved steadily."
    page.insert_textbox(pymupdf.Rect(50, 90, 275, 220), left_top, fontsize=11)
    page.insert_textbox(pymupdf.Rect(50, 320, 275, 450), left_bottom, fontsize=11)
    page.insert_textbox(pymupdf.Rect(320, 90, 545, 220), right_top, fontsize=11)
    page.insert_textbox(pymupdf.Rect(320, 320, 545, 450), right_bottom, fontsize=11)
    # Page 2 needed so running header/footer repeated detection sample >= 2 with threshold 99?
    # threshold for <3 sample pages is 99 (disabled), so add 3 pages to enable running filter.
    for extra in range(2):
        pg = doc.new_page(width=595, height=842)
        pg.insert_text((50, 20), "Running Journal Header 2026", fontsize=8)
        pg.insert_text((285, 825), str(extra + 2), fontsize=9)
        pg.insert_textbox(pymupdf.Rect(50, 90, 545, 300), f"Additional page {extra+2} sentence for body text.", fontsize=11)
    page0 = doc.load_page(0)
    page0.insert_text((50, 20), "Running Journal Header 2026", fontsize=8)
    page0.insert_text((285, 825), "1", fontsize=9)
    doc.set_metadata({"title": "Two Column Transformer Evaluation"})
    data = doc.tobytes()
    doc.close()
    return data


def make_scanned_pdf_bytes(num_pages: int = 2) -> bytes:
    # Render text onto a pixmap image, insert ONLY image (no text layer) -> genuine scanned-style PDF.
    src = pymupdf.open()
    sp = src.new_page(width=595, height=842)
    sp.insert_textbox(pymupdf.Rect(50, 80, 545, 700), "Scanned page image text only inside bitmap pixels.", fontsize=14)
    pix = sp.get_pixmap(dpi=120)

    doc = pymupdf.open()
    for i in range(num_pages):
        page = doc.new_page(width=595, height=842)
        page.insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=pix)
    doc.set_metadata({"title": "Scanned Archive Document"})
    data = doc.tobytes()
    doc.close()
    src.close()
    return data


def make_cross_page_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    for pno in range(3):
        page = doc.new_page(width=595, height=842)
        page.insert_text((50, 20), "International Journal of Neural Computing", fontsize=8)
        page.insert_text((285, 825), str(pno + 1), fontsize=9)
    p0 = doc[0]
    p0.insert_text((55, 70), "Robust Representation Learning", fontsize=17)
    p0.insert_textbox(pymupdf.Rect(55, 100, 540, 380), "1. Introduction", fontsize=13)
    p0.insert_textbox(
        pymupdf.Rect(55, 130, 540, 760),
        "Smith et al. (2023) reported 12.5% gains [1]. Our method improves generalization across domains and continues on the next page with a transfor-",
        fontsize=11,
    )
    p1 = doc[1]
    p1.insert_textbox(
        pymupdf.Rect(55, 50, 540, 500),
        "mer architecture without losing context. This sentence starts cleanly on page two and cites Eq. 2.5 correctly. Figure 3 illustrates the pipeline.",
        fontsize=11,
    )
    p1.insert_textbox(
        pymupdf.Rect(55, 640, 540, 760),
        "Figure 3. Overview of the proposed pipeline with 4 stages.",
        fontsize=9,
    )
    p2 = doc[2]
    p2.insert_text((55, 60), "References", fontsize=14)
    p2.insert_textbox(
        pymupdf.Rect(55, 90, 540, 600),
        "[1] Smith, J., Brown, K. (2023). Robust learning. Journal of AI, 12(3), 45-60. https://doi.org/10.1000/test123",
        fontsize=9,
    )
    doc.set_toc([[1, "1. Introduction", 1], [1, "References", 3]])
    doc.set_metadata({"title": "Robust Representation Learning", "author": "A. Researcher"})
    data = doc.tobytes()
    doc.close()
    return data


def upload_pdf(client: TestClient, data: bytes, filename: str = "paper.pdf", folder_id: str | None = None):
    form = {}
    if folder_id:
        form["folder_id"] = folder_id
    resp = client.post(
        "/api/documents/upload",
        files={"file": (filename, data, "application/pdf")},
        data=form,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def parse_and_translate_sync(harness: AppHarness, pdf_data: bytes, filename: str = "paper.pdf", folder_id: str | None = None) -> dict:
    """Run parse + full translation deterministically on the TestClient's event loop."""
    import asyncio
    from app.services.pdf_parser import parse_pdf

    client = harness.client
    doc = upload_pdf(client, pdf_data, filename, folder_id)
    did = doc["id"]
    worker = harness.app.state.worker
    db = harness.app.state.db

    async def run_parse_once():
        job = db.query_one("SELECT * FROM parse_jobs WHERE document_id=? AND status='queued'", (did,))
        if job is None:
            return  # Background worker already claimed/completed parsing.
        with db.connect(write=True) as conn:
            conn.execute("UPDATE parse_jobs SET status='running' WHERE id=?", (job["id"],))
            conn.execute("UPDATE documents SET parse_status='parsing' WHERE id=?", (did,))
        pdf_path = harness.app.state.doc_service.pdf_path_for({"file_path": f"{did}.pdf"})
        parsed = await asyncio.to_thread(parse_pdf, pdf_path, Path(filename).stem, True)
        worker._persist_parsed_document(dict(job), parsed)

    async def drain_translation():
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            t = db.query_one(
                "SELECT * FROM translation_tasks WHERE document_id=? AND status IN ('queued','running') ORDER BY created_at ASC LIMIT 1",
                (did,),
            )
            if not t:
                break
            with db.connect(write=True) as conn:
                conn.execute("UPDATE translation_tasks SET status='running', worker_id='test' WHERE id=?", (t["id"],))
            await worker._run_translation_task(t["id"], did)

    client.portal.call(run_parse_once)
    client.portal.call(drain_translation)
    d = client.get(f"/api/documents/{did}").json()
    if d["parse_status"] not in ("ready", "failed"):
        return harness.wait_doc_status(did, {"completed", "failed", "paused"}, timeout=40)
    return d


def pytest_collection_modifyitems(config, items):
    import os
    if os.environ.get("RUN_REAL_MODEL_TESTS") == "1":
        return
    skip_marker = __import__("pytest").mark.skip(reason="real local model tests disabled (set RUN_REAL_MODEL_TESTS=1 to enable)")
    for item in items:
        if "real_model" in item.keywords:
            item.add_marker(skip_marker)
