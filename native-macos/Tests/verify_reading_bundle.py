"""Verify lightweight reading bundle works for opening & reading papers with ZERO llama & ZERO model weights.

Uses ONLY Python stdlib. Tests on a brand-new empty temp data dir (no models, no llama runtime anywhere):
1. Bundle contains no llama-server binary, no GGUF weights, and no onnxruntime/cv2 OCR deps.
2. App launches Sidecar from embedded Python and /api/health responds.
3. Sidecar model status confirms model_installed=False and binary_installed=False (proves pure reading env).
4. Upload a real PDF -> backend parses to parse_status='ready' without any model -> document/file/page meta/
   translated-vector preview PDF all readable; backend never crashes and never spawns llama-server.
5. SIGTERM to GUI app -> app and sidecar both exit cleanly (zero orphan processes).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

app = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (Path(__file__).resolve().parents[1] / "dist" / "Translex.app")
res = app / "Contents" / "Resources"

passed = 0
failed = 0


def check(cond: bool, msg: str):
    global passed, failed
    if cond:
        passed += 1
        print("PASS:", msg)
    else:
        failed += 1
        print("FAIL:", msg)


def http_json(base: str, path: str, method: str = "GET", data: bytes | None = None, headers: dict | None = None, timeout: float = 60):
    req = urllib.request.Request(base + path, method=method, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        ct = r.headers.get("Content-Type", "")
        if "application/json" in ct:
            return r.status, r.headers, json.loads(body.decode("utf-8"))
        return r.status, r.headers, body


def upload_pdf(base: str, pdf_bytes: bytes, filename: str = "reading-test.pdf"):
    boundary = "----TranslexLiteBoundary" + uuid.uuid4().hex
    body = bytearray()
    body += f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: application/pdf\r\n\r\n".encode("utf-8")
    body += pdf_bytes
    body += f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        base + "/api/documents/upload",
        method="POST",
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.status, json.loads(r.read().decode("utf-8"))


# Locate real Attention PDF on disk (read-only copy to memory bytes)
data_dir = None
_env_dd = os.environ.get("TRANSLEX_DATA_DIR") or os.environ.get("ACADEMIC_TRANSLATOR_DATA_DIR")
if _env_dd:
    data_dir = Path(_env_dd)
else:
    _ptr = Path(os.environ.get("ACADEMIC_TRANSLATOR_POINTER_FILE") or (Path.home() / ".academic-translator" / "data-location.json"))
    if _ptr.is_file():
        data_dir = Path(json.loads(_ptr.read_text(encoding="utf-8"))["data_dir"])
    else:
        data_dir = Path.home() / "Library" / "Application Support" / "AcademicTranslator"
import sqlite3
tmp_for_db = Path(tempfile.mkdtemp(prefix="db-ro-copy-"))
shutil.copy2(data_dir / "academic_translator.db", tmp_for_db / "db.db")
for suf in ("-wal", "-shm"):
    if Path(str(data_dir / "academic_translator.db") + suf).is_file():
        shutil.copy2(str(data_dir / "academic_translator.db") + suf, tmp_for_db / ("db.db" + suf))
conn = sqlite3.connect(str(tmp_for_db / "db.db"))
conn.row_factory = sqlite3.Row
att = conn.execute("SELECT id, file_path, page_count FROM documents WHERE deleted_at IS NULL AND (title LIKE '%Attention Is All You Need%' OR original_filename LIKE '%1706%') LIMIT 1").fetchone()
conn.close()
shutil.rmtree(tmp_for_db, ignore_errors=True)
pdf_rel = att["file_path"] or f"{att['id']}.pdf"
pdf_path = Path(pdf_rel) if str(pdf_rel).startswith("/") else (data_dir / pdf_rel)
if not pdf_path.is_file():
    pdf_path = data_dir / "pdfs" / f"{att['id']}.pdf"
real_pdf_bytes = pdf_path.read_bytes()
print(f"Loaded real PDF fixture: {pdf_path.name}, {len(real_pdf_bytes)/1e6:.2f} MB, expected pages={att['page_count']}")

# 1. Bundle purity checks
llama_files = list(app.rglob("llama-server"))
gguf_files = list(app.rglob("*.gguf"))
onnx_dirs = list((res / "runtime" / "site-packages").glob("onnxruntime*")) + list((res / "runtime" / "site-packages").glob("cv2*")) + list((res / "runtime" / "site-packages").glob("rapidocr*"))
check(len(llama_files) == 0, "bundle contains ZERO llama-server binaries")
check(len(gguf_files) == 0, "bundle contains ZERO GGUF model weight files")
check(len(onnx_dirs) == 0, "bundle contains ZERO onnxruntime/cv2/rapidocr heavy OCR libraries")
check((res / "backend" / "app" / "assets" / "cjk_fast_base.ttf").is_file(), "bundle embeds compact fast CJK font asset (cjk_fast_base.ttf)")
sp_dir = res / "runtime" / "site-packages"
check((sp_dir / "ctranslate2").is_dir() and (sp_dir / "sentencepiece").is_dir(), "bundle embeds ctranslate2 and sentencepiece Python packages for default NMT")

# 2. Launch on brand-new EMPTY temp data dir
tmp_root = Path(tempfile.mkdtemp(prefix="translex-lite-read-test-"))
gui_dir = tmp_root / "fresh-data"
gui_dir.mkdir(parents=True, exist_ok=True)

env = dict(os.environ)
for k in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
    env.pop(k, None)
env["TRANSLEX_DATA_DIR"] = str(gui_dir)
env["TRANSLEX_WARMUP_MODEL"] = "0"

gui_proc = subprocess.Popen([str(app / "Contents" / "MacOS" / "Translex")], env=env, cwd=str(tmp_root))
sidecar_pid = None
base_url = None
try:
    info_path = gui_dir / "instance-info.json"
    deadline = time.time() + 60
    while time.time() < deadline:
        if info_path.is_file():
            try:
                info = json.loads(info_path.read_text())
                p, port = int(info.get("pid") or 0), int(info.get("port") or 0)
                if p > 0 and port > 0:
                    try:
                        _, _, h = http_json(f"http://127.0.0.1:{port}", "/api/health", timeout=2)
                        if h.get("ok") is True:
                            sidecar_pid, base_url = p, f"http://127.0.0.1:{port}"
                            break
                    except Exception:
                        pass
            except Exception:
                pass
        time.sleep(0.3)

    check(sidecar_pid is not None and base_url is not None, "Sidecar starts and /api/health OK on completely empty data dir")
    if sidecar_pid and base_url:
        cmd = subprocess.check_output(["ps", "-p", str(sidecar_pid), "-o", "command="], text=True).strip()
        check(str(res / "runtime" / "python") in cmd, "Sidecar runs from embedded Python inside lightweight .app (not .venv)")

        _, _, ms = http_json(base_url, "/api/model/status")
        check(ms.get("model_installed") is False and ms.get("binary_installed") is False, "Sidecar model status: model_installed=False, binary_installed=False (zero model & zero llama engine)")

        # Keep reading-only offline test hermetic (no NMT auto-download while testing pure reading without models).
        http_json(base_url, "/api/settings", method="PUT", data=json.dumps({"model": {"nmt_auto_download": False}}).encode("utf-8"), headers={"Content-Type": "application/json"})

        # Upload real PDF and wait for local parser (no model needed for parsing!)
        st, doc = upload_pdf(base_url, real_pdf_bytes, "attention-real.pdf")
        check(st == 201 and doc.get("id"), f"PDF upload accepted (HTTP {st}) on reading-only bundle")
        did = doc["id"]
        parsed_doc = None
        for _ in range(80):
            time.sleep(0.4)
            _, _, d = http_json(base_url, f"/api/documents/{did}")
            if d.get("parse_status") in ("ready", "failed"):
                parsed_doc = d
                break
        check(parsed_doc is not None and parsed_doc.get("parse_status") == "ready" and parsed_doc.get("page_count") == 15, f"PDF parsed to ready with {parsed_doc.get('page_count') if parsed_doc else None} pages WITHOUT model or OCR engine")

        # Original PDF file endpoint for PDFKit reading
        st_f, hdr_f, body_f = http_json(base_url, f"/api/documents/{did}/file")
        check(st_f == 200 and body_f[:4] == b"%PDF" and len(body_f) == len(real_pdf_bytes), f"Original PDF /file endpoint serves full PDF ({len(body_f)} bytes) for PDFKit reading")

        # Page meta (lite) for reading original text & hover geometry
        st_p, _, pg = http_json(base_url, f"/api/documents/{did}/pages/1?lite=1")
        check(st_p == 200 and isinstance(pg.get("items"), list) and len(pg["items"]) > 0 and "translated_boxes" in pg, "Page geometry /pages/1?lite=1 returns sentence items and boxes")

        # Translated vector PDF preview endpoint (layout preview even before translation)
        st_v, hdr_v, body_v = http_json(base_url, f"/api/documents/{did}/translated-vector-pdf?mode=preview", timeout=120)
        check(st_v == 200 and body_v[:4] == b"%PDF" and int(hdr_v.get("X-Page-Count", "0")) == 15, f"Vector layout PDF preview /translated-vector-pdf returns 15-page vector PDF ({len(body_v)//1024} KB)")

        # Verify no llama-server process spawned for this session during reading
        ps_out = subprocess.check_output(["ps", "-axo", "pid=,ppid=,command="], text=True)
        # Only count llama-server processes belonging to OUR test sidecar or test temp dir (never global processes).
        llama_lines = [l for l in ps_out.splitlines() if "llama-server -m" in l and ("grep" not in l) and (f" {sidecar_pid} " in l[:24] or str(gui_dir) in l or str(tmp_root) in l)]
        check(len(llama_lines) == 0, "ZERO llama-server processes spawned by THIS lightweight bundle while reading papers")

    # Graceful SIGTERM exit of both app and sidecar
    gui_proc.terminate()
    app_exited = True
    try:
        gui_proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        app_exited = False
    sidecar_gone = True
    if sidecar_pid:
        for _ in range(40):
            alive = subprocess.run(["/bin/ps", "-p", str(sidecar_pid), "-o", "pid="], capture_output=True, text=True).stdout.strip()
            if not alive:
                break
            sidecar_gone = False
            time.sleep(0.25)
    check(app_exited and sidecar_gone, "App and Sidecar both exit cleanly on SIGTERM (zero orphans)")
finally:
    if gui_proc.poll() is None:
        gui_proc.kill()
        gui_proc.wait(timeout=5)
    if sidecar_pid:
        try:
            os.kill(sidecar_pid, signal.SIGKILL)
        except Exception:
            pass
    shutil.rmtree(tmp_root, ignore_errors=True)

print(f"\nReading-only Lightweight Bundle Verification: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
