#!/usr/bin/env bash
# Gracefully stop Academic Translator (saves all tasks and stops local model server).
set -uo pipefail

PID_DIR="${ACADEMIC_TRANSLATOR_RUNTIME_HOME:-$HOME/.academic-translator}"
PID_FILE="${PID_DIR}/server.pid"

stop_pid() {
  local pid="$1"
  if ! kill -0 "${pid}" 2>/dev/null; then
    return 0
  fi
  local cmdline
  cmdline="$(ps -p "${pid}" -o command= 2>/dev/null || true)"
  if [[ "${cmdline}" != *"uvicorn"* || "${cmdline}" != *"app.asgi:app"* ]]; then
    echo "跳过 PID ${pid}：不是 Academic Translator 服务进程。"
    return 1
  fi
  echo "正在安全关闭 Academic Translator（PID ${pid}）…"
  kill -TERM "${pid}" 2>/dev/null || true
  for i in $(seq 1 60); do
    if ! kill -0 "${pid}" 2>/dev/null; then
      echo "已安全停止，所有翻译进度已保存。"
      return 0
    fi
    sleep 0.25
  done
  echo "进程未在 15 秒内退出，正在强制结束…"
  kill -KILL "${pid}" 2>/dev/null || true
}

FOUND=0
if [ -f "${PID_FILE}" ]; then
  PID="$(cat "${PID_FILE}" 2>/dev/null || true)"
  if [ -n "${PID:-}" ] && kill -0 "${PID}" 2>/dev/null; then
    stop_pid "${PID}" && FOUND=1
  fi
  rm -f "${PID_FILE}"
fi

# Also stop any foreground uvicorn processes started from this project's .venv.
PIDS="$(pgrep -f "uvicorn app.asgi:app" || true)"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
for pid in ${PIDS}; do
  if [ "${pid}" = "$$" ]; then continue; fi
  CMDLINE="$(ps -p "${pid}" -o command= 2>/dev/null || true)"
  case "$CMDLINE" in
    *"${ROOT_DIR}"*) stop_pid "${pid}" && FOUND=1 ;;
  esac
done

# Safety check for leftover llama-server processes started from project data/runtime or user AT data dir.
AT_LLAMA="$(pgrep -f "llama-server" || true)"
for pid in ${AT_LLAMA}; do
  CMDLINE="$(ps -p "${pid}" -o command= 2>/dev/null || true)"
  case "$CMDLINE" in
    *AcademicTranslator*--api-key*|*".data/runtime/llama.cpp/llama-server"*) kill -TERM "${pid}" 2>/dev/null || true ;;
  esac
done

if [ "${FOUND}" -eq 0 ]; then
  echo "未发现正在运行的 Academic Translator 服务。"
fi
