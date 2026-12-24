"""Exclusive per-data-directory backend lock preventing duplicate workers/models on one library.

Two Academic Translator backends pointed at the same data directory previously both ran recovery,
both spawned llama-server processes, and raced on tasks and Metal GPU. This guard makes only ONE
backend own a given data directory at a time, and writes `instance-info.json` so launchers and
`npm run dev` can discover and attach to an existing instance instead of spawning a second backend.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import psutil


def resolve_actual_listen_port(default_port: int) -> int:
    argv = sys.argv or []
    for i, a in enumerate(argv):
        if a == "--port" and i + 1 < len(argv):
            try:
                return int(argv[i + 1])
            except ValueError:
                pass
        if a.startswith("--port="):
            try:
                return int(a.split("=", 1)[1])
            except ValueError:
                pass
    env_p = os.environ.get("ACADEMIC_TRANSLATOR_PORT")
    if env_p:
        try:
            return int(env_p)
        except ValueError:
            pass
    return int(default_port or 8787)


def find_healthy_instance(data_dir: Path, timeout: float = 1.5) -> dict[str, Any] | None:
    """Return {pid, port, url, data_dir} if a live AT backend owns this data dir, else None."""
    info_path = Path(data_dir) / "instance-info.json"
    if not info_path.is_file():
        return None
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        port = int(info.get("port") or 0)
        if pid <= 0 or port <= 0 or not psutil.pid_exists(pid):
            return None
        proc = psutil.Process(pid)
        if proc.status() == psutil.STATUS_ZOMBIE:
            return None
        cmdline = " ".join(proc.cmdline())
        if "app.asgi:app" not in cmdline and "uvicorn" not in cmdline:
            return None
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as resp:
            h = json.loads(resp.read().decode("utf-8"))
        if h.get("ok") and h.get("name") == "Academic Translator":
            return {"pid": pid, "port": port, "url": f"http://127.0.0.1:{port}", "data_dir": str(Path(data_dir).resolve())}
    except Exception:
        return None
    return None


class InstanceLockError(RuntimeError):
    pass


class DataDirInstanceGuard:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.lock_path = self.data_dir / ".at-backend.lock"
        self.info_path = self.data_dir / "instance-info.json"
        self._fd: int | None = None
        self._port = int(os.environ.get("ACADEMIC_TRANSLATOR_PORT") or 8787)
        self.pid = os.getpid()

    def rebind_paths(self, paths) -> None:
        """Follow a live data-directory migration switch so the new directory is also locked.

        Acquires the new lock BEFORE releasing the old one; restores old state on failure.
        """
        new_root = Path(paths) if isinstance(paths, (str, Path)) else Path(paths.root)
        if new_root.resolve() == self.data_dir.resolve():
            return
        old_state = (self.data_dir, self.lock_path, self.info_path, self._fd)
        port = self._port
        old_fd = self._fd
        self.data_dir = new_root
        self.lock_path = self.data_dir / ".at-backend.lock"
        self.info_path = self.data_dir / "instance-info.json"
        self._fd = None
        try:
            if old_fd is not None:
                self.acquire(port)
            else:
                self.data_dir = old_state[0]
                self.lock_path = old_state[1]
                self.info_path = old_state[2]
                self._fd = old_fd
                return
        except Exception:
            self.data_dir, self.lock_path, self.info_path, self._fd = old_state
            raise
        # New lock held: release old lock fd and clean stale info file on old directory.
        if old_fd is not None:
            try:
                old_info = old_state[2]
                if old_info.is_file():
                    info = json.loads(old_info.read_text(encoding="utf-8"))
                    if int(info.get("pid") or 0) == self.pid:
                        old_info.unlink(missing_ok=True)
            except Exception:
                pass
            try:
                fcntl.flock(old_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(old_fd)
            except OSError:
                pass

    def acquire(self, port: int) -> None:
        self._port = int(port)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            existing = find_healthy_instance(self.data_dir)
            os.close(fd)
            if existing:
                raise InstanceLockError(
                    f"检测到同一文献库已有 Academic Translator 实例正在运行（PID {existing['pid']}，端口 {existing['port']}，{existing['url']}）。"
                    "已拒绝重复启动第二个后端，以避免两个模型争抢任务导致翻译卡住。请直接访问已有地址，或先停止已有实例。"
                ) from exc
            raise InstanceLockError(
                "检测到另一进程正持有该文献库的实例锁，已拒绝重复启动。请稍后重试或检查是否有残留的后端进程。"
            ) from exc

        # Acquired exclusive lock; stale info file can be safely overwritten.
        try:
            os.ftruncate(fd, 0)
            os.write(fd, f"{self.pid}\n".encode())
            os.fsync(fd)
        except OSError:
            pass
        self._fd = fd
        payload = {
            "pid": self.pid,
            "port": int(port),
            "data_dir": str(self.data_dir.resolve()),
            "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        tmp = self.info_path.with_suffix(f".json.tmp-{self.pid}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.info_path)

    def release(self) -> None:
        if self._fd is not None:
            try:
                if self.info_path.is_file():
                    info = json.loads(self.info_path.read_text(encoding="utf-8"))
                    if int(info.get("pid") or 0) == self.pid:
                        self.info_path.unlink(missing_ok=True)
            except Exception:
                pass
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
