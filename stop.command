#!/usr/bin/env bash
cd "$(dirname "$0")"
bash scripts/stop.sh
echo ""
read -r -p "按回车关闭窗口…" _ || true
