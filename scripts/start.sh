#!/usr/bin/env bash
# One-click launcher for Academic Translator on macOS.
# Usage:
#   ./start.sh                 # foreground, auto-opens browser
#   ./start.sh --daemon        # background service with PID file and log file
#   ./start.sh --no-browser    # do not open browser automatically
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT_DIR}"

OPEN_BROWSER=1
DAEMON=0
for arg in "$@"; do
  case "${arg}" in
    --daemon|--background) DAEMON=1 ;;
    --no-browser) OPEN_BROWSER=0 ;;
    --open-browser) OPEN_BROWSER=1 ;;
  esac
done

if [ "$(uname -s)" != "Darwin" ]; then
  echo "错误：Academic Translator 第一版仅支持 macOS。"
  exit 1
fi

echo "============================================"
echo "  Academic Translator — 本地学术双语阅读"
echo "============================================"

# 1. Python environment bootstrap
VENV_PY="${ROOT_DIR}/.venv/bin/python"
if [ ! -x "${VENV_PY}" ]; then
  echo "[1/5] 正在创建本地 Python 虚拟环境 (.venv)…"
  python3 -m venv "${ROOT_DIR}/.venv"
fi

if ! "${VENV_PY}" -c "import fastapi, pymupdf, httpx, docx, psutil, rapidocr_onnxruntime" >/dev/null 2>&1; then
  echo "[2/5] 正在安装后端依赖（首次需要联网下载依赖包，默认优先国内镜像）…"
  # Domestic-first PyPI mirrors with automatic fallback to official PyPI.
  PIP_INDEXES=(
    "https://mirrors.aliyun.com/pypi/simple/"
    "https://pypi.tuna.tsinghua.edu.cn/simple/"
    "https://pypi.org/simple/"
  )
  PIP_OK=0
  for IDX in "${PIP_INDEXES[@]}"; do
    echo "  尝试软件源: ${IDX}"
    if command -v uv >/dev/null 2>&1; then
      if uv pip install --python "${VENV_PY}" --index-url "${IDX}" -r "${ROOT_DIR}/backend/requirements.txt"; then
        PIP_OK=1; break
      fi
    else
      "${VENV_PY}" -m pip install --index-url "${IDX}" --upgrade pip || true
      if "${VENV_PY}" -m pip install --index-url "${IDX}" -r "${ROOT_DIR}/backend/requirements.txt"; then
        PIP_OK=1; break
      fi
    fi
  done
  if [ "${PIP_OK}" -ne 1 ]; then
    echo "错误：所有 PyPI 软件源均安装失败，请检查网络连接后重试。" >&2
    exit 1
  fi
else
  echo "[2/5] 后端依赖已就绪。"
fi

# 2. Frontend build bootstrap
NODE_AVAILABLE=0
if command -v npm >/dev/null 2>&1; then
  NODE_AVAILABLE=1
fi

if [ ! -f "${ROOT_DIR}/frontend/dist/index.html" ] || find "${ROOT_DIR}/frontend/src" "${ROOT_DIR}/frontend/package.json" -newer "${ROOT_DIR}/frontend/dist/index.html" 2>/dev/null | head -n 1 | grep -q .; then
  if [ "${NODE_AVAILABLE}" -eq 1 ]; then
    echo "[3/5] 正在安装前端依赖并构建界面…"
    if [ ! -d "${ROOT_DIR}/frontend/node_modules" ]; then
      if [ -f "${ROOT_DIR}/frontend/package-lock.json" ]; then
        npm --prefix "${ROOT_DIR}/frontend" ci
      else
        npm --prefix "${ROOT_DIR}/frontend" install
      fi
    fi
    npm --prefix "${ROOT_DIR}/frontend" run build
  elif [ ! -f "${ROOT_DIR}/frontend/dist/index.html" ]; then
    echo "错误：未找到已构建的前端界面且系统未安装 Node.js/npm。"
    echo "请先安装 Node.js 20+ 后在项目目录运行 npm run build。"
    exit 1
  fi
else
  echo "[3/5] 前端界面已构建。"
fi

# 2.5 Reuse an already-running backend for the same data directory (never spawn duplicate models).
EXISTING_JSON="$("${VENV_PY}" "${ROOT_DIR}/scripts/instance_query.py" 2>/dev/null || echo '{}')"
EXISTING_URL="$(echo "${EXISTING_JSON}" | "${VENV_PY}" -c "import sys,json; d=json.load(sys.stdin); print(d.get('url',''))" 2>/dev/null || true)"
if [ -n "${EXISTING_URL}" ]; then
  echo "检测到同一文献库已有 Academic Translator 已在运行：${EXISTING_URL}"
  echo "将直接复用该实例（避免两个后端和模型争抢同一数据库导致卡住）。"
  if [ "${OPEN_BROWSER}" -eq 1 ]; then open "${EXISTING_URL}" || true; fi
  exit 0
