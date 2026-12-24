#!/usr/bin/env python3
"""Stdlib-only helper to discover an already-running backend for the target data directory."""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path


def resolve_data_dir() -> Path:
    env = os.environ.get("ACADEMIC_TRANSLATOR_DATA_DIR")
    if env:
        return Path(env).expanduser().resolve()
    ptr = Path(os.environ.get("ACADEMIC_TRANSLATOR_POINTER_FILE") or (Path.home() / ".academic-translator" / "data-location.json"))
    if ptr.is_file():
        try:
            d = json.loads(ptr.read_text(encoding="utf-8"))
            if d.get("data_dir"):
                return Path(d["data_dir"]).expanduser().resolve()
        except Exception:
            pass
    return Path.home() / "Library" / "Application Support" / "AcademicTranslator"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def find_existing() -> dict:
    data_dir = resolve_data_dir()
    info_path = data_dir / "instance-info.json"
    if not info_path.is_file():
        return {}
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        pid = int(info.get("pid") or 0)
        port = int(info.get("port") or 0)
        if pid <= 0 or port <= 0 or not pid_alive(pid):
            return {}
        # Verify PID is an AT uvicorn process (avoid reusing stale port after PID recycle).
        cmd_path = Path(f"/proc/{pid}/cmdline")
        if cmd_path.exists():
            cmd = cmd_path.read_bytes().replace(b"\x00", b" ").decode(errors="ignore")
        else:
            import subprocess
            cmd = subprocess.check_output(["ps", "-p", str(pid), "-o", "command="], text=True, timeout=2)
        if "app.asgi:app" not in cmd and "uvicorn" not in cmd:
            return {}
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as resp:
            h = json.loads(resp.read().decode("utf-8"))
        if h.get("ok") and h.get("name") == "Academic Translator":
            return {"pid": pid, "port": port, "url": f"http://127.0.0.1:{port}"}
    except Exception:
        return {}
    return {}


if __name__ == "__main__":
    print(json.dumps(find_existing()))
