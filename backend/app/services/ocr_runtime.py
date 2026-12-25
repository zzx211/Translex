"""On-demand downloadable OCR Python runtime (RapidOCR det/rec ONNX) stored in the DATA directory.

Never bundled into the .app and never touches the user's global Python / project .venv:
- Installs `rapidocr-onnxruntime==1.4.4` (with prebuilt wheels only: onnxruntime, opencv-python, shapely, pyclipper)
  into `<data_dir>/runtime/ocr-python` via an isolated staging directory + atomic swap.
- Uses embedded Python's pip when available; on bare uv venvs without pip, bootstraps a pure-Python pip wheel
  on PYTHONPATH via zipimport (no external tools required on a fresh Mac).
- Appends the install dir to `sys.path` at backend startup and right after installation so OCR code imports
  `rapidocr_onnxruntime` transparently once installed. Until the user downloads it, OCR stays disabled silently.
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import json
import logging
import os
import platform
import shutil
import signal
import sys
from pathlib import Path
from typing import Any

import httpx

from ..utils import utc_now
from .download_sources import PYPI_SIMPLE_MIRRORS

logger = logging.getLogger(__name__)

OCR_PACKAGE_SPEC = "rapidocr-onnxruntime==1.4.4"
MARKER_NAME = ".install-ok.json"


class OCRRuntimeService:
    def __init__(self, paths):
        self.paths = paths
        self._task: asyncio.Task | None = None
        self._cancel_event: asyncio.Event | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._state: dict[str, Any] = {
            "active": False,
            "phase": "",
            "percent": 0.0,
            "message": "",
            "error": "",
        }

    def rebind_paths(self, new_paths) -> None:
        self.paths = new_paths

    @property
    def site_dir(self) -> Path:
        return self.paths.runtime_dir / "ocr-python"

    @property
    def staging_dir(self) -> Path:
        return self.paths.runtime_dir / ".ocr-python.staging"

    @property
    def cache_dir(self) -> Path:
        return self.paths.runtime_dir / "pip-cache"

    def is_installed(self) -> bool:
        marker = self.site_dir / MARKER_NAME
        if not marker.is_file():
            return False
        if not (self.site_dir / "rapidocr_onnxruntime").is_dir() or not (self.site_dir / "onnxruntime").is_dir():
            return False
        try:
            meta = json.loads(marker.read_text(encoding="utf-8"))
            return meta.get("machine") == platform.machine()
        except Exception:
            return False

    def activate(self) -> bool:
        """Add data-dir OCR runtime dir to sys.path so `rapidocr_onnxruntime` is importable."""
        if not self.is_installed():
            return False
        s = str(self.site_dir)
        if s not in sys.path:
            sys.path.append(s)  # Append so embedded site-packages (numpy etc.) stay authoritative
            importlib.invalidate_caches()
            return True
        return False

    def has_rapidocr(self) -> bool:
        """True if rapidocr is importable either from embedded/venv env or the user-downloaded data-dir runtime."""
        if importlib.util.find_spec("rapidocr_onnxruntime") is not None:
            return True
        if self.activate():
            return importlib.util.find_spec("rapidocr_onnxruntime") is not None
        return False

    def status(self) -> dict[str, Any]:
        active = self._task is not None and not self._task.done()
        st = dict(self._state)
        st["active"] = active
        st["installing"] = active
        return {
            "installed": self.is_installed(),
            "installing": active,
            "progress": st,
            "dir": str(self.site_dir),
            "approx_size_mb": 205,
            "package": OCR_PACKAGE_SPEC,
            "machine": platform.machine(),
        }

    def _emit(self, broker, event: str, payload: dict[str, Any]) -> None:
        if broker is not None:
            try:
                broker.publish_nowait(event, payload)
            except Exception:
                pass

    def start_install(self, broker=None) -> dict[str, Any]:
        if self._task is not None and not self._task.done():
            return {"started": True, "already_running": True}
        self._cancel_event = asyncio.Event()
        self._state = {"active": True, "phase": "preparing", "percent": 1.0, "message": "正在准备 OCR 运行库下载…", "error": ""}
        self._task = asyncio.create_task(self._run_install(self._cancel_event, broker))
        return {"started": True}

    def cancel(self) -> dict[str, Any]:
        if self._cancel_event is not None:
            self._cancel_event.set()
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except Exception:
                try:
                    proc.terminate()
                except Exception:
                    pass
        self._state.update({"message": "正在取消 OCR 运行库安装…"})
        return {"cancelled": True}

    def _base_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.pop("PYTHONHOME", None)
        env.pop("PYTHONPATH", None)
        env.update({
            "PYTHONNOUSERSITE": "1",
            "PIP_NO_INPUT": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PIP_PROGRESS_BAR": "off",
            "PIP_CACHE_DIR": str(self.cache_dir),
        })
        return env

    async def _resolve_pip_command(self, env: dict[str, str], cancel: asyncio.Event) -> list[str]:
        """Return pip command args; bootstrap a pure-python pip wheel on PYTHONPATH if pip module absent."""
        try:
            p = await asyncio.create_subprocess_exec(
                sys.executable, "-c", "import pip; print(pip.__version__)",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
            )
            out, _ = await asyncio.wait_for(p.communicate(), timeout=20)
            if p.returncode == 0 and out.strip():
                return [sys.executable, "-m", "pip"]
        except Exception:
            pass

        # No pip in interpreter: download official pure-python pip wheel and run it from zip on PYTHONPATH.
        # No pip in interpreter: bootstrap pure-python pip wheel from domestic PyPI simple mirrors (no JSON API needed).
        self._state.update({"phase": "pip_bootstrap", "percent": 2.0, "message": "正在准备内置 pip 安装器（约 2 MB，国内镜像优先）…"})
        boot_dir = self.paths.runtime_dir / "pip-bootstrap"
        boot_dir.mkdir(parents=True, exist_ok=True)
        import re as _re
        from urllib.parse import urljoin

        last_boot_err: Exception | None = None
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), follow_redirects=True) as client:
            for mirror in PYPI_SIMPLE_MIRRORS:
                if cancel.is_set():
                    raise asyncio.CancelledError()
                try:
                    page_url = urljoin(mirror, "pip/")
                    r = await client.get(page_url)
                    r.raise_for_status()
                    hrefs = _re.findall(r'href="([^"]+-py3-none-any\.whl[^"]*)"', r.text)
                    if not hrefs:
                        raise RuntimeError("镜像页未找到 pip wheel")
                    wheel_url = urljoin(page_url, hrefs[-1]).split("#")[0]
                    wheel_name = wheel_url.rsplit("/", 1)[-1]
                    wpath = boot_dir / wheel_name
                    if not wpath.is_file() or wpath.stat().st_size < 500_000:
                        async with client.stream("GET", wheel_url) as resp:
                            resp.raise_for_status()
                            with open(wpath, "wb") as wf:
                                async for chunk in resp.aiter_bytes(chunk_size=65536):
                                    if cancel.is_set():
                                        raise asyncio.CancelledError()
                                    wf.write(chunk)
                    env["PYTHONPATH"] = str(wpath)
                    return [sys.executable, "-m", "pip"]
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    last_boot_err = exc
                    continue
        raise RuntimeError(f"无法从国内镜像或官方源获取 pip 安装器：{last_boot_err}")

    async def _run_install(self, cancel: asyncio.Event, broker=None) -> None:
        log_dir = self.paths.logs_dir
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "ocr-runtime-pip.log"
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            env = self._base_env()
            pip_cmd = await self._resolve_pip_command(env, cancel)
            if cancel.is_set():
                raise asyncio.CancelledError()

            mirror_labels = {"mirrors.aliyun.com": "阿里云 PyPI 镜像", "pypi.tuna.tsinghua.edu.cn": "清华 PyPI 镜像", "pypi.org": "PyPI 官方源"}
            rc = -1
            last_rc = -1
            for mirror_idx, mirror in enumerate(PYPI_SIMPLE_MIRRORS):
                if cancel.is_set():
                    raise asyncio.CancelledError()
                if self.staging_dir.exists():
                    await asyncio.to_thread(shutil.rmtree, self.staging_dir)
                self.staging_dir.mkdir(parents=True, exist_ok=True)

                label = next((v for k, v in mirror_labels.items() if k in mirror), mirror)
                self._state.update({
                    "phase": "download",
                    "percent": max(5.0, float(self._state.get("percent") or 5.0)) if mirror_idx == 0 else 5.0,
                    "message": f"正在通过{label}下载 OCR 运行库组件（仅存入数据目录）…",
                })
                self._emit(broker, "ocr.runtime", self.status())

                cmd = pip_cmd + [
                    "install",
                    "--index-url", mirror,
                    "--target", str(self.staging_dir),
                    "--only-binary=:all:",
                    "--no-compile",
                ]
                if sys.version_info >= (3, 13):
                    cmd.append("--ignore-requires-python")
                cmd.append(OCR_PACKAGE_SPEC)
                self._proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                    cwd=str(self.paths.runtime_dir),
                    start_new_session=True,
                )

                with open(log_path, "a" if mirror_idx > 0 else "w", encoding="utf-8") as lf:
                    lf.write(f"\n=== index {mirror} ===\n")
                    assert self._proc.stdout is not None
                    async for raw_line in self._proc.stdout:
                        line = raw_line.decode("utf-8", errors="replace").rstrip()
                        lf.write(line + "\n")
                        lf.flush()
                        if cancel.is_set():
                            break
                        low = line.lower()
                        pct = self._state["percent"]
                        msg = self._state["message"]
                        if "collecting " in low:
                            pkg_name = line.strip()[10:].split(" ")[0][:40]
                            pct = min(35.0, pct + 1.5)
                            msg = f"[{label}] 正在解析并下载依赖：{pkg_name}"
                        elif "downloading " in low or "using cached " in low:
                            fname = line.split("Downloading ", 1)[1].split()[0] if "Downloading " in line else line.split()[-1]
                            fname = fname.split("/")[-1][:46]
                            pct = min(72.0, pct + 2.2)
                            msg = f"[{label}] 正在下载组件：{fname}"
                        elif "installing collected packages" in low:
                            pct = max(pct, 78.0)
                            msg = "正在解压安装到数据目录（不修改 App 本体）…"
                        elif low.startswith("successfully installed"):
                            pct = 92.0
                            msg = "组件安装完成，正在验证导入…"
                        self._state.update({"percent": round(pct, 1), "message": msg})
                        self._emit(broker, "ocr.runtime", self.status())
                    lf.write("\n")

                if cancel.is_set():
                    self._terminate_proc_nowait()
                    try:
                        await asyncio.wait_for(self._proc.wait(), timeout=8.0)
                    except Exception:
                        pass
                    self._proc = None
                    raise asyncio.CancelledError()

                rc = await self._proc.wait()
                self._proc = None
                last_rc = rc
                if rc == 0:
                    break
                logger.info("OCR runtime pip failed on mirror %s (rc=%s), trying next mirror", mirror, rc)
                self._state.update({"message": f"{label}连接异常，自动切换下一个镜像源重试…"})

            if rc != 0:
                raise RuntimeError(f"pip 安装返回错误码 {last_rc}（已尝试国内镜像与官方源，详情见 logs/ocr-runtime-pip.log）")

            # Verify import inside a fresh child process pointing at staging dir before swapping into place.
            self._state.update({"phase": "verify", "percent": 95.0, "message": "正在验证 OCR 运行库与当前架构兼容性…"})
            self._emit(broker, "ocr.runtime", self.status())
            ver_code = (
                "import sys; sys.path.insert(0, sys.argv[1]); "
                "import rapidocr_onnxruntime, onnxruntime, cv2; "
                "print('OK', rapidocr_onnxruntime.__file__)"
            )
            vproc = await asyncio.create_subprocess_exec(
                sys.executable, "-s", "-c", ver_code, str(self.staging_dir),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=self._base_env(),
            )
            vout, verr = await asyncio.wait_for(vproc.communicate(), timeout=90)
            if vproc.returncode != 0 or b"OK" not in vout:
                raise RuntimeError(f"安装后导入验证失败：{verr.decode('utf-8', errors='replace')[-240:]}")

            (self.staging_dir / MARKER_NAME).write_text(
                json.dumps({"machine": platform.machine(), "package": OCR_PACKAGE_SPEC, "at": utc_now()}, ensure_ascii=False),
                encoding="utf-8",
            )

            def _swap() -> None:
                if self.site_dir.exists():
                    shutil.rmtree(self.site_dir)
                os.replace(self.staging_dir, self.site_dir)

            await asyncio.to_thread(_swap)
            self.activate()
            # Reset global RapidOCR singleton so next use loads freshly installed modules.
            from . import layout_service as _ls_mod

            _ls_mod._RAPID_OCR = None

            self._state = {"active": False, "phase": "done", "percent": 100.0, "message": "OCR 运行库已安装并通过自检（存于数据目录）。", "error": ""}
            self._emit(broker, "ocr.runtime", self.status())

        except asyncio.CancelledError:
            self._state = {"active": False, "phase": "cancelled", "percent": 0.0, "message": "已取消 OCR 运行库下载（已下载缓存保留，重试更快）。", "error": ""}
            await asyncio.to_thread(lambda: shutil.rmtree(self.staging_dir, ignore_errors=True))
            self._emit(broker, "ocr.runtime", self.status())
        except Exception as exc:
            self._terminate_proc_nowait()
            await asyncio.to_thread(lambda: shutil.rmtree(self.staging_dir, ignore_errors=True))
            self._state = {"active": False, "phase": "error", "percent": 0.0, "message": "OCR 运行库安装失败", "error": str(exc)[:200]}
            self._emit(broker, "ocr.runtime", self.status())
        finally:
            self._proc = None

    def _terminate_proc_nowait(self) -> None:
        p = self._proc
        if p is not None and p.returncode is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except Exception:
                try:
                    p.terminate()
                except Exception:
                    pass

    async def shutdown(self) -> None:
        if self._task is not None and not self._task.done():
            if self._cancel_event is not None:
                self._cancel_event.set()
            self._terminate_proc_nowait()
            self._task.cancel()
            try:
                await asyncio.wait_for(self._task, timeout=8.0)
            except Exception:
                pass
