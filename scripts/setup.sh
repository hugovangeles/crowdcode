#!/usr/bin/env bash
# CrowdCode one-shot install (macOS / Linux / WSL). Safe to run again: finished steps are skipped.
#
#   scripts/setup.sh            # install or update everything
#   scripts/setup.sh --no-seed  # skip the demo organisation, project and accounts
#
# What it installs, all inside this folder:
#   1. backend: Python venv, requirements, database migrations (data/crowdcode.db)
#   2. CrowdCode's coding engine, pinned to a tested version, under .crowdcode/engine
#      (built on opencode, MIT licensed: see THIRD_PARTY_NOTICES.md)
#   3. frontend: npm packages
#   4. .env from .env.example when there is none
# Then start it with scripts/start.sh. Works with the macOS system bash 3.2.
set -euo pipefail

ENGINE_VERSION="1.19.6"   # keep in step with backend/app/core/engine.py
SEED=1
for arg in "$@"; do
  case "$arg" in
    --no-seed) SEED=0 ;;
    -h|--help) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

step() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }
ok()   { printf '    \033[32m✓\033[0m %s\n' "$1"; }
die()  { printf '    \033[31m✗\033[0m %s\n' "$1" >&2; exit 1; }

step "Checking requirements"
PY=""
for cand in python3.13 python3.12 python3; do
  if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
    PY="$cand"; break
  fi
done
[ -n "$PY" ] || die "Python 3.12 or newer is required (https://www.python.org/downloads/)."
ok "Python: $($PY --version)"
command -v node >/dev/null 2>&1 || die "Node.js 20 or newer is required (https://nodejs.org/)."
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
[ "$NODE_MAJOR" -ge 20 ] || die "Node.js 20 or newer is required (found $(node --version))."
ok "Node.js: $(node --version)"
command -v git >/dev/null 2>&1 || die "Git is required."
ok "Git: $(git --version | awk '{print $3}')"

step "Backend"
[ -x backend/.venv/bin/python ] || "$PY" -m venv backend/.venv
backend/.venv/bin/pip install -q --upgrade pip
backend/.venv/bin/pip install -q -r backend/requirements.txt
ok "Python packages installed"
mkdir -p data
(cd backend && .venv/bin/alembic upgrade head >/dev/null)
ok "Database up to date (data/crowdcode.db)"
if [ "$SEED" = 1 ]; then
  (cd backend && .venv/bin/python -m app.seed >/dev/null)
  ok "Demo organisation, project and accounts ready"
fi

step "Coding engine ($ENGINE_VERSION)"
ENGINE_DIR=".crowdcode/engine"
ENGINE_BIN="$ENGINE_DIR/node_modules/.bin/opencode"
CURRENT=""
[ -x "$ENGINE_BIN" ] && CURRENT="$("$ENGINE_BIN" --version 2>/dev/null || true)"
if [ "$CURRENT" = "$ENGINE_VERSION" ]; then
  ok "Already installed"
else
  mkdir -p "$ENGINE_DIR"
  [ -f "$ENGINE_DIR/package.json" ] || printf '{\n  "name": "crowdcode-engine",\n  "private": true\n}\n' > "$ENGINE_DIR/package.json"
  npm install --prefix "$ENGINE_DIR" --no-audit --no-fund --save-exact "opencode-ai@$ENGINE_VERSION" >/dev/null
  [ "$("$ENGINE_BIN" --version 2>/dev/null)" = "$ENGINE_VERSION" ] || die "The coding engine did not install correctly."
  ok "Installed under $ENGINE_DIR"
fi

step "Frontend"
(cd frontend && npm install --no-audit --no-fund >/dev/null)
ok "npm packages installed"

step "Settings"
if [ -f .env ]; then
  ok ".env already exists (left as is)"
else
  cp .env.example .env
  ok "Created .env from .env.example"
fi

printf '\n\033[1mCrowdCode is installed.\033[0m Start it with:\n\n    scripts/start.sh\n\n'
printf 'Then open http://localhost:3000 and add a model key under LLM Provision.\n'
