#!/usr/bin/env bash
# Show which parts of the LeadForge local stack are running.
set -uo pipefail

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
POSTGRES_PORT="${POSTGRES_PORT:-5433}"
SEARXNG_PORT="${SEARXNG_PORT:-8888}"
FIRECRAWL_PORT="${FIRECRAWL_LOCAL_PORT:-3002}"

line() { # line <name> <port> [note]
  local name="$1" port="$2" note="${3:-}" state="DOWN"
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN -t >/dev/null 2>&1; then state="UP"; fi
  printf '  %-11s :%-5s %-4s %s\n' "$name" "$port" "$state" "$note"
}

printf 'LeadForge stack\n'
line postgres "$POSTGRES_PORT"
line searxng "$SEARXNG_PORT" "http://localhost:${SEARXNG_PORT}"
line firecrawl "$FIRECRAWL_PORT" "v2 API only"
line api "$API_PORT" "http://127.0.0.1:${API_PORT}/docs"
line web "$WEB_PORT" "http://localhost:${WEB_PORT}"

health="$(curl -fsS --max-time 2 "http://127.0.0.1:${API_PORT}/api/health" 2>/dev/null || true)"
if [[ -n "$health" ]]; then
  if grep -q '"status":"ok"' <<<"$health"; then
    echo "  api health: ok"
  else
    echo "  api health: degraded (some provider is down; see /api/health)"
  fi
fi
