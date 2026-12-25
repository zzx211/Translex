"""Verify a packaged Translex.app (lightweight --bundle-runtime OR full --bundle-models) out of the box.

Automatically detects whether model weights are bundled inside .app:
- Lightweight bundle (embedded Python + deps + backend + llama.cpp, no GGUF inside):
  * models must resolve from the active data directory (seeded in temp dir via symlinks, zero copying)
  * llama-server binary resolves from bundled runtime inside .app (or temp runtime if present)
- Full offline bundle: models resolve from inside .app even with an empty data dir.
Also verifies embedded Python imports, llama-server execution, GUI launch with embedded Python sidecar,
and graceful SIGTERM shutdown of both app and sidecar (zero orphan processes).
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

app = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else (Path(__file__).resolve().parents[1] / "dist" / "Translex.app")
res = app / "Contents" / "Resources"
py_bin = res / "runtime" / "python" / "bin" / "python3"
site_pkgs = res / "runtime" / "site-packages"
backend_dir = res / "backend"

bundled_q8 = res / ".data" / "models" / "Hy-MT3-1.8B-Q8_0.gguf"
has_bundled_models = bundled_q8.is_file()
print(f"Bundle mode detected: {'FULL (models inside .app)' if has_bundled_models else 'LIGHTWEIGHT (models from data dir)'}")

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


def embedded_env(data_dir: Path):
    env = dict(os.environ)
    for k in ("PYTHONSTARTUP", "PYTHONINSPECT", "PYTHONUSERBASE", "VIRTUAL_ENV"):
        env.pop(k, None)
    env["PYTHONHOME"] = str(res / "runtime" / "python")
    env["PYTHONPATH"] = f"{site_pkgs}:{backend_dir}"
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["ACADEMIC_TRANSLATOR_DATA_DIR"] = str(data_dir)
    env["ACADEMIC_TRANSLATOR_POINTER_FILE"] = str(data_dir / "test-pointer.json")
    env["ACADEMIC_TRANSLATOR_WARMUP_MODEL"] = "0"
    env["ACADEMIC_TRANSLATOR_AUTO_WORKER"] = "0"
    return env


tmp_root = Path(tempfile.mkdtemp(prefix="translex-bundle-verify-"))
try:
    # 1. Embedded Python imports standalone
    e1 = embedded_env(tmp_root / "d1")
    code1 = """
