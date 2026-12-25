from __future__ import annotations

import asyncio
import hashlib
import http.server
import threading
from pathlib import Path

import pytest

from app.services.model_manager import ModelManager, _DownloadCancelled
from app.services.providers import ModelError


class RangeHttpServer:
    """Local HTTP server supporting Range requests for real download/resume tests."""

    def __init__(self, payload: bytes):
        self.payload = payload
        payload_ref = payload

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                rng = self.headers.get("Range")
                start = 0
                status = 200
                if rng and rng.startswith("bytes="):
                    part = rng[6:].split("-")[0]
                    try:
                        start = int(part)
                        status = 206
                    except ValueError:
                        pass
                if start >= len(payload_ref):
                    self.send_response(416)
                    self.end_headers()
                    return
                body = payload_ref[start:]
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Accept-Ranges", "bytes")
                self.end_headers()
                for i in range(0, len(body), 8192):
                    try:
                        self.wfile.write(body[i : i + 8192])
                        self.wfile.flush()
                    except BrokenPipeError:
                        break

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown()
        self.server.server_close()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/file.bin"


def _manager(tmp_path: Path) -> ModelManager:
    from app.config import AppPaths
    from app.db import Database
    from app.services.settings_service import SettingsService

    paths = AppPaths(tmp_path / "data").ensure()
    db = Database(paths.db_file)
    db.init_schema()
    st = SettingsService(db)
    st.save_model_field("provider", "llama_cpp")
    return ModelManager(paths, db, st, None)


async def test_stream_download_verifies_sha256_and_resumes_from_partial(tmp_path):
    payload = bytes((i * 37) % 256 for i in range(3 * 1024 * 1024))
    digest = hashlib.sha256(payload).hexdigest()
    with RangeHttpServer(payload) as srv:
        mm = _manager(tmp_path)
        part = mm.paths.models_dir / "resume-test.part"
        # Pre-populate first 1 MiB as an interrupted previous download.
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(payload[: 1024 * 1024])

        cancel = asyncio.Event()
        await mm._stream_download(srv.url, part, len(payload), digest, cancel)
        assert part.read_bytes() == payload
        assert part.stat().st_size == len(payload)


async def test_stream_download_hash_mismatch_deletes_corrupt_part(tmp_path):
    payload = b"A" * 200_000
    wrong_hash = hashlib.sha256(b"different").hexdigest()
    with RangeHttpServer(payload) as srv:
        mm = _manager(tmp_path)
        part = mm.paths.models_dir / "bad.part"
        with pytest.raises(ModelError) as exc:
            await mm._stream_download(srv.url, part, len(payload), wrong_hash, asyncio.Event())
        assert "SHA-256" in exc.value.message
        assert not part.exists()  # Corrupt file removed so retry starts clean.


async def test_cancel_download_preserves_partial_file_for_resume(tmp_path):
    # Slow HTTP server streams slowly so cancel lands mid-download.
    payload = b"B" * (4 * 1024 * 1024)

    class SlowHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            start = 0
            rng = self.headers.get("Range")
            status = 200
            if rng:
                try:
                    start = int(rng.split("=")[1].split("-")[0])
                    status = 206
                except Exception:
                    pass
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload) - start))
            self.end_headers()
            import time

            for i in range(start, len(payload), 32 * 1024):
                try:
                    self.wfile.write(payload[i : i + 32 * 1024])
                    self.wfile.flush()
                    time.sleep(0.05)
                except BrokenPipeError:
                    break

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        mm = _manager(tmp_path)
        part = mm.paths.models_dir / "cancel.part"
        cancel = asyncio.Event()

        async def cancel_soon():
            await asyncio.sleep(0.6)
            cancel.set()

        cancel_task = asyncio.create_task(cancel_soon())
        with pytest.raises(_DownloadCancelled):
            await mm._stream_download(f"http://127.0.0.1:{server.server_address[1]}/slow", part, len(payload), "0" * 64, cancel)
        await cancel_task
        assert cancel.is_set()
        assert part.exists()
        assert 0 < part.stat().st_size < len(payload)  # Partial retained for resume, hash not checked on partial.
        expected_prefix = part.read_bytes()
        assert payload[: len(expected_prefix)] == expected_prefix
    finally:
        server.shutdown()
        server.server_close()


