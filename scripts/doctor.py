#!/usr/bin/env python3
"""Environment & local service health check for Academic Translator on macOS.

Uses standard library only so it can run before dependencies are installed.
Exit code 0 = ready or only optional model missing; 1 = blocking environment issue.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def resolve_data_dir() -> Path:
    env = os.environ.get("ACADEMIC_TRANSLATOR_DATA_DIR")
    if env:
        return Path(env).expanduser().resolve()
    ptr = Path(os.environ.get("ACADEMIC_TRANSLATOR_POINTER_FILE") or (Path.home() / ".academic-translator" / "data-location.json"))
    if ptr.exists():
        try:
            d = json.loads(ptr.read_text(encoding="utf-8"))
            if d.get("data_dir"):
                return Path(d["data_dir"]).expanduser().resolve()
        except Exception:
            pass
    return Path.home() / "Library" / "Application Support" / "AcademicTranslator"


def ram_gb() -> float:
    try:
        out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=5).strip()
        return round(int(out) / (1024**3), 1)
    except Exception:
        return 0.0


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def http_health(port: int) -> dict | None:
    import urllib.request

    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Academic Translator 环境与服务检查")
    parser.add_argument("--port", type=int, default=int(os.environ.get("ACADEMIC_TRANSLATOR_PORT", "8787")))
    parser.add_argument("--strict", action="store_true", help="严格模式：要求依赖、前端构建与数据库均就绪")
    args = parser.parse_args()

    issues: list[str] = []
    warnings: list[str] = []
    checks: list[tuple[str, bool, str]] = []

    is_mac = platform.system() == "Darwin"
    checks.append(("操作系统", is_mac, f"{platform.system()} {platform.release()}（第一版支持 macOS）"))
    if not is_mac:
        issues.append("当前不是 macOS 系统。")

    arch = platform.machine()
    checks.append(("处理器架构", True, f"{arch}{'（Apple Silicon）' if arch == 'arm64' else ''}"))

    mem = ram_gb()
    checks.append(("物理内存", mem >= 6 if mem else True, f"{mem} GB" + ("（6GB 低内存优化模式）" if mem <= 6 else "")))
    if 0 < mem < 6:
        warnings.append(f"检测到内存 {mem} GB，低于 6GB；请使用最小量化模型并保持后台单任务运行。")

    py_ver = sys.version_info
    py_ok = py_ver >= (3, 11)
    checks.append(("Python 版本", py_ok, platform.python_version()))
    if not py_ok:
        issues.append("需要 Python 3.11 或更高版本。")

    venv_py = ROOT / ".venv" / "bin" / "python"
    has_venv = venv_py.is_file()
    checks.append(("项目虚拟环境 (.venv)", has_venv or not args.strict, "已创建" if has_venv else "未创建（启动脚本会自动创建）"))
    if args.strict and not has_venv:
        issues.append("缺少项目虚拟环境 .venv")

    dist_html = ROOT / "frontend" / "dist" / "index.html"
    has_dist = dist_html.is_file()
    checks.append(("前端生产构建", has_dist or not args.strict, "已构建" if has_dist else "未构建（启动脚本会自动构建）"))
    if args.strict and not has_dist:
        issues.append("前端尚未构建 frontend/dist")

    data_dir = resolve_data_dir()
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        test_file = data_dir / ".doctor-write-test"
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
        writable = True
    except Exception as exc:
        writable = False
        issues.append(f"数据目录不可写：{data_dir} ({exc})")
    checks.append(("数据目录可写", writable, str(data_dir)))

    if writable:
        free_gb = round(shutil.disk_usage(str(data_dir)).free / (1024**3), 1)
        checks.append(("磁盘剩余空间", free_gb >= 3, f"{free_gb} GB 可用（建议至少预留 5 GB）"))
        if free_gb < 5:
            warnings.append(f"磁盘剩余仅 {free_gb} GB，模型与备份需要充足空间。")

        db_file = data_dir / "academic_translator.db"
        if db_file.exists():
            try:
                conn = sqlite3.connect(str(db_file), timeout=5)
                rows = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
                conn.close()
                db_ok = rows == ["ok"]
            except Exception:
                db_ok = False
            checks.append(("SQLite 数据库完整性", db_ok, "integrity_check=ok" if db_ok else "数据库检查异常，请从 backups 恢复"))
            if not db_ok:
                issues.append("现有数据库完整性检查未通过，请使用备份恢复。")

        # Model & runtime presence: check data dir, bundled project .data cache, Homebrew, and custom settings.
        custom_bin = ""
        custom_model = ""
        if db_file.exists():
            try:
                conn = sqlite3.connect(str(db_file), timeout=5)
                row = conn.execute("SELECT value_json FROM app_settings WHERE key='model'").fetchone()
                conn.close()
                if row:
                    cfg = json.loads(row[0] or "{}")
                    custom_bin = str(cfg.get("binary_path") or "").strip()
                    custom_model = str(cfg.get("custom_model_path") or "").strip()
            except Exception:
                pass
        bundled = ROOT / ".data"
        bin_candidates = [
            data_dir / "runtime" / "llama.cpp" / "llama-server",
            bundled / "runtime" / "llama.cpp" / "llama-server",
            Path("/opt/homebrew/bin/llama-server"),
            Path("/usr/local/bin/llama-server"),
        ]
        if custom_bin and Path(custom_bin).expanduser().is_file():
            found_bin = Path(custom_bin).expanduser()
        else:
            found_bin = next((c for c in bin_candidates if c.is_file() and os.access(c, os.X_OK)), None)
            if found_bin is None:
                found_bin = Path(shutil.which("llama-server") or "")

        custom_model_ok = bool(custom_model and Path(custom_model).expanduser().is_file())
        gguf_files = list((data_dir / "models").glob("*.gguf")) if (data_dir / "models").is_dir() else []
        bundled_gguf = list((bundled / "models").glob("*.gguf")) if (bundled / "models").is_dir() else []
        has_gguf = custom_model_ok or bool(gguf_files) or bool(bundled_gguf)
        model_ok = bool(found_bin and str(found_bin)) and has_gguf
        src_note = "用户数据目录" if gguf_files or (custom_model_ok and not bundled_gguf) else "项目内置 .data 缓存"
        checks.append(("本地模型文件与运行时", True, f"已就绪（模型来源：{src_note}，无需重复安装）" if model_ok else "尚未安装（首次打开网页可一键安装）"))
        if not model_ok:
            warnings.append("本地模型或推理运行时未安装：打开应用后在首页引导点击“一键安装”即可（若已下载在其他目录可在设置中指定）。")

    running = http_health(args.port) if port_open(args.port) else None
    if running and running.get("name") == "Academic Translator":
        checks.append(("本地服务状态", True, f"正在运行（http://127.0.0.1:{args.port}）"))
    elif port_open(args.port):
        warnings.append(f"端口 {args.port} 已被其他程序占用，启动脚本将自动选择可用端口。")
    else:
        checks.append(("本地服务状态", True, f"端口 {args.port} 空闲，可启动"))

    print("\n=== Academic Translator 环境检查 ===")
    for name, ok, detail in checks:
        mark = "✓" if ok else "✗"
        print(f"  [{mark}] {name}: {detail}")
    if warnings:
        print("\n提示：")
        for w in warnings:
            print(f"  - {w}")
    if issues:
        print("\n需要解决的问题：", file=sys.stderr)
        for i in issues:
            print(f"  - {i}", file=sys.stderr)
        return 1
    print("\n检查通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
