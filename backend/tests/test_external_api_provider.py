from __future__ import annotations

import asyncio
import json
import re
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import AsyncMock, patch

import pytest

from conftest import extract_batch_payload
from app.services.providers import ModelError, OpenAICompatibleLocalProvider, validate_remote_http_url


class _FakeThirdPartyHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, code: int, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/v1/models":
            self._send_json(404, {"error": "not found"})
            return
        if self.headers.get("Authorization") != f"Bearer {self.server.expected_key}":
            self._send_json(401, {"error": "unauthorized"})
            return
        self.server.model_requests.append(self.headers.get("Authorization"))
        self._send_json(200, {
            "object": "list",
            "data": [
                {"id": "Hy-MT3-7B-Q4_K_M", "object": "model", "loaded": True},
                {"id": "Other-Model", "object": "model", "loaded": False},
            ],
        })

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            self._send_json(404, {"error": "not found"})
            return
        if self.headers.get("Authorization") != f"Bearer {self.server.expected_key}":
            self._send_json(401, {"error": "unauthorized"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        self.server.chat_payloads.append(payload)
        messages = payload.get("messages", [])
        content_str = json.dumps({"translations": []}, ensure_ascii=False)
        try:
            batch = extract_batch_payload(messages)
            out = []
            for t in batch.get("translations", []):
                src = t["text"]
                tokens = re.findall(r"__AC\d+__", src)
                text = "第三方模型译文：准确率提升 12.5%，DOI 10.1000/xyz123 " + (" ".join(tokens) + "。" if tokens else "")
                out.append({"id": t["id"], "text": text})
            content_str = json.dumps({"translations": out}, ensure_ascii=False)
        except Exception:
            content_str = "第三方模型译文：准确率提升 12.5%，DOI 10.1000/xyz123。"
        self._send_json(200, {
            "id": "chatcmpl-fake",
            "object": "chat.completion",
            "created": 1700000000,
            "model": payload.get("model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content_str}, "finish_reason": "stop"}],
        })


@pytest.fixture
def fake_third_party_server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _FakeThirdPartyHandler)
    srv.expected_key = "test-ext-key-9876"
    srv.model_requests = []
    srv.chat_payloads = []
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}/v1", srv
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)


def test_remote_url_validation_and_local_loopback_guard_kept():
    # Use RFC 5737 documentation IP (192.0.2.10) so tests never point at a real LAN host.
    assert validate_remote_http_url("http://192.0.2.10:8888/v1/") == "http://192.0.2.10:8888/v1"
    assert validate_remote_http_url("https://api.example.com/v1") == "https://api.example.com/v1"
    with pytest.raises(ModelError):
        validate_remote_http_url("ftp://192.0.2.10/v1")
    with pytest.raises(ModelError):
        validate_remote_http_url("not a url")

    # Local provider keeps strict loopback-only protection by default.
    with pytest.raises(ModelError):
        OpenAICompatibleLocalProvider("http://192.0.2.10:8888/v1")
    # Explicit external provider allows LAN/remote http(s) URLs.
    p = OpenAICompatibleLocalProvider("http://192.0.2.10:8888/v1", model="Hy-MT3-7B-Q4_K_M", allow_remote=True)
    assert p.base_url == "http://192.0.2.10:8888/v1"


def test_settings_key_masking_validation_and_clear(make_harness, fake_third_party_server):
    url, _srv = fake_third_party_server
    with make_harness("ext-secret") as h:
        c = h.client
        r = c.put("/api/settings", json={
            "model": {
                "provider": "external_api",
                "external_base_url": url,
                "external_model": "Hy-MT3-7B-Q4_K_M",
                "external_api_key": "test-ext-key-9876",
            }
        })
        assert r.status_code == 200, r.text
        pub = r.json()["settings"]["model"]
        assert pub["external_api_key"] == ""  # plaintext never returned to browser
        assert pub["external_api_key_set"] is True
        # Stored full key server-side for outbound calls.
        assert h.app.state.settings.get_group("model")["external_api_key"] == "test-ext-key-9876"

        # Re-saving other fields without key keeps existing key.
        c.put("/api/settings", json={"model": {"external_model": "Hy-MT3-7B-Q4_K_M"}})
        assert h.app.state.settings.get_group("model")["external_api_key"] == "test-ext-key-9876"

        # Invalid URL rejected cleanly.
        bad = c.put("/api/settings", json={"model": {"external_base_url": "ftp://bad"}})
        assert bad.status_code == 400
        bad_p = c.put("/api/settings", json={"model": {"provider": "not_a_provider"}})
        assert bad_p.status_code == 400

        # Probe endpoint works and never leaks plaintext key.
        pr = c.post("/api/model/external-probe", json={})
        assert pr.status_code == 200 and pr.json()["ok"] is True, pr.text
        assert "test-ext-key-9876" not in pr.text
        assert "Hy-MT3-7B-Q4_K_M" in pr.json()["models"]

        # Clear key explicitly.
        rc = c.put("/api/settings", json={"model": {"external_api_key_clear": True}})
        assert rc.json()["settings"]["model"]["external_api_key_set"] is False
        assert h.app.state.settings.get_group("model")["external_api_key"] == ""