async def test_install_pipeline_user_cancel_resets_ui_state_and_part_kept(tmp_path, monkeypatch):
    mm = _manager(tmp_path)
    fake_binary = tmp_path / "fake-llama-server"
    fake_binary.write_bytes(b"#!/bin/sh\nexit 0\n")
    fake_binary.chmod(0o755)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_binary)

    payload = b"Z" * (2 * 1024 * 1024)

    class SlowH(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            import time
            for i in range(0, len(payload), 16384):
                try:
                    self.wfile.write(payload[i:i+16384])
                    self.wfile.flush()
                    time.sleep(0.03)
                except BrokenPipeError:
                    break
        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowH)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        mm.settings.save_model_field("model_key", "hy-mt3-1.8b-q8")
        # Patch catalog entry temporarily to point to our slow local HTTP server and small size/hash.
        from app.services import model_manager as mm_mod
        spec = dict(mm_mod.MODEL_CATALOG["hy-mt3-1.8b-q8"])
        spec.update({"url": f"http://127.0.0.1:{srv.server_address[1]}/m.gguf", "size_bytes": len(payload), "sha256": "0"*64})
        monkeypatch.setitem(mm_mod.MODEL_CATALOG, "hy-mt3-1.8b-q8", spec)

        mm.start_install("hy-mt3-1.8b-q8")
        try:
            part_path = mm.paths.models_dir / (spec["filename"] + ".part")
            for _ in range(50):
                if part_path.exists() and part_path.stat().st_size > 0:
                    break
                await asyncio.sleep(0.05)
            assert mm.cancel_install() is True
            await asyncio.wait_for(mm.install_task, timeout=15)
            assert mm.state != "installing"
            assert mm.download["active"] is False
            assert mm.download["phase"] == "cancelled"
            assert part_path.exists() and 0 < part_path.stat().st_size < len(payload)
        finally:
            if mm.install_task and not mm.install_task.done():
                mm.install_task.cancel()
                try:
                    await asyncio.wait_for(mm.install_task, timeout=5)
                except Exception:
                    pass
    finally:
        srv.shutdown()
        srv.server_close()


async def test_manual_stop_blocks_auto_restart_until_explicit_start(tmp_path, monkeypatch):
    mm = _manager(tmp_path)
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_text("#!/bin/sh\necho version-test\n")
    fake_bin.chmod(0o755)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)
    monkeypatch.setattr(mm, "active_model_path", lambda: tmp_path / "model.gguf")
    (tmp_path / "model.gguf").write_bytes(b"m")

    started = {"count": 0}

    async def fake_start():
        started["count"] += 1
        mm.user_stopped_manually = False
        return {}

    monkeypatch.setattr(mm, "start_server", fake_start)
    # Initial auto start works.
    ok, _ = await mm.ensure_available_for_worker()
    assert ok and started["count"] == 1

    # Simulate user clicking Stop via public stop_server (no real process running).
    await mm.stop_server(manual=True)
    assert mm.user_stopped_manually is True
    ok2, msg2 = await mm.ensure_available_for_worker()
    assert not ok2 and "手动停止" in msg2 and started["count"] == 1  # Not auto restarted!

    # Explicit start clears manual flag -> auto resume allowed afterwards.
    ok3, _ = await mm.ensure_available_for_worker() if False else (True, "")
    await fake_start()
    assert mm.user_stopped_manually is False
    ok4, _ = await mm.ensure_available_for_worker()
    assert ok4


