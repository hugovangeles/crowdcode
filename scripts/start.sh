#!/usr/bin/env bash
# Start CrowdCode: backend on :8000, frontend on :3000. Ctrl+C stops both.
# Run scripts/setup.sh first. Works with the macOS system bash 3.2.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

[ -x backend/.venv/bin/uvicorn ] || { echo "Run scripts/setup.sh first." >&2; exit 1; }
[ -d frontend/node_modules ] || { echo "Run scripts/setup.sh first." >&2; exit 1; }

(cd backend && .venv/bin/alembic upgrade head >/dev/null)

mkdir -p data/logs
(cd backend && exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000) > data/logs/backend.log 2>&1 &
BACKEND=$!
(cd frontend && exec npm run dev) > data/logs/frontend.log 2>&1 &
FRONTEND=$!
trap 'kill $BACKEND $FRONTEND 2>/dev/null; wait 2>/dev/null; echo; echo "CrowdCode stopped."' INT TERM EXIT

for _ in $(seq 1 60); do
  if curl -fs http://127.0.0.1:8000/health >/dev/null 2>&1 && curl -fs -o /dev/null http://localhost:3000 2>/dev/null; then
    printf '\nCrowdCode is running: http://localhost:3000\n(logs in data/logs; Ctrl+C to stop)\n'
    break
  fi
  sleep 1
done
wait
