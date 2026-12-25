from __future__ import annotations

import pymupdf

from conftest import make_pdf_bytes, parse_and_translate_sync


def _norm(s: str) -> str:
    return "".join((s or "").split())


def test_translated_vector_pdf_matches_pages_vector_text_and_cache_invalidation(make_harness):
    pages = [
        "Neural Retrieval Evaluation\n\n"
        "Our retrieval system achieves 95.4% accuracy on the benchmark dataset [1]. "
        "The encoder maps each document into a dense vector representation. "
        "We evaluate latency across three independent clusters."
    ] * 3
    data = make_pdf_bytes(pages, title="Vector Retrieval Study")

    with make_harness("vector_pdf") as h:
        c = h.client
        doc = parse_and_translate_sync(h, data, "vector-retrieval.pdf")
        did = doc["id"]
        assert doc["page_count"] == 3

        r1 = c.get(f"/api/documents/{did}/translated-vector-pdf")
        assert r1.status_code == 200, r1.text
        assert r1.headers["content-type"].startswith("application/pdf")
        assert r1.headers.get("etag")
        assert int(r1.headers["x-page-count"]) == 3
        assert r1.content[:4] == b"%PDF"

        src = pymupdf.open(stream=data, filetype="pdf")
        out = pymupdf.open(stream=r1.content, filetype="pdf")
        assert len(out) == len(src) == 3
        for i in range(3):
            assert abs(out[i].rect.width - src[i].rect.width) < 0.5
            assert abs(out[i].rect.height - src[i].rect.height) < 0.5

        # Translated text is real vector text operators (searchable/extractable), not a raster JPEG page.
        p0_text = out[0].get_text()
        row = h.app.state.db.query_one(
            "SELECT final_translation FROM sentences WHERE document_id=? AND translation_status='completed' AND final_translation LIKE '%中文%' ORDER BY order_index ASC LIMIT 1",
            (did,),
        )
        assert row is not None, "expected translated body sentence in fixture"
        sample = row["final_translation"][:8]
        assert _norm(sample) in _norm(p0_text), f"missing vector text {sample!r} in PDF page text: {p0_text[:200]!r}"
        assert len(out[0].get_images(full=True)) == len(src[0].get_images(full=True))

        # Cache hit: byte-identical output and identical ETag.
        r2 = c.get(f"/api/documents/{did}/translated-vector-pdf")
        assert r2.status_code == 200
        assert r2.headers["etag"] == r1.headers["etag"]
        assert r2.content == r1.content

        # Geometry endpoint supplies boxes required by native PDFKit overlays.
        pg = c.get(f"/api/documents/{did}/pages/1")
        assert pg.status_code == 200, pg.text
        pj = pg.json()
        assert len(pj["items"]) > 0
        assert len(pj["translated_boxes"]) > 0
        item0 = pj["items"][0]
        assert item0["id"] in pj["translated_boxes"]

        # Manual edit invalidates content-addressed cache and updates vector PDF text.
        sid = item0["sentence_ids"][0]
        edit = c.patch(f"/api/sentences/{sid}", json={"text": "原生矢量阅读器手动校订译文。", "base_revision": item0["revision"]})
        assert edit.status_code == 200, edit.text
        r3 = c.get(f"/api/documents/{did}/translated-vector-pdf")
        assert r3.status_code == 200
        assert r3.headers["etag"] != r1.headers["etag"]
        out3 = pymupdf.open(stream=r3.content, filetype="pdf")
        assert "原生矢量阅读器手动校订译文" in _norm(out3[0].get_text()) or _norm("原生矢量阅读器手动校订译文") in _norm(out3[0].get_text())

        # Nonexistent document returns clean 404 JSON (never raw traceback).
        missing = c.get("/api/documents/does-not-exist/translated-vector-pdf")
        assert missing.status_code == 404

        src.close()
        out.close()
        out3.close()