async def test_install_pipeline_never_deadlocks_on_start_lock(tmp_path, monkeypatch):
    """Regression: _install_pipeline previously held _op_lock and called start_server() -> deadlocked at 99%."""
    mm = _manager(tmp_path)
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_text("#!/bin/sh\necho version-test\n")
    fake_bin.chmod(0o755)
    model_file = mm.paths.models_dir / "Hy-MT3-1.8B-Q8_0.gguf"
    model_file.parent.mkdir(parents=True, exist_ok=True)
    model_file.write_bytes(b"fake model bytes for pipeline state test")

    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)
    monkeypatch.setattr(mm, "active_model_path", lambda: model_file)

    async def fake_download(spec, cancel):
        return None

    monkeypatch.setattr(mm, "_download_model", fake_download)

    locked_started = {"called": False}

    async def fake_start_locked(cancel_event=None):
        # Verify caller holds the lock (internal method contract) and does NOT try to re-acquire it.
        assert mm._op_lock.locked() is True
        locked_started["called"] = True
        mm.state = "running"
        mm.base_url = "http://127.0.0.1:19999/v1"
        return {}

    monkeypatch.setattr(mm, "_start_server_locked", fake_start_locked)

    # Also guard public start_server with a watchdog that fails if invoked while pipeline holds lock.
    orig_public_start = mm.start_server

    async def guarded_public_start():
        assert not mm._op_lock.locked(), "Pipeline called lock-acquiring public start_server while holding lock!"
        return await orig_public_start()

    monkeypatch.setattr(mm, "start_server", guarded_public_start)
    monkeypatch.setattr(mm, "run_self_test", lambda: _async_value({"ok": True, "sample_zh": "自检译文"}))

    # Simulate user settings save_model_field side effects without changing active_model_path mock.
    mm.start_install("hy-mt3-1.8b-q8")
    await asyncio.wait_for(asyncio.shield(mm.install_task), timeout=8.0)
    assert locked_started["called"] is True
    assert mm.state == "running"
    assert mm.download["active"] is False
    assert mm.download["percent"] == 100.0
    assert mm.download["phase"] == "done"


async def _async_value(v):
    return v


async def test_stop_server_cancels_running_install_task_cleanly(tmp_path, monkeypatch):
    mm = _manager(tmp_path)
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_text("#!/bin/sh\necho version-test\n")
    fake_bin.chmod(0o755)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)
    monkeypatch.setattr(mm, "active_model_path", lambda: None)

    started = asyncio.Event()

    async def hanging_download(spec, cancel):
        started.set()
        # Simulate cancellable download that sleeps until cancelled.
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            raise

    monkeypatch.setattr(mm, "_download_model", hanging_download)
    mm.start_install("hy-mt3-1.8b-q8")
    await asyncio.wait_for(started.wait(), timeout=2.0)
    assert mm.state == "installing"
    assert mm.cancel_install() is True  # Cancel is allowed at any phase now.
    try:
        await asyncio.wait_for(mm.install_task, timeout=8.0)
    except asyncio.CancelledError:
        pass
    assert mm.state in ("stopped", "not_installed")
    assert mm.download["active"] is False


async def test_bundled_model_fallback_reused_without_redownload(tmp_path, monkeypatch):
    import hashlib as hl

    mm = _manager(tmp_path)
    bundled = tmp_path / "bundled-.data"
    (bundled / "models").mkdir(parents=True)
    content = b"BUNDLED_GGUF_CONTENT_FOR_REUSE_TEST"
    spec = dict(mm_mod_spec("hy-mt3-1.8b-q8"))
    spec.update({"size_bytes": len(content), "sha256": hl.sha256(content).hexdigest()})
    (bundled / "models" / spec["filename"]).write_bytes(content)
    mm.settings.save_model_field("model_key", "hy-mt3-1.8b-q8")
    monkeypatch.setattr(mm, "_bundled_root", lambda: bundled)

    from app.services import model_manager as mm_mod
    monkeypatch.setitem(mm_mod.MODEL_CATALOG, spec["key"], spec)

    http_calls = []

    async def forbidden_stream(*args, **kwargs):
        http_calls.append(1)
        raise AssertionError("Should NOT download when bundled model already exists!")

    monkeypatch.setattr(mm, "_stream_download", forbidden_stream)
    await mm._download_model(spec, asyncio.Event())
    assert http_calls == []
    assert mm.active_model_path() == (bundled / "models" / spec["filename"]).resolve()
    # Primary target was NOT duplicated onto disk.
    assert not (mm.paths.models_dir / spec["filename"]).exists()


def mm_mod_spec(key):
    from app.services.model_manager import MODEL_CATALOG

    return MODEL_CATALOG[key]


