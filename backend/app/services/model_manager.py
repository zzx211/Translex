from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import shutil
import signal
import secrets
import socket
import subprocess
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Any

import httpx
import psutil

from ..config import AppPaths, PROJECT_ROOT
from ..db import Database
from ..utils import AppError, utc_now
from .protection import protect_text, restore_text
from .providers import BaseModelProvider, ModelError, OpenAICompatibleLocalProvider, ensure_loopback_url, validate_remote_http_url
from .settings_service import SettingsService
from .translator import build_prompt_messages

MODEL_CATALOG: dict[str, dict[str, Any]] = {
    "hy-mt3-1.8b-q8": {
        "key": "hy-mt3-1.8b-q8",
        "name": "Hy-MT3 1.8B 高精度版（Q8_0）",
        "short_name": "Hy-MT3 1.8B Q8_0",
        "filename": "Hy-MT3-1.8B-Q8_0.gguf",
        "url": "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q8_0.gguf",
        "sha256": "03e246991a57d31fe01ac203331e032eabd327ffd0098e570411b811f6119af8",
        "size_bytes": 1908528448,
        "min_ram_gb": 6,
        "recommended_ram_gb": 8,
        "recommended": True,
        "profile": "hy_mt3",
        "description": "默认推荐。腾讯混元新一代专用翻译模型（102 语种），Q8_0 高精度量化；6GB 内存可运行，8GB 及以上更从容。",
        "context_size": 4096,
    },
    "hy-mt3-1.8b-q4": {
        "key": "hy-mt3-1.8b-q4",
        "name": "Hy-MT3 1.8B 低内存版（Q4_K_M）",
        "short_name": "Hy-MT3 1.8B Q4_K_M",
        "filename": "Hy-MT3-1.8B-Q4_K_M.gguf",
        "url": "https://huggingface.co/tencent/Hy-MT3-1.8B-GGUF/resolve/main/Hy-MT3-1.8B-Q4_K_M.gguf",
        "sha256": "bae6e591103654ff43ef0de7d1492f6e6df1f955505f6bb2cc52e86fc399a942",
        "size_bytes": 1348432160,
        "min_ram_gb": 6,
        "recommended_ram_gb": 6,
        "recommended": False,
        "profile": "hy_mt3",
        "description": "同款专用模型的 4-bit 量化版（约 1.26 GiB）。解码生成更快、内存占用更低；6GB 内存或多应用运行时优先选择。",
        "context_size": 4096,
    },
}

class _DownloadCancelled(Exception):
    """Internal signal for clean user-requested download cancellation."""


LLAMA_RELEASE_TAG = "b13623"
LLAMA_ARM64_ASSET = {
    "url": f"https://github.com/ggml-org/llama.cpp/releases/download/{LLAMA_RELEASE_TAG}/llama-{LLAMA_RELEASE_TAG}-bin-macos-arm64.tar.gz",
    "sha256": "15f87d768eaaf6114cd68cbb83aa03b0162fa6d2397b4f597232538bb8c02529",
    "size_bytes": 17897200,
}


