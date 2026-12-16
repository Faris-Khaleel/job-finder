#!/usr/bin/env bash
# Stop the local LeadForge processes started by scripts/dev-up.sh.
# Usage: ./scripts/dev-down.sh [--all]
#   --all   also stop the ld-postgres and ld-searxng containers
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-3000}"
FIRECRAWL_PORT="${FIRECRAWL_LOCAL_PORT:-3002}"
RUN_DIR="$ROOT/.artifacts/run"

stop_pidfile() {
  local pidfile="$RUN_DIR/$1.pid"
  if [[ -f "$pidfile" ]]; then
    local pid
    pid="$(cat "$pidfile")"
    kill "$pid" 2>/dev/null || true
    rm -f "$pidfile"
  fi
}

stop_port() {
  local pids
  pids="$(lsof -nP -tiTCP:"$1" -sTCP:LISTEN 2>/dev/null || true)"
  if [[ -n "$pids" ]]; then
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
  fi
}

stop_pidfile api
stop_port "$API_PORT"
stop_pidfile web
stop_port "$WEB_PORT"
stop_pidfile firecrawl
stop_port "$FIRECRAWL_PORT"
echo "stopped api, web and firecrawl-local"

if [[ "${1:-}" == "--all" || "${1:-}" == "--containers" ]]; then
  docker stop ld-postgres ld-searxng >/dev/null 2>&1 || true
  echo "stopped containers ld-postgres, ld-searxng"
else
  echo "containers kept running (use --all to stop Postgres + SearXNG too)"
fi