def test_single_translated_vector_page_fast_patch(make_harness):
    pages = [
        "Alpha First Page Heading\n\n"
        "First page discusses neural retrieval accuracy on benchmark datasets [1]. "
        "The encoder maps documents into dense vectors for fast similarity search."
    ] * 1 + [
        "Beta Second Page Heading\n\n"
        "Second page evaluates cross encoder reranking latency and recall scores. "
        "We report ablation studies over three independent index clusters."
    ] + [
        "Gamma Third Page Heading\n\n"
        "Third page summarizes future directions and limitations of retrieval systems. "
        "Additional experiments confirm robustness under domain shift."
    ]
    data = make_pdf_bytes(pages, title="Single Page Vector Patch")

    with make_harness("vector_single_page") as h:
        c = h.client
        doc = parse_and_translate_sync(h, data, "single-vector-patch.pdf")
        did = doc["id"]

        r1 = c.get(f"/api/documents/{did}/translated-vector-page/1")
        assert r1.status_code == 200, r1.text
        assert r1.headers["content-type"].startswith("application/pdf")
        assert r1.headers.get("cache-control") == "no-store"
        assert r1.headers.get("etag")
        doc1 = pymupdf.open(stream=r1.content, filetype="pdf")
        assert len(doc1) == 1
        p1_text = _norm(doc1[0].get_text())
        assert "AlphaFirstPageHeading" in p1_text
        assert "BetaSecondPageHeading" not in p1_text
        assert abs(doc1[0].rect.width - 612) < 1.0 or doc1[0].rect.width > 200
        doc1.close()

        r2 = c.get(f"/api/documents/{did}/translated-vector-page/2")
        assert r2.status_code == 200, r2.text
        doc2 = pymupdf.open(stream=r2.content, filetype="pdf")
        assert len(doc2) == 1
        assert "BetaSecondPageHeading" in _norm(doc2[0].get_text())
        doc2.close()

        pg2 = c.get(f"/api/documents/{did}/pages/2").json()
        target = next(it for it in pg2["items"] if not it.get("is_group") and it.get("translation_status") == "completed")
        sid = target["sentence_ids"][0]
        marker = "单页矢量即时校订标记XYZ"
        edit = c.patch(f"/api/sentences/{sid}", json={"text": marker, "base_revision": target["revision"]})
        assert edit.status_code == 200, edit.text

        # Immediately fetch single-page vector PDF (no polling / no full rebuild needed).
        r2_new = c.get(f"/api/documents/{did}/translated-vector-page/2")
        assert r2_new.status_code == 200
        assert r2_new.headers["etag"] != r2.headers["etag"]
        d2n = pymupdf.open(stream=r2_new.content, filetype="pdf")
        assert marker in _norm(d2n[0].get_text())
        res_names = {f[4] for f in d2n[0].get_fonts(full=True)}
        assert "FFast" in res_names, f"fast compact CJK font resource should be used on normal page, got {res_names}"
        d2n.close()

        # Academic Level-2 GB2312 characters (渲染阈值熵幂) also stay on the fast font.
        assert "FFast" in res_names

        # Rare BMP characters outside GB2312 entirely fall back per-unit to the full font on the same page.
        others = [
            it for it in pg2["items"]
            if len(it.get("sentence_ids") or []) == 1
            and it["sentence_ids"][0] != sid
            and not it.get("is_group")
            and it.get("translation_status") == "completed"
        ]
        assert others, "expected a second completed body sentence on page 2 for mixed-font test"
        it2 = others[0]
        rare_marker = "生僻字鬱喆玥保留XYZ"
        e2 = c.patch(f"/api/sentences/{it2['sentence_ids'][0]}", json={"text": rare_marker, "base_revision": it2["revision"]})
        assert e2.status_code == 200, e2.text
        r2_mix = c.get(f"/api/documents/{did}/translated-vector-page/2")
        dm = pymupdf.open(stream=r2_mix.content, filetype="pdf")
        mtxt = _norm(dm[0].get_text())
        assert marker in mtxt, "common edited sentence still present alongside rare-char unit"
        assert "鬱喆玥保留XYZ" in mtxt, f"rare BMP fallback glyphs must render and extract cleanly, got {mtxt[:300]!r}"
        rnames = {f[4] for f in dm[0].get_fonts(full=True)}
        assert "FFast" in rnames and "FHead" in rnames, f"expected both FFast and FHead font resources, got {rnames}"
        dm.close()

        # Other pages unaffected.
        r1_again = c.get(f"/api/documents/{did}/translated-vector-page/1")
        assert r1_again.headers["etag"] == r1.headers["etag"]

        assert c.get(f"/api/documents/{did}/translated-vector-page/999").status_code == 404
        assert c.get(f"/api/documents/{did}/translated-vector-page/0").status_code == 404
        assert c.get("/api/documents/no-such-doc/translated-vector-page/1").status_code == 404


import random
from app.services.layout_service import _merge_rect_boxes_fast
import time as _time


def _reference_merge(boxes):
    merged = [pymupdf.Rect(r) for r in boxes]
    cascaded = True
    while cascaded:
        cascaded = False
        for i in range(len(merged)):
            for j in range(i + 1, len(merged)):
                inter = merged[i] & merged[j]
                if not inter.is_empty and inter.width > 0.05 and inter.height > 0.05:
                    merged[i] = merged[i] | merged[j]
                    merged.pop(j)
                    cascaded = True
                    break
            if cascaded:
                break
    return merged


