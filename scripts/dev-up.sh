#!/usr/bin/env bash
# Start the full LeadForge local stack in the background:
#   Postgres + SearXNG (Docker), Firecrawl Local (if installed), API, dashboard.
# Safe to re-run: anything already listening is left alone.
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
POSTGRES_PORT="${POSTGRES_PORT:-5433}"
SEARXNG_PORT="${SEARXNG_PORT:-8888}"
FIRECRAWL_PORT="${FIRECRAWL_LOCAL_PORT:-3002}"
DATABASE_URL="${DATABASE_URL:-postgresql+psycopg://leadforge:leadforge@localhost:5433/leadforge}"
SEARXNG_URL="${SEARXNG_URL:-http://localhost:${SEARXNG_PORT}}"
ADMIN_API_KEY="${ADMIN_API_KEY:-}"

LOG_DIR="$ROOT/.artifacts/logs"
RUN_DIR="$ROOT/.artifacts/run"
mkdir -p "$LOG_DIR" "$RUN_DIR"

port_up() { lsof -nP -iTCP:"$1" -sTCP:LISTEN -t >/dev/null 2>&1; }

wait_for() { # wait_for <seconds> <label> <command...>
  local timeout="$1" label="$2"
  shift 2
  local i
  for ((i = 0; i < timeout; i++)); do
    if "$@" >/dev/null 2>&1; then return 0; fi
    sleep 1
  done
  echo "  FAIL  $label not ready after ${timeout}s" >&2
  return 1
}

http_ok() { curl -fsS -o /dev/null --max-time 2 "$1"; }
http_any() { curl -s -o /dev/null --max-time 2 "$1"; } # any HTTP reply, including 404

title() { printf '\n\033[1m%s\033[0m\n' "$*"; }
ok() { printf '  ok    %s\n' "$*"; }
skip() { printf '  --    %s\n' "$*"; }

title "LeadForge stack"

# 1. Containers ---------------------------------------------------------------
if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  if ! docker inspect ld-postgres >/dev/null 2>&1 || ! docker inspect ld-searxng >/dev/null 2>&1; then
    docker compose up -d postgres searxng >/dev/null
  else
    docker start ld-postgres ld-searxng >/dev/null 2>&1 || true
  fi
  wait_for 30 "postgres" docker exec ld-postgres pg_isready -U leadforge -q || {
    echo "  hint: check 'docker logs ld-postgres'" >&2
    exit 1
  }
  ok "postgres :${POSTGRES_PORT} (ld-postgres)"
  wait_for 30 "searxng" http_ok "http://127.0.0.1:${SEARXNG_PORT}/" || {
    echo "  hint: check 'docker logs ld-searxng'" >&2
    exit 1
  }
  ok "searxng :${SEARXNG_PORT} (ld-searxng)"
else
  echo "  FAIL  Docker is not running - start Docker Desktop first." >&2
  exit 1
fi

# 2. Firecrawl Local (optional; v2 API only, no web UI) ----------------------
if port_up "$FIRECRAWL_PORT"; then
  skip "firecrawl-local :${FIRECRAWL_PORT} already running"
else
  FIRECRAWL_BIN="$(command -v firecrawl-local 2>/dev/null || true)"
  if [[ -z "$FIRECRAWL_BIN" && -x "$HOME/.cargo/bin/firecrawl-local" ]]; then
    FIRECRAWL_BIN="$HOME/.cargo/bin/firecrawl-local"
  fi
  if [[ -n "$FIRECRAWL_BIN" ]]; then
    FIRECRAWL_CLOUD=off nohup "$FIRECRAWL_BIN" serve --port "$FIRECRAWL_PORT" \
      >"$LOG_DIR/firecrawl.log" 2>&1 </dev/null &
    echo $! >"$RUN_DIR/firecrawl.pid"
    if wait_for 30 "firecrawl-local" http_any "http://127.0.0.1:${FIRECRAWL_PORT}/"; then
      ok "firecrawl-local :${FIRECRAWL_PORT} (v2 API only - root 404 is normal)"
    else
      skip "firecrawl-local did not start (optional) - see .artifacts/logs/firecrawl.log"
    fi
  else
    skip "firecrawl-local not installed (optional)"
  fi
fi

# 3. API ----------------------------------------------------------------------
if port_up "$API_PORT"; then
  skip "api :${API_PORT} already running"
else
  (
    cd "$ROOT/backend"
    DATABASE_URL="$DATABASE_URL" \
      ADMIN_API_KEY="$ADMIN_API_KEY" \
      SEARXNG_URL="$SEARXNG_URL" \
      FIRECRAWL_LOCAL_URL="http://127.0.0.1:${FIRECRAWL_PORT}" \
      nohup .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "$API_PORT" \
      >"$LOG_DIR/api.log" 2>&1 </dev/null &
    echo $! >"$RUN_DIR/api.pid"
  )
  if ! wait_for 30 "api" http_ok "http://127.0.0.1:${API_PORT}/api/health"; then
    tail -n 25 "$LOG_DIR/api.log" >&2 || true
    exit 1
  fi
  ok "api :${API_PORT}"
fi

# 4. Dashboard ----------------------------------------------------------------
if port_up "$WEB_PORT"; then
  skip "web :${WEB_PORT} already running"
else
  if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
    echo "  installing frontend dependencies..."
    (cd "$ROOT/frontend" && npm install --no-audit --no-fund) >"$LOG_DIR/web-install.log" 2>&1 || {
      tail -n 25 "$LOG_DIR/web-install.log" >&2
      exit 1
    }
  fi
  if [[ ! -f "$ROOT/frontend/.next/BUILD_ID" ]]; then
    echo "  building dashboard (first run only)..."
    (cd "$ROOT/frontend" && LEADFORGE_API_URL="http://127.0.0.1:${API_PORT}" npm run build) \
      >"$LOG_DIR/web-build.log" 2>&1 || {
      tail -n 25 "$LOG_DIR/web-build.log" >&2
      exit 1
    }
  fi
  (
    cd "$ROOT/frontend"
    LEADFORGE_API_URL="http://127.0.0.1:${API_PORT}" \
      ADMIN_API_KEY="$ADMIN_API_KEY" \
      nohup npm run start -- -p "$WEB_PORT" >"$LOG_DIR/web.log" 2>&1 </dev/null &
    echo $! >"$RUN_DIR/web.pid"
  )
  if ! wait_for 30 "web" http_ok "http://127.0.0.1:${WEB_PORT}/"; then
    tail -n 25 "$LOG_DIR/web.log" >&2 || true
    exit 1
  fi
  ok "web :${WEB_PORT}"
fi

title "Ready"
cat <<EOF
  Dashboard   http://localhost:${WEB_PORT}
  Job hunt    http://localhost:${WEB_PORT}/job-hunt
  API docs    http://127.0.0.1:${API_PORT}/docs
  SearXNG     http://localhost:${SEARXNG_PORT}
  Firecrawl   http://127.0.0.1:${FIRECRAWL_PORT}  (v2 API only; root 404 is normal)
  Logs        .artifacts/logs/{api,web,firecrawl}.log
  Status      ./scripts/dev-status.sh
  Stop        ./scripts/dev-down.sh   (add --all to stop Postgres + SearXNG too)
EOF
