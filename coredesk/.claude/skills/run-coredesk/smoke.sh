#!/usr/bin/env bash
# Agent tooling for Core Desk. Run from coredesk/:
#   .claude/skills/run-coredesk/smoke.sh demo   # offline: demo data + dashboard + phone drive
#   .claude/skills/run-coredesk/smoke.sh live   # paper bot on live coins (RPC stand-in) + phone drive
#   .claude/skills/run-coredesk/smoke.sh stop   # stop everything this script started
# Everything goes to $RUN (default /tmp/coredesk-run): db, logs, screenshots.
set -euo pipefail
SKILL="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUN="${RUN:-/tmp/coredesk-run}"
PORT="${PORT:-18788}"
RPC_PORT="${RPC_PORT:-18899}"
TOKEN="smoke-token-0123456789"
PY="${PY:-.venv/bin/python}"
[ -x "$PY" ] || PY="../.venv/bin/python"
[ -f main.py ] && [ -d desk ] || { echo "run this from coredesk/"; exit 2; }
# drive.cjs needs the preinstalled global Playwright; a stripped env loses NODE_PATH
node -e "require('playwright')" 2>/dev/null || export NODE_PATH="${NODE_PATH:+$NODE_PATH:}/usr/local/lib/node_modules_global:$(npm root -g 2>/dev/null)"
[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" ] && [ -d /opt/pw-browsers ] && export PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers

stop() {
  for f in "$RUN"/*.pid; do [ -e "$f" ] && kill "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; done
  # the listener is what holds the port
  (command -v lsof >/dev/null && lsof -ti:"$PORT" -sTCP:LISTEN | xargs -r kill) 2>/dev/null || true
}

wait_up() {
  for _ in $(seq 1 40); do curl -sf "http://127.0.0.1:$PORT/healthz" >/dev/null && return 0; sleep 0.5; done
  echo "dashboard did not come up; log:"; tail -20 "$RUN/bot.log"; exit 1
}

common_env() {
  export DB_PATH="$RUN/coredesk.db" FLATTEN_FLAG_PATH="$RUN/FLATTEN" PAUSE_FLAG_PATH="$RUN/PAUSE"
  export DASHBOARD_HOST=127.0.0.1 PORT="$PORT" DASHBOARD_TOKEN="$TOKEN" LIVE_TRADING=false
  export ANTHROPIC_API_KEY="" NTFY_TOPIC=""
  export COPY_WALLETS_USER_PATH="$RUN/copy_wallets_user.txt"
}

case "${1:-}" in
  demo)
    stop; rm -rf "$RUN"; mkdir -p "$RUN/shots"; common_env
    "$PY" "$SKILL/seed_demo.py"
    nohup "$PY" main.py dashboard >"$RUN/bot.log" 2>&1 & echo $! >"$RUN/bot.pid"
    wait_up
    node "$SKILL/drive.cjs" "http://127.0.0.1:$PORT" "$TOKEN" "$RUN/shots"
    ;;
  live)
    stop; rm -rf "$RUN"; mkdir -p "$RUN/shots"; common_env
    nohup "$PY" "$SKILL/rpc_standin.py" "$RPC_PORT" >"$RUN/rpc.log" 2>&1 & echo $! >"$RUN/rpc.pid"
    export SOLANA_RPC_URL="http://127.0.0.1:$RPC_PORT"
    nohup "$PY" main.py run --dashboard >"$RUN/bot.log" 2>&1 & echo $! >"$RUN/bot.pid"
    wait_up
    echo "waiting for the first coin to go through the guard (up to 3 min)..."
    for _ in $(seq 1 90); do
      "$PY" - <<PYEOF && break || sleep 2
import sqlite3, sys
c = sqlite3.connect("$RUN/coredesk.db")
sys.exit(0 if c.execute("select count(*) from events where kind='card'").fetchone()[0] else 1)
PYEOF
    done
    grep -v "HTTP Request" "$RUN/bot.log" | tail -5
    node "$SKILL/drive.cjs" "http://127.0.0.1:$PORT" "$TOKEN" "$RUN/shots"
    echo "bot keeps running (paper). Stop with: $0 stop"
    ;;
  stop) stop; echo stopped ;;
  *) echo "usage: $0 demo|live|stop"; exit 2 ;;
esac