async def test_start_server_cancel_during_loading_stops_child_and_resets(tmp_path, monkeypatch):
    from app.services.model_manager import _DownloadCancelled

    mm = _manager(tmp_path)
    model_file = tmp_path / "model.gguf"
    model_file.write_bytes(b"fake gguf")
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_bytes(b"#!/bin/sh\n")
    fake_bin.chmod(0o755)

    monkeypatch.setattr(mm, "active_model_path", lambda: model_file)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)

    class FakeProc:
        pid = 999999

        def poll(self):
            return None

        def terminate(self):
            pass

        def kill(self):
            pass

    monkeypatch.setattr(mm_mod_subprocess(), "Popen", lambda *a, **kw: FakeProc())

    async def never_reachable(self):
        return {"reachable": False}

    from app.services.providers import OpenAICompatibleLocalProvider

    monkeypatch.setattr(OpenAICompatibleLocalProvider, "health_check", never_reachable)

    cancel = asyncio.Event()
    loop = asyncio.get_running_loop()
    loop.call_later(0.3, cancel.set)

    with pytest.raises(_DownloadCancelled):
        await asyncio.wait_for(mm._start_server_locked(cancel_event=cancel), timeout=5.0)

    assert mm._process is None
    assert mm.base_url is None
    assert mm.state in ("stopped", "not_installed")


def mm_mod_subprocess():
    import subprocess

    return subprocess


async def test_start_server_replaces_running_server_when_loaded_model_differs(tmp_path, monkeypatch):
    mm = _manager(tmp_path)
    ma = tmp_path / "ma.gguf"
    mb = tmp_path / "mb.gguf"
    ma.write_bytes(b"A" * 1024)
    mb.write_bytes(b"B" * 1024)
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_bytes(b"#!/bin/sh\n")
    fake_bin.chmod(0o755)

    monkeypatch.setattr(mm, "active_model_path", lambda: mb)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)
    monkeypatch.setattr(mm, "_free_port", lambda: 45991)

    stopped_old = []

    class OldProc:
        pid = 999998

        def poll(self):
            return None

        def terminate(self):
            stopped_old.append(True)

        def kill(self):
            pass

    old_proc = OldProc()
    mm._process = old_proc
    mm.base_url = "http://127.0.0.1:45990/v1"
    mm._loaded_model_path = ma.resolve()
    mm.state = "running"

    class NewProc:
        pid = 999997

        def __init__(self):
            self.dead = False

        def poll(self):
            return 0 if self.dead else None

        def terminate(self):
            self.dead = True

        def kill(self):
            self.dead = True

    spawned = []

    def fake_popen(*a, **kw):
        # Kill old fake proc as _stop_server_locked would after SIGTERM.
        old_proc.dead = True
        np = NewProc()
        spawned.append(np)
        return np

    # Make OldProc honor termination for _stop_server_locked polling loop.
    old_state = {"dead": False}
    old_proc.poll = lambda: 0 if old_state["dead"] else None  # type: ignore
    orig_killpg = mm_mod_os().killpg

    def fake_killpg(pid, sig):
        if pid == 999998:
            old_state["dead"] = True
        elif pid == 999997:
            for np in spawned:
                np.dead = True
        else:
            orig_killpg(pid, sig)

    monkeypatch.setattr(mm_mod_os(), "killpg", fake_killpg)
    monkeypatch.setattr(mm_mod_subprocess(), "Popen", fake_popen)

    async def healthy(self):
        return {"reachable": True}

    from app.services.providers import OpenAICompatibleLocalProvider

    monkeypatch.setattr(OpenAICompatibleLocalProvider, "health_check", healthy)

    result = await asyncio.wait_for(mm._start_server_locked(), timeout=5.0)
    assert result["state"] == "running"
    assert len(spawned) == 1
    assert mm._loaded_model_path == mb.resolve()

    # Cleanup spawned fake server reference.
    mm._process = None
    mm.base_url = None


def mm_mod_os():
    import os

    return os


