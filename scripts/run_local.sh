#!/usr/bin/env bash
# 本地启动（macOS / Linux / WSL）。需要 Python 3.12。
# 用法：./scripts/run_local.sh            默认 8080 端口
#       PORT=9000 ./scripts/run_local.sh
#       WEIYU_ACCESS_CODE=羽毛球 ./scripts/run_local.sh   试试口令模式
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  python3.12 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -e ".[dev]"
fi

PORT="${PORT:-8080}"
IP=$( (hostname -I 2>/dev/null || ipconfig getifaddr en0 2>/dev/null || true) | awk '{print $1}')
echo "本机打开：     http://127.0.0.1:${PORT}"
[ -n "${IP}" ] && echo "手机（同一 Wi-Fi）：http://${IP}:${PORT}"
echo "手机和电脑连同一个 Wi-Fi 即可访问；防火墙若拦截，请放行这个端口。"
PORT="${PORT}" exec .venv/bin/python -m weiyu.server
