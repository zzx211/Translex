"""Local GLM-OCR service running official ggml-org GGUF on its own llama-server process.

GLM-OCR does text recognition on image crops (prompt `Text Recognition:`); text boxes inside
raster figures are located by RapidOCR's lightweight ONNX detector in the caller.

The OCR server loads lazily only when a figure actually needs OCR recognition, never shares
the translation model's KV slots, and automatically unloads after an idle period to keep RAM free.
Model files live in `{models_dir}/ocr/` or bundled `.data/models/ocr/` and are reused in place.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import platform
import secrets
import shutil
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx

from ..config import PROJECT_ROOT
from ..utils import AppError
from .download_sources import hf_file_urls

logger = logging.getLogger(__name__)

GLM_OCR_RELEASE = "ggml-org/GLM-OCR-GGUF"
GLM_OCR_FILES: list[dict[str, Any]] = [
    {
        "key": "model",
        "filename": "GLM-OCR-Q8_0.gguf",
        "url": "https://huggingface.co/ggml-org/GLM-OCR-GGUF/resolve/main/GLM-OCR-Q8_0.gguf",
        "urls": hf_file_urls("ggml-org/GLM-OCR-GGUF", "GLM-OCR-Q8_0.gguf", ms_repo="ggml-org/GLM-OCR-GGUF"),
        "size_bytes": 950433408,
        "sha256": "45bc244a6446aff850521dc41f18bc8d7105ad5f0c2c8c28af04e7cc4f4d50b1",
    },
    {
        "key": "mmproj",
        "filename": "mmproj-GLM-OCR-Q8_0.gguf",
        "url": "https://huggingface.co/ggml-org/GLM-OCR-GGUF/resolve/main/mmproj-GLM-OCR-Q8_0.gguf",
        "urls": hf_file_urls("ggml-org/GLM-OCR-GGUF", "mmproj-GLM-OCR-Q8_0.gguf", ms_repo="ggml-org/GLM-OCR-GGUF"),
        "size_bytes": 484403648,
        "sha256": "9c4b58e33e316ed142eb5dcb41abec3844d3e6e5dc361ffb782c3fa9d175141f",
    },
]


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class OCRDownloadCancelled(Exception):
    pass


class GLMOCRService:
    def __init__(self, paths, model_manager, broker=None, idle_unload_seconds: float = 180.0):
        self.paths = paths
        self.model_manager = model_manager
        self.broker = broker
        self.idle_unload_seconds = float(idle_unload_seconds)

        self._process: subprocess.Popen | None = None
        self._log_file = None
        self._api_key: str | None = None
        self.base_url: str | None = None
        self.port: int | None = None
        self.state = "stopped"  # not_installed | stopped | starting | running | downloading | error
        self.last_error: str | None = None
        self.download: dict[str, Any] = {"active": False, "percent": 0.0, "filename": "", "downloaded_bytes": 0, "total_bytes": 0}
        self._download_task: asyncio.Task | None = None
        self._cancel_event = asyncio.Event()

        self._op_lock = asyncio.Lock()
        self._client: httpx.AsyncClient | None = None
        self._last_used = 0.0
        self._idle_task: asyncio.Task | None = None
        self._shutting_down = False
        self._broker_emit_lock = False

    def rebind_paths(self, new_paths) -> None:
        self.paths = new_paths

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    def ocr_cache_dirs(self) -> list[Path]:
        return [
            self.paths.models_dir / "ocr",
            PROJECT_ROOT / ".data" / "models" / "ocr",
        ]

    def resolve_files(self) -> tuple[Path, Path] | None:
        for d in self.ocr_cache_dirs():
            g = d / GLM_OCR_FILES[0]["filename"]
            m = d / GLM_OCR_FILES[1]["filename"]
            try:
                if g.is_file() and m.is_file() and g.stat().st_size == GLM_OCR_FILES[0]["size_bytes"] and m.stat().st_size == GLM_OCR_FILES[1]["size_bytes"]:
                    return g.resolve(), m.resolve()
            except OSError:
                continue
        return None

    def status(self) -> dict[str, Any]:
        from ..config import supports_local_llama
        if not supports_local_llama():
            return {
                "engine": "GLM-OCR",
                "model_name": "GLM-OCR Q8_0（本地视觉识别）",
                "supported": False,
                "state": "unsupported",
                "installed": False,
                "running": False,
                "model_path": None,
                "mmproj_path": None,
                "last_error": None,
                "download": {"active": False, "percent": 0.0, "filename": "", "downloaded_bytes": 0, "total_bytes": 0},
            }
        files = self.resolve_files()
        running = self._process is not None and self._process.poll() is None and self.base_url is not None
        if self.download["active"]:
            st = "downloading"
        elif self.state == "error":
            st = "error"
        elif running:
            st = "running"
        elif files:
            st = "ready" if self.state == "stopped" else self.state
        else:
            st = "not_installed"
        return {
            "engine": "GLM-OCR",
            "model_name": "GLM-OCR Q8_0（本地视觉识别）",
            "supported": True,
            "state": st,
            "installed": files is not None,
            "running": running,
            "model_path": str(files[0]) if files else None,
            "mmproj_path": str(files[1]) if files else None,
            "last_error": self.last_error,
            "download": dict(self.download),
        }

    async def ensure_downloaded(self) -> None:
        """Download missing GGUF/mmproj with Range resume + official SHA-256 verification."""
        from ..config import supports_local_llama
        if not supports_local_llama():
            raise AppError(400, "当前 Intel 精简版未启用此扩展组件。", "LLAMA_NOT_SUPPORTED")
        if self.resolve_files() is not None:
            return
        if self._download_task is not None and not self._download_task.done():
            await asyncio.shield(self._download_task)
            if self.resolve_files() is not None:
                return
            raise AppError(503, "GLM-OCR 模型下载未完成，请稍后重试。", "OCR_DOWNLOAD_INCOMPLETE")

        self._cancel_event = asyncio.Event()

        async def job():
            target_dir = self.paths.models_dir / "ocr"
            target_dir.mkdir(parents=True, exist_ok=True)
            total_all = sum(f["size_bytes"] for f in GLM_OCR_FILES)
            base_done = 0
            self.download.update({"active": True, "percent": 0.0, "filename": "", "downloaded_bytes": 0, "total_bytes": total_all})
            try:
                for spec in GLM_OCR_FILES:
                    target = target_dir / spec["filename"]
                    part = target.with_suffix(target.suffix + ".part")
                    if target.is_file() and target.stat().st_size == spec["size_bytes"]:
                        if await self._sha256(target) == spec["sha256"]:
                            base_done += spec["size_bytes"]
                            continue
                    free = shutil.disk_usage(str(target_dir)).free
                    if free < spec["size_bytes"] * 1.2 + 300 * 1024 * 1024:
                        raise AppError(507, "磁盘可用空间不足，无法下载 GLM-OCR 模型（约需 2 GB 临时空间）。", "DISK_FULL")
                    await self._download_one(spec, target, part, base_done, total_all)
                    base_done += spec["size_bytes"]
                if not self.resolve_files():
                    raise AppError(500, "GLM-OCR 模型文件校验失败。", "OCR_VERIFY_FAILED")
            finally:
                self.download["active"] = False

        self._download_task = asyncio.create_task(job(), name="glm-ocr-download")
        try:
            await asyncio.shield(self._download_task)
        except Exception as exc:
            self.last_error = str(exc)
            raise

    async def _sha256(self, path: Path) -> str:
        def _calc():
            h = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
                    h.update(chunk)
            return h.hexdigest()

        return await asyncio.to_thread(_calc)

    async def _download_one(self, spec: dict[str, Any], target: Path, part: Path, base_done: int, total_all: int) -> None:
        """Download with domestic-mirror-first failover (ModelScope -> hf-mirror -> HF official), resume + SHA-256."""
        expected = int(spec["size_bytes"])
        urls = list(spec.get("urls") or [spec["url"]])
        timeout = httpx.Timeout(connect=12.0, read=45.0, write=30.0, pool=15.0)
        last_err: Exception | None = None

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            for url in urls:
                if self._cancel_event.is_set() or self._shutting_down:
                    raise OCRDownloadCancelled()
                try:
                    pos = part.stat().st_size if part.exists() else 0
                    headers = {"Range": f"bytes={pos}-"} if pos > 0 else {}
                    mode = "ab" if pos > 0 else "wb"
                    async with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code == 416 and pos == expected:
                            pass  # Already complete on disk; verify hash below.
                        else:
                            if resp.status_code not in (200, 206):
                                raise AppError(503, f"下载组件失败（HTTP {resp.status_code}）。", "OCR_DOWNLOAD_HTTP_ERROR")
                            if resp.status_code == 200 and pos > 0:
                                pos = 0
                                mode = "wb"
                            self.download["filename"] = spec["filename"]
                            with open(part, mode) as f:
                                async for chunk in resp.aiter_bytes(64 * 1024):
                                    if self._cancel_event.is_set() or self._shutting_down:
                                        raise OCRDownloadCancelled()
                                    f.write(chunk)
                                    pos += len(chunk)
                                    done = base_done + min(pos, expected)
                                    self.download["downloaded_bytes"] = done
                                    self.download["percent"] = round(min(99.9, done / max(1, total_all) * 100), 1)
                                f.flush()
                                os.fsync(f.fileno())

                    if part.stat().st_size != expected:
                        raise AppError(503, f"{spec['filename']} 下载不完整，将切换镜像续传。", "OCR_DOWNLOAD_PARTIAL")
                    digest = await self._sha256(part)
                    if digest != spec["sha256"]:
                        part.unlink(missing_ok=True)
                        last_err = AppError(500, f"{spec['filename']} 的 SHA-256 校验不通过，已删除损坏文件并切换镜像。", "OCR_SHA_MISMATCH")
                        continue
                    os.replace(part, target)
                    return
                except OCRDownloadCancelled:
                    raise
                except Exception as exc:
                    last_err = exc
                    continue
        raise last_err or AppError(503, f"{spec['filename']} 下载失败（所有镜像源均不可用）。", "OCR_DOWNLOAD_HTTP_ERROR")

    def cancel_download(self) -> bool:
        if self.download["active"]:
            self._cancel_event.set()
            return True
        return False

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(connect=5.0, read=90.0, write=30.0, pool=15.0))
        return self._client

    async def start_server(self) -> None:
        async with self._op_lock:
            if self._process is not None and self._process.poll() is None and self.base_url:
                h = await self.health_check()
                if h.get("reachable"):
                    self.state = "running"
                    return
            await self._stop_server_internal()
            if self._shutting_down:
                raise AppError(503, "应用正在关闭，无法启动 GLM-OCR。", "APP_SHUTTING_DOWN")

            files = self.resolve_files()
            if files is None:
                await self.ensure_downloaded()
                files = self.resolve_files()
            assert files is not None
            binary = self.model_manager.find_binary()
            if not binary:
                raise AppError(503, "未找到 llama-server 推理引擎。", "BINARY_MISSING")

            port = _free_port()
            api_key = secrets.token_urlsafe(32)
            log_path = self.paths.logs_dir / "glm-ocr-server.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(log_path, "ab", buffering=0)
            self._api_key = api_key
            cmd = [
                str(binary),
                "-m", str(files[0]),
                "--mmproj", str(files[1]),
                "--host", "127.0.0.1",
                "--port", str(port),
                "-c", "8192",
                "-np", "1",
                "-b", "512",
                "-ub", "256",
                "--flash-attn", "off",
                "-fit", "off",
                "--api-key", api_key,
                "--no-webui",
            ]
            if platform.machine() in ("arm64", "aarch64"):
                cmd += ["-ngl", "99"]
            env = dict(os.environ)
            self.state = "starting"
            try:
                self._process = subprocess.Popen(
                    cmd, stdout=self._log_file, stderr=subprocess.STDOUT, start_new_session=True, env=env
                )
            except OSError as exc:
                self._close_log()
                self.state = "error"
                self.last_error = str(exc)
                raise AppError(500, f"GLM-OCR 服务启动失败：{exc}", "OCR_SPAWN_FAILED")

            self.port = port
            self.base_url = f"http://127.0.0.1:{port}/v1"
            deadline = time.monotonic() + 90.0
            while time.monotonic() < deadline:
                if self._shutting_down or self.state == "stopped":
                    await self._stop_server_internal()
                    raise AppError(503, "GLM-OCR 启动已被停止。", "OCR_START_STOPPED")
                proc = self._process
                if proc is None or proc.poll() is not None:
                    self.state = "error"
                    self.last_error = "GLM-OCR 进程启动后意外退出（可能 llama.cpp 版本过旧不支持该模型）。"
                    self._close_log()
                    raise AppError(500, self.last_error, "OCR_PROCESS_EXITED")
                h = await self.health_check()
                if h.get("reachable"):
                    self.state = "running"
                    self._last_used = time.monotonic()
                    self._ensure_idle_watcher()
                    self._emit("ocr.status", self.status())
                    return
                await asyncio.sleep(0.4)

            await self._stop_server_internal()
            self.state = "error"
            self.last_error = "GLM-OCR 模型加载超时。"
            raise AppError(504, self.last_error, "OCR_START_TIMEOUT")

    async def health_check(self) -> dict[str, Any]:
        if not self.base_url:
            return {"reachable": False}
        try:
            headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
            r = await self._get_client().get(f"{self.base_url}/models", headers=headers, timeout=3.0)
            if r.status_code == 200:
                return {"reachable": True}
        except Exception:
            pass
        return {"reachable": False}

    def _ensure_idle_watcher(self) -> None:
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = asyncio.create_task(self._idle_watch_loop(), name="glm-ocr-idle-watch")

    async def _idle_watch_loop(self) -> None:
        try:
            while not self._shutting_down:
                await asyncio.sleep(15.0)
                proc = self._process
                if proc is None or proc.poll() is not None:
                    return
                if time.monotonic() - self._last_used > self.idle_unload_seconds:
                    async with self._op_lock:
                        if time.monotonic() - self._last_used > self.idle_unload_seconds:
                            await self._stop_server_internal()
                            self.state = "stopped"
                            self._emit("ocr.status", self.status())
                            return
        except asyncio.CancelledError:
            pass

    async def recognize_text(self, png_bytes: bytes) -> str:
        """Recognize text on one cropped label image using GLM-OCR (`Text Recognition:`)."""
        self._last_used = time.monotonic()
        if self._process is None or self._process.poll() is not None or self.base_url is None:
            await self.start_server()
        self._last_used = time.monotonic()
        import base64

        b64 = base64.b64encode(png_bytes).decode("ascii")
        headers = {"Authorization": f"Bearer {self._api_key}"}
        payload = {
            "model": "glm-ocr",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        {"type": "text", "text": "Text Recognition:"},
                    ],
                }
            ],
            "temperature": 0.0,
            "max_tokens": 512,
            "stream": False,
            "cache_prompt": True,
        }
        r = await self._get_client().post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
        self._last_used = time.monotonic()
        if r.status_code != 200:
            raise AppError(502, f"GLM-OCR 识别请求失败（HTTP {r.status_code}）。", "OCR_HTTP_ERROR")
        data = r.json()
        content = (data.get("choices") or [{}])[0].get("message", {}).get("content") or ""
        if not isinstance(content, str):
            return ""
        # Clean markdown wrappers or special token remnants.
        text = content.strip()
        for tag in ("<|endoftext|>", "<|im_end|>", "<|end|>"):
            text = text.replace(tag, "")
        text = " ".join(line.strip() for line in text.strip().splitlines() if line.strip())
        return text.strip()

    async def stop_server(self) -> None:
        async with self._op_lock:
            await self._stop_server_internal()
            self.state = "stopped"

    async def _stop_server_internal(self) -> None:
        proc = self._process
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, __import__("signal").SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
            for _ in range(20):
                if proc.poll() is not None:
                    break
                await asyncio.sleep(0.15)
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, __import__("signal").SIGKILL)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._process = None
        self._close_log()
        self.base_url = None
        self.port = None
        if self._client is not None and not self._client.is_closed:
            try:
                await self._client.aclose()
            except Exception:
                pass
        self._client = None

    def _close_log(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    async def shutdown(self) -> None:
        self._shutting_down = True
        self._cancel_event.set()
        if self._download_task is not None and not self._download_task.done():
            self._download_task.cancel()
            try:
                await self._download_task
            except Exception:
                pass
        if self._idle_task is not None:
            self._idle_task.cancel()
        try:
            await asyncio.wait_for(self._stop_server_internal(), timeout=8.0)
        except Exception:
            pass