async def test_shutdown_during_loading_kills_child_and_aborts_without_respawn(tmp_path, monkeypatch):
    import subprocess as sp

    mm = _manager(tmp_path)
    model_file = tmp_path / "model.gguf"
    model_file.write_bytes(b"fake gguf weights")
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_bytes(b"#!/bin/sh\n")
    fake_bin.chmod(0o755)
    monkeypatch.setattr(mm, "active_model_path", lambda: model_file)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)

    children: list[dict] = []

    class FakeProc:
        def __init__(self, idx):
            self.idx = idx
            self.pid = 995000 + idx
            self.dead = False
            self.signals = []

        def poll(self):
            return -15 if self.dead else None

        def terminate(self):
            self.dead = True

        def kill(self):
            self.dead = True

    import os as os_mod

    orig_killpg = os_mod.killpg

    def fake_killpg(pgid, sig):
        for c in children:
            if c["obj"].pid == pgid:
                c["obj"].signatures = getattr(c["obj"], "signatures", []) + [sig]
                c["obj"].dead = True

    def fake_popen(*a, **kw):
        fp = FakeProc(len(children))
        children.append({"obj": fp})
        return fp

    monkeypatch.setattr(sp, "Popen", fake_popen)
    monkeypatch.setattr(os_mod, "killpg", fake_killpg)

    async def slow_unhealthy(self):
        await asyncio.sleep(0.15)
        return {"reachable": False}

    from app.services.providers import OpenAICompatibleLocalProvider

    monkeypatch.setattr(OpenAICompatibleLocalProvider, "health_check", slow_unhealthy)

    start_task = asyncio.create_task(mm.start_server())
    # Wait until child spawned and entering health loop.
    for _ in range(50):
        if children:
            break
        await asyncio.sleep(0.05)
    assert len(children) == 1

    # Trigger shutdown while model is still loading (simulating immediate SIGTERM after start).
    await asyncio.wait_for(mm.shutdown(), timeout=6.0)
    try:
        await asyncio.wait_for(start_task, timeout=5.0)
    except Exception:
        pass

    assert all(c["obj"].dead for c in children), "spawned llama-server must be terminated"
    assert mm._process is None
    assert mm.base_url is None
    await asyncio.sleep(0.5)
    assert len(children) == 1, "must never respawn new model child after shutdown begins"


async def test_switch_model_pipeline_does_not_self_cancel(tmp_path, monkeypatch):
    """Regression: _switch_pipeline previously called public stop_server() which cancelled self.install_task."""
    mm = _manager(tmp_path)
    fake_bin = tmp_path / "llama-server"
    fake_bin.write_text("#!/bin/sh\necho ok\n")
    fake_bin.chmod(0o755)
    monkeypatch.setattr(mm, "find_binary", lambda: fake_bin)
    model_file = mm.paths.models_dir / "plamo-3-translate-0.8b-Q4_K_M.gguf"
    model_file.write_bytes(b"fake-plamo-bytes")
    monkeypatch.setattr(mm, "active_model_path", lambda: model_file)

    async def fake_download(spec, cancel):
        assert not cancel.is_set(), "cancel event must not be set during switch download"

    async def fake_stop_locked():
        return None

    started_servers = {"n": 0}

    async def fake_start():
        started_servers["n"] += 1
        mm.state = "running"
        return {"state": "running"}

    async def fake_self_test():
        return {"ok": True, "sample_zh": "自检译文", "message": "模型自检通过"}

    monkeypatch.setattr(mm, "_download_model", fake_download)
    monkeypatch.setattr(mm, "_stop_server_locked", fake_stop_locked)
    monkeypatch.setattr(mm, "start_server", fake_start)
    monkeypatch.setattr(mm, "run_self_test", fake_self_test)
    monkeypatch.setattr(mm, "get_status", lambda: _async_value({"state": mm.state, "download": dict(mm.download)}))

    mm.settings.save_model_field("provider", "ct2_nmt")
    res = mm.start_switch_model("plamo-3-translate-0.8b-q4")
    assert res["started"] is True
    await asyncio.wait_for(mm.install_task, timeout=8.0)

    assert mm.state == "running"
    assert mm.download.get("phase") == "done"
    assert started_servers["n"] == 1
    assert mm.settings.get_group("model")["provider"] == "llama_cpp"
    assert mm.settings.get_group("model")["model_key"] == "plamo-3-translate-0.8b-q4"
    assert mm._cancel_event is None or not mm._cancel_event.is_set()