def test_switching_to_external_stops_local_process_and_translates(make_harness, fake_third_party_server):
    url, srv = fake_third_party_server
    with make_harness("ext-stop-local", auto_start_worker=False) as h:
        c = h.client
        mm = h.app.state.model_manager
        mm.provider_override = None

        # Simulate a live local llama-server OS child process.
        sleep_proc = subprocess.Popen(["sleep", "30"])
        mm._process = sleep_proc
        mm.base_url = "http://127.0.0.1:59991/v1"
        mm.state = "running"

        try:
            with patch.object(mm, "_start_server_locked", new=AsyncMock(side_effect=AssertionError("local llama must NOT start in external mode"))):
                r = c.put("/api/settings", json={
                    "model": {
                        "provider": "external_api",
                        "external_base_url": url,
                        "external_model": "Hy-MT3-7B-Q4_K_M",
                        "external_api_key": "test-ext-key-9876",
                    }
                })
                assert r.status_code == 200, r.text
                # Local process was terminated by PUT /settings immediately.
                sleep_proc.wait(timeout=5)
                assert sleep_proc.poll() is not None
                assert mm._process is None

                async def _checks():
                    # ensure_available_for_worker must stay True via external and never start local llama.
                    ok, msg = await mm.ensure_available_for_worker()
                    assert ok, msg
                    assert mm.user_stopped_manually is False
                    assert mm.active_prompt_profile() == "hy_mt3"

                    # get_status reflects external running & local process not owned/running.
                    st = await mm.get_status(check_external=True)
                    assert st["provider"] == "external_api"
                    assert st["state"] == "running"
                    assert st["server_running"] is True
                    assert st["owns_process"] is False
                    assert st["ready_for_translation"] is True
                    assert st["external_api"]["model"] == "Hy-MT3-7B-Q4_K_M"

                    # Real batch translation via engine using model_manager's active provider.
                    from app.services.translator import BatchItem, TranslationEngine
                    eng = TranslationEngine(mm.get_translation_provider(), prompt_profile=mm.active_prompt_profile())
                    outs, failures = await eng.translate_batch(
                        [BatchItem("t1", "The model improves accuracy by 12.5%.", "paragraph")],
                        provider_settings={"temperature": 0.3, "top_p": 0.6, "top_k": 20},
                    )
                    assert failures == {}, failures
                    assert len(outs) == 1 and "12.5" in outs[0].translation

                    # Full self-test via ModelManager passes on third-party provider.
                    sr = await mm.run_self_test()
                    assert sr["ok"] is True, sr

                    # start_server() in external mode must not spawn local llama either.
                    st2 = await mm.start_server()
                    assert st2["provider"] == "external_api" and st2["owns_process"] is False

                asyncio.run(_checks())

            assert len(srv.chat_payloads) >= 2
            assert all(p.get("model") == "Hy-MT3-7B-Q4_K_M" for p in srv.chat_payloads)

            # Switching back to built-in llama_cpp re-enables local auto-start flag.
            rb = c.put("/api/settings", json={"model": {"provider": "llama_cpp"}})
            assert rb.status_code == 200
            assert mm.user_stopped_manually is False
            assert h.app.state.settings.get_group("model")["provider"] == "llama_cpp"
        finally:
            if sleep_proc.poll() is None:
                sleep_proc.kill()
                sleep_proc.wait(timeout=5)