fi

# 3. Resolve port (auto-pick if occupied by another app)
PREFERRED_PORT="${ACADEMIC_TRANSLATOR_PORT:-8787}"
RESOLVED_PORT="$("${VENV_PY}" - "${PREFERRED_PORT}" <<'PY'
import json, socket, sys, urllib.request

preferred = int(sys.argv[1])
def free(p):
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", p))
        s.close()
        return True
    except OSError:
        s.close()
        return False

for p in range(preferred, preferred + 30):
    if free(p):
        print(p)
        sys.exit(0)
s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()
PY
)"

# Check if an instance is already running on preferred port
EXISTING="$("${VENV_PY}" - "${PREFERRED_PORT}" <<'PY'
import json, sys, urllib.request
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/api/health", timeout=2) as r:
        d = json.loads(r.read().decode())
        print("yes" if d.get("name") == "Academic Translator" else "no")
except Exception:
    print("no")
PY
)"
if [ "${EXISTING}" = "yes" ]; then
  URL="http://127.0.0.1:${PREFERRED_PORT}"
  echo "检测到 Academic Translator 已在运行：${URL}"
  if [ "${OPEN_BROWSER}" -eq 1 ]; then open "${URL}" || true; fi
  exit 0
fi

# 4. Environment check
echo "[4/5] 正在检查本地运行环境与数据库完整性…"
ACADEMIC_TRANSLATOR_PORT="${RESOLVED_PORT}" "${VENV_PY}" "${ROOT_DIR}/scripts/doctor.py" --port "${RESOLVED_PORT}" || {
  echo "环境检查发现阻塞问题，请根据上方提示处理后重试。"
  exit 1
}

PID_DIR="${ACADEMIC_TRANSLATOR_RUNTIME_HOME:-$HOME/.academic-translator}"
mkdir -p "${PID_DIR}"
PID_FILE="${PID_DIR}/server.pid"

URL="http://127.0.0.1:${RESOLVED_PORT}"
echo "[5/5] 正在启动本地服务…"
echo "访问地址：${URL}"

if [ "${DAEMON}" -eq 1 ]; then
  LOG_FILE="${PID_DIR}/server.out.log"
  "${VENV_PY}" - "${ROOT_DIR}" "${RESOLVED_PORT}" "${LOG_FILE}" "${PID_FILE}" <<'PY'
import os, subprocess, sys
root, port, log_path, pid_path = sys.argv[1:5]
f = open(log_path, "ab", buffering=0)
cmd = [os.path.join(root, ".venv/bin/python"), "-m", "uvicorn", "app.asgi:app", "--app-dir", os.path.join(root, "backend"), "--host", "127.0.0.1", "--port", port, "--no-access-log", "--timeout-graceful-shutdown", "5"]
p = subprocess.Popen(cmd, cwd=root, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
with open(pid_path, "w") as pf:
    pf.write(str(p.pid))
PY
  for i in $(seq 1 40); do
    if curl -fsS "${URL}/api/health" >/dev/null 2>&1; then break; fi
    sleep 0.5
  done
  if curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
    echo "后台服务已启动（PID $(cat "${PID_FILE}")）。停止请运行 ./stop.sh 或 stop.command。"
    if [ "${OPEN_BROWSER}" -eq 1 ]; then open "${URL}" || true; fi
    exit 0
  else
    echo "服务启动超时，请查看日志：${LOG_FILE}"
    exit 1
  fi
else
  if [ "${OPEN_BROWSER}" -eq 1 ]; then
    (
      for i in $(seq 1 40); do
        if curl -fsS "${URL}/api/health" >/dev/null 2>&1; then
          open "${URL}" >/dev/null 2>&1 || true
          break
        fi
        sleep 0.5
      done
    ) &
  fi
  echo "按 Ctrl+C 可安全关闭应用（正在翻译的任务会自动保存断点，下次启动继续）。"
  export ACADEMIC_TRANSLATOR_PORT="${RESOLVED_PORT}"
  exec "${VENV_PY}" -m uvicorn app.asgi:app --app-dir "${ROOT_DIR}/backend" --host 127.0.0.1 --port "${RESOLVED_PORT}" --no-access-log --timeout-graceful-shutdown 5
fi