import fastapi, uvicorn, pymupdf, httpx, docx, psutil, rapidocr_onnxruntime, PIL
import sys
print("PY_OK", sys.version.split()[0], pymupdf.__version__, fastapi.__version__)
"""
    r1 = subprocess.run([str(py_bin), "-c", code1], env=e1, cwd="/tmp", capture_output=True, text=True, timeout=60)
    print(r1.stdout.strip())
    check(r1.returncode == 0 and "PY_OK" in r1.stdout, "embedded Python 3.12 imports all backend dependencies standalone (no .venv)")

    # 2. Model & binary resolution on fresh data dir (symlinked models for lightweight mode, empty for full)
    test_data = tmp_root / ("empty-data" if has_bundled_models else "models-symlinked-data")
    (test_data / "models" / "ocr").mkdir(parents=True, exist_ok=True)
    real_data_models = Path(os.environ.get("TRANSLEX_DATA_DIR") or (Path.home() / "Library" / "Application Support" / "AcademicTranslator")) / "models"
    if not has_bundled_models:
        for fn in ("Hy-MT3-1.8B-Q8_0.gguf", "Hy-MT3-1.8B-Q4_K_M.gguf"):
            src = real_data_models / fn
            if src.is_file():
                os.symlink(src, test_data / "models" / fn)
        for fn in ("GLM-OCR-Q8_0.gguf", "mmproj-GLM-OCR-Q8_0.gguf"):
            src = real_data_models / "ocr" / fn
            if src.is_file():
                os.symlink(src, test_data / "models" / "ocr" / fn)

    e2 = embedded_env(test_data)
    code2 = f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(backend_dir)!r})
from app.config import AppConfig
from app.db import Database
from app.services.settings_service import SettingsService
from app.services.model_manager import ModelManager
from app.services.ocr_service import GLMOCRService

cfg = AppConfig.from_env()
cfg.paths.ensure()
db = Database(cfg.paths.db_file)
db.init_schema()
st = SettingsService(db)
mm = ModelManager(cfg.paths, db, st)
ocr = GLMOCRService(cfg.paths, mm)

b = mm.find_binary()
m = mm.resolve_existing_model_file("hy-mt3-1.8b-q8")
m4 = mm.resolve_existing_model_file("hy-mt3-1.8b-q4")
of = ocr.resolve_files()
print("BIN", b)
print("MODEL_Q8", m)
print("MODEL_Q4", m4)
print("OCR", of[0] if of else None)

app_root = Path({str(app)!r}).resolve()
assert b is not None, "llama binary not found anywhere"
if {has_bundled_models!r}:
    assert app_root in b.resolve().parents, f"expected bundled binary, got {{b}}"
    assert m is not None and app_root in m.resolve().parents, f"expected bundled Q8 model, got {{m}}"
    assert of is not None and app_root in of[0].resolve().parents, f"expected bundled OCR, got {{of}}"
else:
    assert app_root in b.resolve().parents, f"expected llama binary bundled in .data/runtime inside app, got {{b}}"
    # Models come from active data dir (symlink targets live in real translation_Data/models)
    assert m is not None and "translation_Data/models" in str(m), f"expected Q8 from data dir, got {{m}}"
    assert m4 is not None and "translation_Data/models" in str(m4), f"expected Q4 from data dir, got {{m4}}"
    assert of is not None and "translation_Data/models" in str(of[0]), f"expected OCR from data dir, got {{of}}"
print("RESOLVE_OK")
"""
    r2 = subprocess.run([str(py_bin), "-c", code2], env=e2, cwd="/tmp", capture_output=True, text=True, timeout=60)
    print(r2.stdout.strip())
    if r2.stderr.strip():
        print("stderr tail:", r2.stderr.strip()[-400:])
    check(r2.returncode == 0 and "RESOLVE_OK" in r2.stdout, "model and llama binary resolution matches package mode on fresh data dir")

    # 3. llama-server runs standalone (from bundled .data/runtime or data dir)
    llama_bin = res / ".data" / "runtime" / "llama.cpp" / "llama-server"
    if not llama_bin.is_file():
        llama_bin = Path(os.environ.get("TRANSLEX_DATA_DIR") or (Path.home() / "Library" / "Application Support" / "AcademicTranslator")) / "runtime" / "llama.cpp" / "llama-server"
    r3 = subprocess.run([str(llama_bin), "--version"], env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_root)}, cwd="/tmp", capture_output=True, text=True, timeout=20)
    out3 = (r3.stdout + r3.stderr).strip()
    print("llama-server --version:", out3[:120])
    check(r3.returncode == 0 and len(out3) > 0, "llama-server executes standalone (exit 0)")

    # 4. Full GUI launch with embedded Python sidecar on isolated temp data dir, then SIGTERM clean shutdown
    gui_dir = tmp_root / "gui-data"
    (gui_dir / "models").mkdir(parents=True, exist_ok=True)
    if not has_bundled_models:
        for fn in ("Hy-MT3-1.8B-Q8_0.gguf",):
            src = real_data_models / fn
            if src.is_file():
                os.symlink(src, gui_dir / "models" / fn)

    app_env = dict(os.environ)
    for k in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        app_env.pop(k, None)
    app_env["TRANSLEX_DATA_DIR"] = str(gui_dir)
    app_env["TRANSLEX_WARMUP_MODEL"] = "0"
    app_env["TRANSLEX_AUTO_WORKER"] = "0"

    gui_proc = subprocess.Popen([str(app / "Contents" / "MacOS" / "Translex")], env=app_env, cwd=str(tmp_root))
    sidecar_pid = None
    sidecar_port = None
    try:
        info_path = gui_dir / "instance-info.json"
        deadline = time.time() + 60
        while time.time() < deadline:
            if info_path.is_file():
                try:
                    info = json.loads(info_path.read_text())
                    p = int(info.get("pid") or 0)
                    port = int(info.get("port") or 0)
                    if p > 0 and port > 0:
                        ok = False
                        try:
                            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as hr:
                                ok = json.loads(hr.read().decode()).get("ok") is True
                        except Exception:
                            ok = False
                        if ok:
                            sidecar_pid, sidecar_port = p, port
                            break
                except Exception:
                    pass
            time.sleep(0.3)

        check(sidecar_pid is not None, f"GUI app spawned healthy sidecar (port {sidecar_port})")
        if sidecar_pid:
            cmd = subprocess.check_output(["ps", "-p", str(sidecar_pid), "-o", "command="], text=True).strip()
            print("Sidecar command:", cmd[:160])
            check(str(res / "runtime" / "python") in cmd, "sidecar uses EMBEDDED Python inside .app (not .venv)")
            with urllib.request.urlopen(f"http://127.0.0.1:{sidecar_port}/api/model/status", timeout=10) as mr:
                ms = json.loads(mr.read().decode())
            check(bool(ms.get("model_installed")) and bool(ms.get("binary_installed")), "sidecar reports model and llama binary installed")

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
                    sidecar_gone = True
                    break
                sidecar_gone = False
                time.sleep(0.25)

        check(app_exited, "native app exits cleanly on SIGTERM within 20s")
        check(sidecar_gone, "sidecar also exits cleanly (zero orphan processes)")
    finally:
        if gui_proc.poll() is None:
            gui_proc.kill()
            gui_proc.wait(timeout=5)
        if sidecar_pid:
            try:
                os.kill(sidecar_pid, signal.SIGKILL)
            except Exception:
                pass
finally:
    shutil.rmtree(tmp_root, ignore_errors=True)

print(f"\nBundle Verification: {passed} passed, {failed} failed")
sys.exit(0 if failed == 0 else 1)