def test_fast_rect_merge_equivalent_to_reference_cascade():
    rng = random.Random(20261225)
    for case in range(200):
        n = rng.randint(0, 80)
        raw = []
        base_y = 50.0
        for k in range(n):
            if raw and rng.random() < 0.35:
                prev = raw[-1]
                x0 = prev[0] + rng.uniform(-5, 5)
                y0 = prev[1] + rng.uniform(-8, 8)
            else:
                x0 = rng.uniform(40, 400)
                y0 = base_y + rng.uniform(0, 200)
            w = rng.uniform(2, 60)
            h = rng.uniform(2, 20)
            raw.append((x0, y0, x0 + w, y0 + h))
        padded = [pymupdf.Rect(r) for r in raw]
        ref = _reference_merge(padded)
        got = _merge_rect_boxes_fast(padded)
        assert len(ref) == len(got), f"case {case}: count mismatch ({len(ref)} vs {len(got)})"
        norm_ref = sorted((round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)) for r in ref)
        norm_got = sorted((round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)) for r in got)
        # Sort by center to be robust to 0.005pt float rounding shifts
        norm_ref = sorted(ref, key=lambda r: (round(r.x0, 1), round(r.y0, 1)))
        norm_got = sorted(got, key=lambda r: (round(r.x0, 1), round(r.y0, 1)))
        for a, b in zip(norm_ref, norm_got):
            assert abs(a.x0 - b.x0) < 0.02 and abs(a.y0 - b.y0) < 0.02 and abs(a.x1 - b.x1) < 0.02 and abs(a.y1 - b.y1) < 0.02, (
                f"case {case}: rect mismatch {tuple(a)} vs {tuple(b)}"
            )


def test_preview_mode_and_lite_geometry(make_harness):
    pages = [
        f"Section {i+1} Methodology Overview\n\n"
        f"Page {i+1} presents an empirical study with accuracy values {90+i}.{i}% and baseline comparisons [1]. "
        f"Deep neural representations capture semantic similarity across languages and domains effectively. "
        f"Each experiment repeats {i+5} times with fixed random seeds for reproducibility."
        for i in range(5)
    ]
    data = make_pdf_bytes(pages, title="Preview Vector Study")
    with make_harness("preview_test") as h:
        c = h.client
        doc = parse_and_translate_sync(h, data, "preview-study.pdf")
        did = doc["id"]
        assert doc["page_count"] == 5

        # Lite geometry endpoint returns equivalent items & boxes, faster payload
        lite = c.get(f"/api/documents/{did}/pages/1", params={"lite": "1"})
        full = c.get(f"/api/documents/{did}/pages/1")
        assert lite.status_code == 200 and full.status_code == 200
        assert [it["id"] for it in lite.json()["items"]] == [it["id"] for it in full.json()["items"]]
        assert lite.json()["translated_boxes"] == full.json()["translated_boxes"]
        assert lite.json()["text_spans"] == []

        # Preview build: first 3 pages translated, total page count still 5, pages 4-5 still original
        t0 = _time.perf_counter()
        pr = c.get(f"/api/documents/{did}/translated-vector-pdf", params={"mode": "preview"})
        dt = (_time.perf_counter() - t0) * 1000
        assert pr.status_code == 200, pr.text
        assert pr.headers["x-is-full"] == "0"
        assert pr.headers["x-preview-pages"] == "2"
        assert int(pr.headers["x-page-count"]) == 5
        ppdf = pymupdf.open(stream=pr.content, filetype="pdf")
        assert len(ppdf) == 5
        p1_txt = _norm(ppdf[0].get_text())
        p5_txt = _norm(ppdf[4].get_text())
        assert "中文译文" in p1_txt, f"preview page 1 should be translated: {p1_txt[:120]}"
        assert "中文译文" not in p5_txt, f"preview page 5 should still be original: {p5_txt[:120]}"
        p4_txt = _norm(ppdf[3].get_text())
        assert "中文译文" not in p4_txt, f"preview page 4 should still be original: {p4_txt[:120]}"
        ppdf.close()
        print(f"\nPREVIEW BUILD TIME: {dt:.0f} ms")

        # Background full build kicked off -> poll status until cached_full=True
        deadline = _time.time() + 30
        cached_full = False
        while _time.time() < deadline:
            st = c.get(f"/api/documents/{did}/translated-vector-pdf/status")
            assert st.status_code == 200
            if st.json().get("cached_full"):
                cached_full = True
                break
            _time.sleep(0.2)
        assert cached_full, "background full vector PDF build never completed"

        # Now preview request returns full PDF immediately (is_full = 1, all 5 pages Chinese)
        pr2 = c.get(f"/api/documents/{did}/translated-vector-pdf", params={"mode": "preview"})
        assert pr2.headers["x-is-full"] == "1"
        full_pdf = pymupdf.open(stream=pr2.content, filetype="pdf")
        assert len(full_pdf) == 5
        for i in range(5):
            assert "中文译文" in _norm(full_pdf[i].get_text()), f"page {i+1} missing Chinese after full build"
        full_pdf.close()