class ModelManager:
    def __init__(self, paths: AppPaths, db: Database, settings: SettingsService, broker=None):
        self.paths = paths
        self.db = db
        self.settings = settings
        self.broker = broker
        self.on_ready = None
        self.user_stopped_manually = False
        self._shutting_down = False

        self.provider_override: BaseModelProvider | None = None
        self._provider: BaseModelProvider | None = None
        self._process: subprocess.Popen | None = None
        self._log_file = None
        self._api_key: str | None = None
        self._loaded_model_path: Path | None = None
        self.base_url: str | None = None
        self.port: int | None = None

        self.state = "not_installed"  # not_installed | installing | starting | running | stopped | error
        self.last_error: str | None = None
        self.download: dict[str, Any] = {
            "active": False,
            "phase": "",
            "percent": 0.0,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "speed_bps": 0.0,
            "filename": "",
            "cancellable": True,
        }
        self.install_task: asyncio.Task | None = None
        self._cancel_event: asyncio.Event | None = None
        self._op_lock = asyncio.Lock()
        self._last_progress_emit = 0.0
        self.self_test_result: dict[str, Any] | None = None
        self._last_ollama_health: tuple[float, dict[str, Any]] = (0.0, {"reachable": False, "models": []})
        self._external_provider: OpenAICompatibleLocalProvider | None = None
        self._external_provider_key: tuple[str, str, str] | None = None
        self._last_ext_health: tuple[float, tuple[str, str, str], dict[str, Any]] = (0.0, ("", "", ""), {})

    def rebind_paths(self, new_paths: AppPaths) -> None:
        self.paths = new_paths

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.broker is not None:
            self.broker.publish_nowait(event_type, payload)

    # ---------- Filesystem & environment ----------

    def selected_model_spec(self) -> dict[str, Any]:
        key = self.settings.get_group("model")["model_key"]
        return MODEL_CATALOG.get(key, MODEL_CATALOG["hy-mt3-1.8b-q8"])

    def active_prompt_profile(self) -> str:
        cfg = self.settings.get_group("model")
        if cfg.get("provider") == "external_api":
            mname = str(cfg.get("external_model") or "").lower()
            return "hy_mt3" if "hy-mt" in mname else "generic"
        if cfg.get("provider") == "ollama" or cfg.get("custom_model_path"):
            return "generic"
        spec = self.selected_model_spec()
        return str(spec.get("profile") or "generic")

    def _bundled_root(self) -> Path:
        return PROJECT_ROOT / ".data"

    def find_binary(self) -> Path | None:
        """Locate llama-server in user settings, current data dir, bundled cache, or system PATH."""
        custom = self.settings.get_group("model").get("binary_path") or ""
        if custom:
            p = Path(custom).expanduser()
            if p.is_file() and os.access(p, os.X_OK):
                return p.resolve()
        candidates = [
            self.paths.runtime_dir / "llama.cpp" / "llama-server",
            self._bundled_root() / "runtime" / "llama.cpp" / "llama-server",
            Path("/opt/homebrew/bin/llama-server"),
            Path("/usr/local/bin/llama-server"),
        ]
        for c in candidates:
            try:
                if c.is_file() and os.access(c, os.X_OK):
                    return c.resolve()
            except OSError:
                continue
        found = shutil.which("llama-server")
        if found:
            return Path(found).resolve()
        return None

    def model_path_for_key(self, model_key: str | None = None) -> Path:
        """Primary download destination inside the active data directory."""
        key = model_key or self.settings.get_group("model")["model_key"]
        spec = MODEL_CATALOG.get(key, MODEL_CATALOG["hy-mt3-1.8b-q8"])
        return self.paths.models_dir / spec["filename"]

    def resolve_existing_model_file(self, model_key: str | None = None) -> Path | None:
        """Find an existing complete-looking GGUF in primary or bundled cache (never re-downloads)."""
        key = model_key or self.settings.get_group("model")["model_key"]
        spec = MODEL_CATALOG.get(key, MODEL_CATALOG["hy-mt3-1.8b-q8"])
        candidates = [
            self.model_path_for_key(key),
            self._bundled_root() / "models" / spec["filename"],
        ]
        seen: set[str] = set()
        for c in candidates:
            try:
                rc = str(c.resolve())
            except OSError:
                continue
            if rc in seen:
                continue
            seen.add(rc)
            if c.is_file() and c.stat().st_size >= spec["size_bytes"]:
                return c.resolve()
        return None

    def active_model_path(self) -> Path | None:
        cfg = self.settings.get_group("model")
        custom = (cfg.get("custom_model_path") or "").strip()
        if custom:
            p = Path(custom).expanduser()
            return p.resolve() if p.is_file() else None
        return self.resolve_existing_model_file()

    def process_rss_mb(self) -> float:
        rss = 0
        try:
            if self._process is not None and self._process.poll() is None:
                root = psutil.Process(self._process.pid)
                rss += root.memory_info().rss
                for child in root.children(recursive=True):
                    try:
                        rss += child.memory_info().rss
                    except psutil.Error:
                        pass
        except psutil.Error:
            return 0.0
        return round(rss / (1024 * 1024), 1)

    async def ollama_health(self, force: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not force and now - self._last_ollama_health[0] < 5.0:
            return self._last_ollama_health[1]
        cfg = self.settings.get_group("model")
        try:
            url = ensure_loopback_url(cfg["ollama_url"])
        except ModelError as exc:
            result = {"reachable": False, "models": [], "detail": exc.message}
            self._last_ollama_health = (now, result)
            return result
        p = OpenAICompatibleLocalProvider(url, model=cfg["ollama_model"], is_ollama=True)
        try:
            result = await p.health_check()
            cfg_model = cfg["ollama_model"]
            result["configured_model"] = cfg_model
            result["model_present"] = any(
                m == cfg_model or m.split(":")[0] == cfg_model.split(":")[0] for m in result.get("models", [])
            )
        finally:
            await p.close()
        self._last_ollama_health = (now, result)
        return result

    async def get_status(self, check_external: bool = False) -> dict[str, Any]:
        cfg = self.settings.get_group("model")
        spec = self.selected_model_spec()
        binary = self.find_binary()
        model_path = self.active_model_path()
        vm = psutil.virtual_memory()
        total_gb = round(vm.total / (1024**3), 1)
        free_disk = shutil.disk_usage(str(self.paths.root))

        managed_running = (
            self._process is not None and self._process.poll() is None and self.base_url is not None
        )
        provider_cfg = cfg["provider"]
        if self.provider_override is not None:
            provider_kind = "override"
        elif provider_cfg == "ollama":
            provider_kind = "ollama"
        elif provider_cfg == "external_api":
            provider_kind = "external_api"
        else:
            provider_kind = "llama_cpp"

        server_reachable = False
        if provider_kind == "llama_cpp" and managed_running and not check_external:
            server_reachable = True
        elif provider_kind == "llama_cpp" and check_external:
            p = self._get_active_provider()
            if p is not None:
                h = await p.health_check()
                server_reachable = bool(h.get("reachable"))

        model_installed = model_path is not None
        verified_key = cfg.get("verified_model_key") or ""
        current_key = cfg.get("custom_model_path") and str(model_path) or cfg["model_key"]
        verified = bool(verified_key and verified_key == current_key and model_installed)

        external_info: dict[str, Any] | None = None
        if provider_kind == "external_api":
            eh = await self.external_api_health(force=check_external)
            ext_ok = bool(eh.get("reachable") and eh.get("model_present", True))
            server_reachable = bool(eh.get("reachable"))
            external_info = {
                "base_url": cfg.get("external_base_url") or "",
                "model": cfg.get("external_model") or "",
                "key_configured": bool(cfg.get("external_api_key")),
                "reachable": bool(eh.get("reachable")),
                "model_present": bool(eh.get("model_present", True)),
                "models": eh.get("models") or [],
                "detail": eh.get("detail") or "",
            }
            if managed_running and not self._shutting_down:
                # Safety invariant: local llama model must never stay running while external API is active.
                try:
                    asyncio.get_running_loop().create_task(self.stop_server(manual=False))
                except RuntimeError:
                    pass

        if self.state == "installing" or self.download["active"]:
            ui_state = "installing"
        elif provider_kind == "external_api":
            ui_state = "running" if (external_info and external_info["reachable"] and external_info["model_present"]) else "stopped"
        elif self.state == "starting":
            ui_state = "starting"
        elif provider_kind == "ollama":
            oh = await self.ollama_health(force=check_external)
            ui_state = "running" if (oh.get("reachable") and oh.get("model_present")) else "stopped"
        elif provider_kind == "override":
            ui_state = "running"
        elif managed_running and self.state in ("running", "starting"):
            ui_state = "running"
        elif self.state == "error" and not model_installed:
            ui_state = "not_installed"
        elif self.state == "error":
            ui_state = "error"
        elif model_installed and binary:
            ui_state = "stopped" if self.state in ("stopped", "not_installed") else self.state
        else:
            ui_state = "not_installed"

        if model_installed and binary and ui_state == "not_installed":
            ui_state = "stopped"

        catalog = []
        for item in MODEL_CATALOG.values():
            entry = dict(item)
            p = self.resolve_existing_model_file(item["key"])
            entry["installed"] = p is not None
            entry["selected"] = item["key"] == cfg["model_key"]
            catalog.append(entry)

        return {
            "state": ui_state,
            "provider": provider_kind,
            "provider_setting": provider_cfg,
            "model_key": cfg["model_key"],
            "model_name": (cfg.get("external_model") or spec["short_name"]) if provider_kind == "external_api" else spec["short_name"],
            "model_description": spec["description"],
            "min_ram_gb": spec["min_ram_gb"],
            "model_installed": model_installed,
            "model_path": str(model_path) if model_path else "",
            "custom_model_active": bool(cfg.get("custom_model_path")),
            "binary_installed": binary is not None,
            "binary_path": str(binary) if binary else "",
            "server_running": (server_reachable if provider_kind == "external_api" else (server_reachable if provider_kind != "llama_cpp" else managed_running)),
            "server_reachable": server_reachable if (check_external or provider_kind == "external_api") else (managed_running or provider_kind == "override"),
            "external_api": external_info,
            "owns_process": managed_running,
            "verified": verified or self.provider_override is not None,
            "verified_at": cfg.get("verified_at") or "",
            "ready_for_translation": self._is_basic_ready(ui_state, model_installed, binary is not None, provider_kind, verified),
            "self_test": self.self_test_result,
            "last_error": self.last_error,
            "download": dict(self.download),
            "hardware": {
                "arch": platform.machine(),
                "total_ram_gb": total_gb,
                "available_ram_mb": round(vm.available / (1024**2)),
                "low_memory_device": vm.total <= 8 * 1024**3,
                "process_rss_mb": self.process_rss_mb(),
                "disk_free_gb": round(free_disk.free / (1024**3), 1),
            },
            "catalog": catalog,
            "ollama": await self.ollama_health() if provider_cfg == "ollama" or check_external else None,
        }

    @staticmethod
    def _is_basic_ready(ui_state, model_installed, binary_ok, provider_kind, verified) -> bool:
        if provider_kind == "override":
            return True
        if ui_state == "installing" or ui_state == "starting":
            return False
        if provider_kind in ("ollama", "external_api"):
            return True  # Checked live by health_check before inference.
        return model_installed and binary_ok

    def _get_active_provider(self) -> BaseModelProvider | None:
        if self.provider_override is not None:
            return self.provider_override
        cfg = self.settings.get_group("model")
        if cfg["provider"] == "external_api":
            try:
                url = validate_remote_http_url(cfg.get("external_base_url") or "")
            except ModelError:
                return None
            model_name = cfg.get("external_model") or "Hy-MT3-7B-Q4_K_M"
            api_key = cfg.get("external_api_key") or None
            ekey = (url, model_name, api_key or "")
            if self._external_provider is None or self._external_provider_key != ekey:
                old_e = self._external_provider
                self._external_provider = OpenAICompatibleLocalProvider(
                    url, model=model_name, api_key=api_key, allow_remote=True, label="第三方 API"
                )
                self._external_provider_key = ekey
                self._last_ext_health = (0.0, ("", "", ""), {})
                if old_e is not None:
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(old_e.close())
                    except RuntimeError:
                        pass
            return self._external_provider
        if cfg["provider"] == "ollama":
            try:
                url = ensure_loopback_url(cfg["ollama_url"])
            except ModelError:
                return None
            if self._provider is None or not isinstance(self._provider, OpenAICompatibleLocalProvider) or self._provider.base_url != url:
                old = self._provider
                self._provider = OpenAICompatibleLocalProvider(url, model=cfg["ollama_model"], is_ollama=True)
                if old is not None:
                    # Schedule close on running loop if possible.
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(old.close())
                    except RuntimeError:
                        pass
            return self._provider
        if self.base_url is None:
            return None
        if not isinstance(self._provider, OpenAICompatibleLocalProvider) or self._provider.base_url != self.base_url:
            self._provider = OpenAICompatibleLocalProvider(self.base_url, model="local-model", api_key=self._api_key)
        return self._provider

    async def ensure_available_for_worker(self) -> tuple[bool, str]:
        cfg = self.settings.get_group("model")
        if self.provider_override is not None:
            try:
                h = await self.provider_override.health_check()
                if h.get("reachable"):
                    return True, ""
                return False, h.get("detail") or "本地模型不可用。"
            except ModelError as exc:
                return False, exc.message
            except Exception as exc:
                return False, str(exc)

        if cfg["provider"] == "ollama":
            oh = await self.ollama_health(force=True)
            if not oh.get("reachable"):
                return False, "本地 Ollama 未运行。启动 Ollama 后任务会自动继续，或切换到内置 llama.cpp 模型。"
            if not oh.get("model_present"):
                return False, f"Ollama 中未找到模型 {cfg['ollama_model']}，请先在设置中调整模型名。"
            return True, ""

        if cfg["provider"] == "external_api":
            # Invariant: using third-party API automatically stops and never auto-starts local llama model.
            if self._process is not None and self._process.poll() is None:
                await self.stop_server(manual=False)
            eh = await self.external_api_health(force=True)
            if not eh.get("reachable"):
                return False, f"第三方 API 暂不可达：{eh.get('detail') or '连接失败'}。本地 llama 模型保持停止；接口恢复后任务自动继续。"
            if not eh.get("model_present", True):
                avail = "、".join((eh.get("models") or [])[:6]) or "（空列表）"
                return False, f"第三方 API 中未找到模型 {cfg.get('external_model')}（可用：{avail}），请在设置中调整模型名。"
            return True, ""

        # Managed / local llama-server path.
        if self.user_stopped_manually:
            return False, "本地模型已被手动停止。已完成的翻译可正常阅读；点击“启动模型”后未完成的任务会自动继续。"
        if self._process is not None and self._process.poll() is not None:
            self._process = None
            self.base_url = None
        if self.base_url is not None:
            p = self._get_active_provider()
            active_mp = self.active_model_path()
            loaded_matches = (
                self._loaded_model_path is None
                or active_mp is None
                or self._loaded_model_path == active_mp.resolve()
            )
            if p is not None and loaded_matches:
                h = await p.health_check()
                if h.get("reachable"):
                    self.state = "running"
                    return True, ""
            if not loaded_matches and self._process is not None:
                # Selected model changed in settings -> unload old model first (never load two at once).
                await self.stop_server()

        binary = self.find_binary()
        model_path = self.active_model_path()
        if not model_path:
            return False, "本地模型尚未安装。请在首次启动引导或“设置 → 本地模型”中点击一键安装。"
        if not binary:
            return False, "llama.cpp 推理运行时尚未安装。请在“设置 → 本地模型”中点击安装，应用会自动下载。"

        if not cfg.get("auto_start", True):
            return False, "本地模型服务未运行（自动启动已关闭），请点击“启动模型”。"
        try:
            await self.start_server()
            return True, ""
        except ModelError as exc:
            self.state = "error"
            self.last_error = exc.message
            self._emit("model.status", await self.get_status())
            return False, exc.message

    # ---------- Downloads & installation ----------

    def start_install(self, model_key: str | None = None, install_runtime_only: bool = False) -> dict[str, Any]:
        if self.install_task is not None and not self.install_task.done():
            raise AppError(409, "模型正在安装中，请勿重复提交。", "MODEL_INSTALL_IN_PROGRESS")
        if model_key and model_key not in MODEL_CATALOG:
            raise AppError(400, "不支持的模型选项。", "INVALID_MODEL_KEY")
        self._cancel_event = asyncio.Event()
        self.last_error = None
        self.install_task = asyncio.create_task(
            self._install_pipeline(model_key, install_runtime_only, self._cancel_event)
        )
        return {"started": True}

    def cancel_install(self) -> bool:
        if self._cancel_event is None or self.install_task is None or self.install_task.done():
            return False
        self._cancel_event.set()
        # If download loop is blocked waiting bytes or process startup takes time, cancel task shortly after grace.
        try:
            loop = asyncio.get_running_loop()

            def force_cancel_if_still_running():
                if self.install_task is not None and not self.install_task.done():
                    self.install_task.cancel()

            loop.call_later(1.5, force_cancel_if_still_running)
        except RuntimeError:
            pass
        return True

    async def _install_pipeline(self, model_key: str | None, runtime_only: bool, cancel: asyncio.Event) -> None:
        self.state = "installing"
        self.download.update({"active": True, "cancellable": True})
        key = model_key or self.settings.get_group("model")["model_key"]
        try:
            async with self._op_lock:
                if cancel.is_set():
                    raise _DownloadCancelled()
                binary = self.find_binary()
                need_runtime = binary is None
                if binary is not None:
                    try:
                        proc = await asyncio.create_subprocess_exec(
                            str(binary), "--version", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                        )
                        await asyncio.wait_for(proc.communicate(), timeout=15)
                        if proc.returncode != 0:
                            need_runtime = True
                    except Exception:
                        need_runtime = True

                if need_runtime:
                    await self._download_runtime(cancel)
                    if cancel.is_set():
                        raise _DownloadCancelled()

                if runtime_only:
                    self.download.update({"active": False, "percent": 100.0, "phase": "done", "speed_bps": 0.0})
                    self.state = "stopped" if self.active_model_path() else "not_installed"
                    self._emit("model.status", await self.get_status())
                    return

                spec = MODEL_CATALOG[key]
                await self._download_model(spec, cancel)
                if cancel.is_set():
                    raise _DownloadCancelled()

                # Persist selected model before starting so active_model_path resolves it.
                self.settings.save_model_field("model_key", key)
                self.settings.save_model_field("provider", "llama_cpp")
                self.state = "starting"
                self.download.update({
                    "phase": "starting",
                    "percent": 99.0,
                    "active": True,
                    "cancellable": True,
                    "speed_bps": 0.0,
                    "filename": spec["short_name"] + "（加载到本地内存）",
                })
                self._emit("model.progress", dict(self.download))
                # Lock-free internal call: caller already holds self._op_lock (previously deadlocked here!).
                await self._start_server_locked(cancel_event=cancel)

            # Release _op_lock BEFORE running model self-test so Stop/Cancel/Status never block on lock.
            if cancel.is_set():
                raise _DownloadCancelled()
            self.download.update({
                "phase": "self_test",
                "percent": 99.5,
                "active": True,
                "cancellable": True,
                "speed_bps": 0.0,
                "filename": spec["short_name"] + "（执行真实翻译自检）",
            })
            self._emit("model.progress", dict(self.download))
            self._emit("model.status", await self.get_status())
            test = await self.run_self_test()
            if cancel.is_set():
                raise _DownloadCancelled()
            if not test.get("ok"):
                raise ModelError("bad_response", test.get("message") or "模型自检未通过。")

            self.download.update({"active": False, "percent": 100.0, "phase": "done", "cancellable": True, "speed_bps": 0.0})
            self.state = "running"
            self.last_error = None
            self._emit("model.progress", dict(self.download))
            self._emit("model.installed", {"model_key": key, "self_test": test})
            self._emit("model.status", await self.get_status())
            if self.on_ready is not None:
                await self.on_ready()
        except _DownloadCancelled:
            await self._stop_server_if_not_running_ok(cancel)
            self.download.update({"active": False, "phase": "cancelled", "cancellable": True, "speed_bps": 0.0})
            self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
            self.last_error = None
            self._emit("model.progress", dict(self.download))
            self._emit("model.status", await self.get_status())
        except asyncio.CancelledError:
            # Task was cancelled (e.g. user cancel timeout escalation): ensure half-started server is stopped.
            await self._stop_server_locked()
            self.download.update({"active": False, "phase": "cancelled", "cancellable": True, "speed_bps": 0.0})
            self.state = "stopped" if self.active_model_path() else "not_installed"
            self._emit("model.progress", dict(self.download))
            self._emit("model.status", await self.get_status())
            raise
        except ModelError as exc:
            if cancel.is_set() or self.user_stopped_manually:
                self.download.update({"active": False, "phase": "cancelled", "cancellable": True, "speed_bps": 0.0})
                self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
                self.last_error = None
            else:
                self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
                self.last_error = exc.message
                self.download.update({"active": False, "phase": "error", "cancellable": True, "speed_bps": 0.0})
                self._emit("model.error", {"message": exc.message})
            self._emit("model.progress", dict(self.download))
            self._emit("model.status", await self.get_status())
        except Exception as exc:
            self.state = "error"
            self.last_error = f"模型安装失败：{str(exc)[:200]}"
            self.download.update({"active": False, "phase": "error", "cancellable": True, "speed_bps": 0.0})
            self._emit("model.error", {"message": self.last_error})
            self._emit("model.status", await self.get_status())

    async def _stop_server_if_not_running_ok(self, cancel: asyncio.Event) -> None:
        # On cancel before start completed, _start_server_locked already cleaned its child; keep healthy existing if any.
        if self._process is not None and self._process.poll() is None and self.state == "starting":
            await self._stop_server_locked()

    async def _download_runtime(self, cancel: asyncio.Event) -> None:
        if platform.machine() not in ("arm64", "aarch64"):
            raise ModelError(
                "config",
                "自动下载运行时目前提供 Apple Silicon (arm64) 版本。Intel Mac 可通过 Homebrew 安装 llama.cpp 后在高级设置中指定路径。",
            )
        asset = LLAMA_ARM64_ASSET
        runtime_dir = self.paths.runtime_dir
        part_file = runtime_dir / f"llama-{LLAMA_RELEASE_TAG}.tar.gz.part"
        required = asset["size_bytes"]
        free = shutil.disk_usage(str(runtime_dir)).free
        if free < required * 4 + 200 * 1024 * 1024:
            raise ModelError("memory", "磁盘可用空间不足，无法安装本地推理运行时（至少还需 500 MB）。")

        self.download.update(
            {
                "active": True,
                "phase": "runtime",
                "percent": 0.0,
                "downloaded_bytes": 0,
                "total_bytes": required,
                "speed_bps": 0.0,
                "filename": "llama.cpp 推理运行时",
                "cancellable": True,
            }
        )
        await self._stream_download(asset["url"], part_file, required, asset["sha256"], cancel)
        if cancel.is_set():
            raise _DownloadCancelled()

        staging = runtime_dir / f".llama-staging-{os.getpid()}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        try:
            with tarfile.open(part_file, "r:gz") as tf:
                tf.extractall(staging, filter="data")
            binary_candidates = list(staging.rglob("llama-server"))
            if not binary_candidates:
                raise ModelError("bad_response", "运行时压缩包中未找到 llama-server。")
            src_bin = binary_candidates[0]
            src_dir = src_bin.parent
            target_dir = runtime_dir / "llama.cpp"
            old_dir = runtime_dir / ".llama-old"
            if old_dir.exists():
                shutil.rmtree(old_dir)
            if target_dir.exists():
                target_dir.rename(old_dir)
            shutil.copytree(src_dir, target_dir, symlinks=True)
            for item in target_dir.iterdir():
                if item.is_file() and (item.name == "llama-server" or item.suffix in (".dylib", "")):
                    try:
                        mode = item.stat().st_mode
                        item.chmod(mode | 0o111)
                    except OSError:
                        pass
            try:
                subprocess.run(["xattr", "-dr", "com.apple.quarantine", str(target_dir)], capture_output=True, timeout=10)
            except Exception:
                pass
            # Smoke-test binary execution (includes Metal library loading).
            proc = await asyncio.create_subprocess_exec(
                str(target_dir / "llama-server"), "--version",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            out, err = await asyncio.wait_for(proc.communicate(), timeout=20)
            if proc.returncode != 0:
                raise ModelError("crash", f"下载的 llama-server 无法运行：{err.decode(errors='ignore')[:200]}")
            if old_dir.exists():
                shutil.rmtree(old_dir, ignore_errors=True)
            part_file.unlink(missing_ok=True)
        finally:
            shutil.rmtree(staging, ignore_errors=True)

    async def _download_model(self, spec: dict[str, Any], cancel: asyncio.Event) -> None:
        target = self.paths.models_dir / spec["filename"]
        if cancel.is_set():
            raise _DownloadCancelled()

        # Check both primary data dir and bundled cache for an already-complete model.
        existing_file = self.resolve_existing_model_file(spec["key"])
        if existing_file is not None and existing_file.stat().st_size == spec["size_bytes"]:
            self.download.update({
                "active": True,
                "phase": "verify",
                "percent": 97.0,
                "speed_bps": 0.0,
                "downloaded_bytes": spec["size_bytes"],
                "total_bytes": spec["size_bytes"],
                "filename": spec["short_name"] + "（已有本地模型，正在校验哈希，无需重新下载）",
                "cancellable": True,
            })
            self._emit("model.progress", dict(self.download))
            digest = await self._sha256_file(existing_file)
            if cancel.is_set():
                raise _DownloadCancelled()
            if digest == spec["sha256"]:
                return  # Reuse in place directly; no duplicate 1.9GB copy.
            if existing_file.resolve() == target.resolve():
                # Primary copy corrupt -> move aside and re-download to target.
                try:
                    target.rename(target.with_suffix(target.suffix + ".corrupt"))
                except OSError:
                    target.unlink(missing_ok=True)
            # Bundled fallback corrupt -> fall through to download into primary data dir.

        required = spec["size_bytes"]
        free = shutil.disk_usage(str(self.paths.models_dir)).free
        part = target.with_suffix(target.suffix + ".part")
        existing = part.stat().st_size if part.exists() else 0
        remaining = max(0, required - min(existing, required))
        if free < remaining * 1.2 + 300 * 1024 * 1024:
            raise ModelError(
                "memory",
                f"磁盘空间不足：下载该模型还需约 {round(remaining / 1024**3, 2)} GB 可用空间，请清理磁盘后重试。",
            )
        self.download.update({"filename": spec["short_name"], "phase": "model", "speed_bps": 0.0})
        await self._stream_download(spec["url"], part, required, spec["sha256"], cancel)
        if cancel.is_set():
            raise _DownloadCancelled()
        os.replace(part, target)

    async def _stream_download(
        self,
        url: str,
        part_file: Path,
        expected_size: int,
        expected_sha256: str,
        cancel: asyncio.Event,
    ) -> None:
        part_file.parent.mkdir(parents=True, exist_ok=True)
        timeout = httpx.Timeout(connect=20.0, read=120.0, write=30.0, pool=20.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
            for attempt in range(3):
                if cancel.is_set():
                    raise _DownloadCancelled()
                existing = part_file.stat().st_size if part_file.exists() else 0
                headers = {"Range": f"bytes={existing}-"} if existing > 0 else {}
                try:
                    async with client.stream("GET", url, headers=headers) as resp:
                        if resp.status_code == 416 and existing == expected_size:
                            break  # Already complete; verify hash below.
                        if existing > 0 and resp.status_code == 200:
                            # Server ignored range; restart from zero.
                            existing = 0
                        elif resp.status_code not in (200, 206):
                            raise ModelError(
                                "offline",
                                f"下载模型文件失败（HTTP {resp.status_code}）。请检查网络连接后重试。",
                            )

                        mode = "ab" if existing > 0 and resp.status_code == 206 else "wb"
                        base = existing if mode == "ab" else 0
                        downloaded = base
                        started_at = time.monotonic()
                        last_speed_bytes = downloaded
                        last_speed_time = started_at

                        with open(part_file, mode + ("" if "b" in mode else "")) as f:
                            async for chunk in resp.aiter_bytes(chunk_size=32 * 1024):
                                if cancel.is_set():
                                    f.flush()
                                    os.fsync(f.fileno())
                                    raise _DownloadCancelled()
                                f.write(chunk)
                                downloaded += len(chunk)
                                now = time.monotonic()
                                if now - self._last_progress_emit >= 0.5:
                                    dt = max(0.001, now - last_speed_time)
                                    speed = (downloaded - last_speed_bytes) / dt
                                    pct = min(98.0, (downloaded / max(1, expected_size)) * 97.0)
                                    self.download.update(
                                        {
                                            "downloaded_bytes": downloaded,
                                            "total_bytes": expected_size,
                                            "speed_bps": round(max(0.0, speed), 1),
                                            "percent": round(pct, 1),
                                            "phase": "model" if expected_size > 100_000_000 else "runtime",
                                            "active": True,
                                        }
                                    )
                                    self._emit("model.progress", dict(self.download))
                                    self._last_progress_emit = now
                                    last_speed_bytes = downloaded
                                    last_speed_time = now
                            f.flush()
                            os.fsync(f.fileno())

                    actual = part_file.stat().st_size
                    if actual != expected_size:
                        raise ModelError(
                            "offline",
                            f"下载不完整（已下载 {actual} 字节，预期 {expected_size}），正在断点续传。",
                        )
                    break
                except ModelError as exc:
                    if exc.kind == "offline" and "正在断点续传" not in exc.message and attempt == 2:
                        raise
                    if attempt == 2:
                        raise
                    await asyncio.sleep(2 + attempt * 2)
                except (httpx.HTTPError, OSError) as exc:
                    if attempt == 2:
                        raise ModelError("offline", f"网络下载中断：{str(exc)[:120]}。可点击重试从断点继续。") from exc
                    await asyncio.sleep(2 + attempt * 2)

        if cancel.is_set():
            raise _DownloadCancelled()
        self.download.update({"phase": "verify", "active": True, "cancellable": True, "speed_bps": 0.0, "percent": max(min(self.download["percent"], 98.0), 96.0)})
        self._emit("model.progress", dict(self.download))
        digest = await self._sha256_file(part_file)
        if digest != expected_sha256:
            part_file.unlink(missing_ok=True)
            raise ModelError(
                "bad_response",
                "模型文件 SHA-256 校验不匹配，文件可能已损坏。已自动删除损坏文件，请重新下载。",
            )

    @staticmethod
    async def _sha256_file(path: Path) -> str:
        def compute() -> str:
            h = hashlib.sha256()
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(4 * 1024 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
            return h.hexdigest()

        return await asyncio.to_thread(compute)

    # ---------- Server process lifecycle ----------

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            return int(s.getsockname()[1])

    async def start_server(self) -> dict[str, Any]:
        self.user_stopped_manually = False
        cfg = self.settings.get_group("model")
        if cfg["provider"] == "external_api":
            ok, msg = await self.ensure_available_for_worker()
            if not ok:
                raise ModelError("offline", msg)
            return await self.get_status(check_external=True)
        if cfg["provider"] == "ollama":
            ok, msg = await self.ensure_available_for_worker()
            if not ok:
                raise ModelError("offline", msg)
            return await self.get_status()

        async with self._op_lock:
            return await self._start_server_locked()

    async def _start_server_locked(self, cancel_event: asyncio.Event | None = None) -> dict[str, Any]:
        """Start llama-server. Caller MUST hold self._op_lock (internal method, never re-acquires it)."""
        if self.settings.get_group("model").get("provider") == "external_api":
            raise ModelError("config", "当前使用第三方 API 翻译，本地 llama 翻译模型保持停止状态。")
        self.user_stopped_manually = False
        binary = self.find_binary()
        model_path = self.active_model_path()
        if not binary:
            raise ModelError("config", "未找到 llama-server 运行程序，请先安装推理运行时。")
        if not model_path:
            raise ModelError("config", "未找到本地模型文件，请先下载模型或指定有效的 GGUF 路径。")

        cfg = self.settings.get_group("model")
        spec = self.selected_model_spec()
        vm = psutil.virtual_memory()
        # Reuse healthy already-running managed server when model matches.
        loaded_matches = self._loaded_model_path is None or self._loaded_model_path == model_path.resolve()
        if self._process is not None and self._process.poll() is None and self.base_url and loaded_matches:
            p = self._get_active_provider()
            if p is not None and (await p.health_check()).get("reachable"):
                self.state = "running"
                self._loaded_model_path = self._loaded_model_path or model_path.resolve()
                return await self.get_status()

        await self._stop_server_locked()

        min_avail_mb = max(500, int(model_path.stat().st_size / (1024 * 1024) * 0.75) + 350)
        if vm.available / (1024 * 1024) < min_avail_mb:
            raise ModelError(
                "memory",
                f"当前可用内存约 {round(vm.available / 1024**2)} MB，低于启动该模型所需的安全阈值（{min_avail_mb} MB）。"
                "请关闭其他大型应用，或换用更轻量的 Hy-MT3 Q4_K_M 模型。",
            )

        if self._shutting_down:
            raise ModelError("offline", "应用正在关闭，模型启动已取消。")
        self.state = "starting"
        self.last_error = None
        self._emit("model.status", await self.get_status())
        if self._shutting_down:
            raise ModelError("offline", "应用正在关闭，模型启动已取消。")

        port = self._free_port()
        ctx_size = int(cfg.get("context_size") or spec["context_size"])
        ctx_size = max(1024, min(int(ctx_size), 8192))
        threads = int(cfg.get("threads") or 8)
        log_path = self.paths.logs_dir / "llama-server.log"
        try:
            if log_path.exists() and log_path.stat().st_size > 8 * 1024 * 1024:
                backup_log = log_path.with_suffix(".log.1")
                backup_log.unlink(missing_ok=True)
                log_path.rename(backup_log)
        except OSError:
            pass

        self._log_file = open(log_path, "ab", buffering=0)
        self._api_key = secrets.token_urlsafe(32)
        cmd = [
            str(binary),
            "-m", str(model_path),
            "--host", "127.0.0.1",
            "--port", str(port),
            "-c", str(ctx_size),
            "-np", "1",
            "-b", "512",
            "-ub", "256",
            "-t", str(threads),
            "-ctk", "q8_0",
            "-ctv", "q8_0",
            "-fa", "on",
            "--api-key", self._api_key,
            "--no-webui",
            "--jinja",
        ]
        if platform.machine() in ("arm64", "aarch64"):
            cmd += ["-ngl", "99"]

        env = dict(os.environ)
        env["OMP_NUM_THREADS"] = str(threads)
        try:
            self._process = subprocess.Popen(
                cmd,
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                env=env,
            )
        except OSError as exc:
            self._close_log()
            self.state = "error"
            raise ModelError("crash", f"无法启动 llama-server：{exc}") from exc

        self.port = port
        self.base_url = f"http://127.0.0.1:{port}/v1"
        self._provider = OpenAICompatibleLocalProvider(self.base_url, model="local-model", api_key=self._api_key)
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            if self._shutting_down:
                await self._stop_server_locked()
                self.state = "stopped"
                raise ModelError("offline", "应用正在关闭，模型加载已中止。")
            if cancel_event is not None and cancel_event.is_set():
                await self._stop_server_locked()
                self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
                raise _DownloadCancelled()
            cur_proc = self._process
            if cur_proc is None:
                raise ModelError("offline", "模型启动已被停止或取消。")
            if cur_proc.poll() is not None:
                tail = self._read_log_tail()
                await self._stop_server_locked()
                self.state = "error"
                self.last_error = f"本地模型服务启动后意外退出：{tail}"
                raise ModelError("crash", self.last_error)
            p = self._get_active_provider()
            if p is not None:
                h = await p.health_check()
                if h.get("reachable"):
                    self.state = "running"
                    self._loaded_model_path = model_path.resolve() if model_path else None
                    self.last_error = None
                    self._emit("model.status", await self.get_status())
                    return await self.get_status()
            await asyncio.sleep(0.6)

        tail = self._read_log_tail()
        await self._stop_server_locked()
        self.state = "error"
        self.last_error = f"本地模型加载超时：{tail}"
        raise ModelError("timeout", self.last_error)

    def _read_log_tail(self, lines: int = 12) -> str:
        log_path = self.paths.logs_dir / "llama-server.log"
        try:
            if not log_path.exists():
                return ""
            raw = log_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            return " | ".join(raw[-lines:])[-600:]
        except OSError:
            return ""

    def _close_log(self) -> None:
        if self._log_file is not None:
            try:
                self._log_file.close()
            except OSError:
                pass
            self._log_file = None

    async def _stop_server_locked(self) -> None:
        proc = self._process
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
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
                    os.killpg(proc.pid, signal.SIGKILL)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._process = None
        self._close_log()
        if self._provider is not None and self.provider_override is None:
            await self._provider.close()
        if self.settings.get_group("model")["provider"] == "llama_cpp":
            self._provider = None
        self.base_url = None
        self.port = None
        self._loaded_model_path = None

    async def stop_server(self, manual: bool = True) -> dict[str, Any]:
        if manual:
            self.user_stopped_manually = True
        # If install/prepare task is running, ask it to cancel first and wait outside the lock.
        if self.install_task is not None and not self.install_task.done():
            self.cancel_install()
            try:
                await asyncio.wait_for(asyncio.shield(self.install_task), timeout=6.0)
            except Exception:
                pass
        async with self._op_lock:
            await self._stop_server_locked()
            self.download.update({"active": False})
            if self.state != "error":
                self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
            status = await self.get_status()
            self._emit("model.status", status)
            return status

    async def restart_after_crash(self) -> tuple[bool, str]:
        try:
            async with self._op_lock:
                await self._stop_server_locked()
            await asyncio.sleep(2.0)
            await self.start_server()
            return True, ""
        except ModelError as exc:
            return False, exc.message
        except Exception as exc:
            return False, str(exc)

    async def shutdown(self) -> None:
        self._shutting_down = True  # Signal in-flight _start_server_locked loops to abort immediately.
        if self._cancel_event is not None:
            self._cancel_event.set()
        if self.install_task is not None and not self.install_task.done():
            self.install_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(self.install_task), timeout=4.0)
            except Exception:
                pass
        # Direct cleanup at process shutdown without waiting indefinitely on an abandoned lock.
        for _ in range(3):
            try:
                await asyncio.wait_for(self._stop_server_locked(), timeout=8.0)
            except Exception:
                pass
            # Sweep again briefly to catch any child spawned concurrently just before flag observation.
            await asyncio.sleep(0.4)
            if self._process is None:
                break
        if self._provider is not None:
            await self._provider.close()
            self._provider = None
        if self._external_provider is not None:
            await self._external_provider.close()
            self._external_provider = None
        if self.provider_override is not None:
            await self.provider_override.close()

    # ---------- Self test & direct translation ----------

    def get_translation_provider(self) -> BaseModelProvider:
        p = self._get_active_provider()
        if p is None:
            raise ModelError("offline", "本地模型服务未连接。")
        return p

    def provider_configured(self) -> bool:
        if self.base_url:
            return True
        p = self.settings.get_group("model").get("provider")
        if p == "ollama":
            return bool(self.settings.get_group("model").get("ollama_url"))
        if p == "external_api":
            return bool(self.settings.get_group("model").get("external_base_url"))
        return False

    async def external_api_health(self, force: bool = False) -> dict[str, Any]:
        cfg = self.settings.get_group("model")
        url_raw = cfg.get("external_base_url") or ""
        model_name = cfg.get("external_model") or ""
        key_val = cfg.get("external_api_key") or ""
        hkey = (url_raw.strip(), model_name, key_val)
        now = time.monotonic()
        if not force and self._last_ext_health_key_valid(now, hkey):
            return dict(self._last_ext_health[2])
        try:
            validate_remote_http_url(url_raw)
        except ModelError as exc:
            out = {"reachable": False, "models": [], "model_present": False, "detail": exc.message}
            self._last_ext_health = (now, hkey, out)
            return dict(out)
        p = self._get_active_provider()
        if p is None:
            out = {"reachable": False, "models": [], "model_present": False, "detail": "第三方 API 地址无效"}
            self._last_ext_health = (now, hkey, out)
            return dict(out)
        h = await p.health_check()
        models = h.get("models") or []
        model_present = (not models) or (model_name in models)
        detail = h.get("detail") or ""
        if h.get("reachable") and models and not model_present:
            detail = f"接口可达，但模型列表中未找到 {model_name}（可用：{'、'.join(models[:6])}）"
        out = {
            "reachable": bool(h.get("reachable")),
            "models": models,
            "model_present": model_present,
            "detail": detail,
        }
        self._last_ext_health = (now, hkey, out)
        return dict(out)

    def _last_ext_health_key_valid(self, now: float, hkey: tuple[str, str, str]) -> bool:
        ts, cached_key, _ = self._last_ext_health
        return cached_key == hkey and (now - ts) < 5.0 and bool(self._last_ext_health[2])

    def start_switch_model(self, model_key: str) -> dict[str, Any]:
        if model_key not in MODEL_CATALOG:
            raise AppError(400, "不支持的模型选项。", "INVALID_MODEL_KEY")
        if self.install_task is not None and not self.install_task.done():
            raise AppError(409, "当前已有模型安装或切换任务正在进行中。", "MODEL_TASK_RUNNING")
        self._cancel_event = asyncio.Event()
        self.install_task = asyncio.create_task(self._switch_pipeline(model_key))
        return {"started": True, "model_key": model_key}

    async def _switch_pipeline(self, model_key: str) -> None:
        spec = MODEL_CATALOG[model_key]
        self.state = "starting"
        self.download.update({"active": True, "phase": "switching", "percent": 20.0, "filename": f"切换到 {spec['short_name']}", "cancellable": False})
        self._emit("model.progress", dict(self.download))
        self._emit("model.status", await self.get_status())
        try:
            async with self._op_lock:
                await self._download_model(spec, self._cancel_event or asyncio.Event())
            self.settings.save_model_field("model_key", model_key)
            self.settings.save_model_field("custom_model_path", "")
            self.settings.save_model_field("provider", "llama_cpp")
            self.settings.save_model_field("context_size", spec.get("context_size", 4096))
            await self.stop_server(manual=False)
            await self.start_server()
            test = await self.run_self_test()
            if not test.get("ok"):
                raise ModelError("bad_response", test.get("message") or "切换后的模型自检未通过。")
            self.download.update({"active": False, "phase": "done", "percent": 100.0})
            self.state = "running"
            self._emit("model.progress", dict(self.download))
            self._emit("model.installed", {"model_key": model_key, "self_test": test})
            self._emit("model.status", await self.get_status())
            if self.on_ready is not None:
                await self.on_ready()
        except ModelError as exc:
            if self._cancel_event is not None and self._cancel_event.is_set():
                self.download.update({"active": False, "phase": "cancelled", "speed_bps": 0.0})
                self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
                self.last_error = None
                self._emit("model.progress", dict(self.download))
                self._emit("model.status", await self.get_status())
                return
            self.download.update({"active": False, "phase": "error"})
            self.state = "error"
            self.last_error = exc.message
            self._emit("model.error", {"message": exc.message})
            self._emit("model.status", await self.get_status())
        except asyncio.CancelledError:
            await self._stop_server_locked()
            self.download.update({"active": False, "phase": "cancelled", "cancellable": True, "speed_bps": 0.0})
            self.state = "stopped" if (self.active_model_path() and self.find_binary()) else "not_installed"
            self._emit("model.progress", dict(self.download))
            self._emit("model.status", await self.get_status())
            raise
        except Exception as exc:
            self.download.update({"active": False, "phase": "error", "speed_bps": 0.0})
            self.state = "error"
            self.last_error = str(exc)[:200]
            self._emit("model.error", {"message": self.last_error})
            self._emit("model.status", await self.get_status())

    async def run_self_test(self) -> dict[str, Any]:
        import re as _re

        from .translator import BatchItem, TranslationEngine

        sample = "The results show that our method improves accuracy by 12.5% [1], see https://doi.org/10.1000/xyz123."
        protected = protect_text(sample)
        cfg_model = self.settings.get_group("model")
        start = time.monotonic()
        try:
            if self.provider_override is not None:
                provider = self.provider_override
            else:
                if self.settings.get_group("model")["provider"] in ("ollama", "external_api"):
                    ok, msg = await self.ensure_available_for_worker()
                    if not ok:
                        return {"ok": False, "message": msg}
                provider = self.get_translation_provider()
            engine = TranslationEngine(provider, prompt_profile=self.active_prompt_profile())
            outputs, failures = await engine.translate_batch(
                [BatchItem(sentence_id="self-test", source_text=sample, kind="paragraph")],
                style=self.settings.get_group("translation").get("style", "academic"),
                provider_settings=self.settings.get_group("model"),
            )
            restored = outputs[0].translation if outputs else ""
            ok = (
                not failures
                and len(_re.findall(r"[\u4e00-\u9fff]", restored)) >= 3
                and "12.5" in restored
                and "10.1000/xyz123" in restored
            )
            msg = "模型自检通过" if ok else (
                failures.get("self-test") or "模型返回的译文未通过中文、数值或 DOI 完整性检查，请重试。"
            )
            self.self_test_result = {
                "ok": ok,
                "message": msg,
                "sample_source": sample,
                "sample_zh": restored,
                "latency_ms": int((time.monotonic() - start) * 1000),
                "memory_mb": self.process_rss_mb(),
                "tested_at": utc_now(),
            }
            if ok:
                current_key = (
                    str(self.active_model_path())
                    if cfg_model.get("custom_model_path")
                    else cfg_model["model_key"]
                )
                self.settings.save_model_field("verified_model_key", current_key)
                self.settings.save_model_field("verified_at", self.self_test_result["tested_at"])
            return self.self_test_result
        except ModelError as exc:
            self.self_test_result = {
                "ok": False,
                "message": exc.message,
                "sample_source": sample,
                "sample_zh": "",
                "latency_ms": int((time.monotonic() - start) * 1000),
                "memory_mb": self.process_rss_mb(),
                "tested_at": utc_now(),
            }
            return self.self_test_result
        except Exception as exc:
            self.self_test_result = {
                "ok": False,
                "message": f"自检输出格式异常：{str(exc)[:120]}，可重试测试。",
                "sample_source": sample,
                "sample_zh": "",
                "latency_ms": int((time.monotonic() - start) * 1000),
                "memory_mb": self.process_rss_mb(),
                "tested_at": utc_now(),
            }
            return self.self_test_result
