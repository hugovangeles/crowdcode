#!/usr/bin/env bash
# One-shot setup: make CrowdCode use this machine's opencode (company gateway included).
#
#   scripts/setup-opencode.sh                       # interactive
#   scripts/setup-opencode.sh --gateway https://gw.example.com --coding-agent opencode --yes
#
# What it does (each step is skipped when already done):
#   1. installs opencode if missing (asks first)
#   2. `opencode auth login <gateway>` if no company login exists yet (the URL is never written into the repo)
#   3. backend: .venv, pip install, alembic upgrade
#   4. .env: created from .env.example; DEFAULT_LLM_PROVIDER=auto (and DEFAULT_CODING_AGENT if asked)
#   5. checks the API key env var the company config needs (e.g. OPENAI_API_KEY)
#   6. runs `python -m app.opencode_doctor --ping` and optionally switches existing projects to auto
#   7. frontend: npm install if node_modules is missing
# Works with the macOS system bash 3.2.
set -euo pipefail

GATEWAY=""
CODING_AGENT=""
ASSUME_YES=0
SWITCH_PROJECTS=""
DO_PING=1

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

while [ $# -gt 0 ]; do
  case "$1" in
    --gateway) GATEWAY="${2:-}"; shift 2 ;;
    --coding-agent) CODING_AGENT="${2:-}"; shift 2 ;;
    --switch-projects) SWITCH_PROJECTS=1; shift ;;
    --no-ping) DO_PING=0; shift ;;
    -y|--yes) ASSUME_YES=1; shift ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage 1 ;;
  esac
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND="$ROOT/backend"
PY="$BACKEND/.venv/bin/python"
bold() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
warn() { printf '\033[33m[!] %s\033[0m\n' "$*"; }
ask() {  # ask "question" -> 0 for yes
  if [ "$ASSUME_YES" = 1 ]; then return 0; fi
  local reply
  read -r -p "$1 [y/N] " reply </dev/tty || return 1
  case "$reply" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

# ---------------------------------------------------------------- 1. opencode
bold "1/7 opencode CLI"
if command -v opencode >/dev/null 2>&1; then
  echo "found $(command -v opencode) ($(opencode --version 2>/dev/null || echo '?'))"
elif ask "opencode is not installed. Install it now with the official installer (https://opencode.ai/install)?"; then
  curl -fsSL https://opencode.ai/install | bash
  export PATH="$HOME/.opencode/bin:$PATH"
  command -v opencode >/dev/null 2>&1 || warn "installed, but not on PATH yet: open a new terminal and re-run this script"
else
  warn "skipped: CrowdCode can still read your opencode config, but cannot use opencode as the coding agent"
fi

# ---------------------------------------------------------------- 2. company login
bold "2/7 company opencode login (.well-known/opencode)"
AUTH_FILE="${OPENCODE_AUTH_FILE:-${XDG_DATA_HOME:-$HOME/.local/share}/opencode/auth.json}"
has_wellknown_login() { [ -f "$AUTH_FILE" ] && grep -q '"wellknown"' "$AUTH_FILE"; }
if has_wellknown_login; then
  echo "already logged in (found a wellknown entry in $AUTH_FILE)"
else
  if [ -z "$GATEWAY" ] && [ "$ASSUME_YES" = 0 ]; then
    read -r -p "Company opencode URL (the one you use with 'opencode auth login', blank to skip): " GATEWAY </dev/tty || true
  fi
  if [ -n "$GATEWAY" ]; then
    if command -v opencode >/dev/null 2>&1; then
      opencode auth login "$GATEWAY"
    else
      warn "opencode is not installed, so CrowdCode will read $GATEWAY via OPENCODE_WELLKNOWN_URLS in .env instead"
    fi
  else
    echo "skipped: no company gateway (personal ~/.config/opencode config will still be used)"
  fi
fi

# ---------------------------------------------------------------- 3. backend
bold "3/7 backend dependencies"
PYTHON_BIN="$(command -v python3.13 || command -v python3.12 || command -v python3 || true)"
[ -n "$PYTHON_BIN" ] || { warn "Python 3.12+ is required"; exit 1; }
if [ ! -x "$PY" ]; then
  "$PYTHON_BIN" -m venv "$BACKEND/.venv"
fi
"$PY" -m pip install -q --upgrade pip
"$PY" -m pip install -q -r "$BACKEND/requirements.txt"
LOG="$(mktemp)"
(cd "$BACKEND" && .venv/bin/alembic upgrade head >"$LOG" 2>&1) || { cat "$LOG"; rm -f "$LOG"; exit 1; }
rm -f "$LOG"
echo "backend ready"

# ---------------------------------------------------------------- 4. .env
bold "4/7 .env"
ENV_FILE="$ROOT/.env"
[ -f "$ENV_FILE" ] || { cp "$ROOT/.env.example" "$ENV_FILE"; echo "created .env from .env.example"; }
set_env() {  # set_env KEY VALUE: replace or append, without sed -i portability issues
  "$PY" - "$ENV_FILE" "$1" "$2" <<'PYEOF'
import re, sys
path, key, value = sys.argv[1:4]
text = open(path, encoding="utf-8").read()
line = f"{key}={value}"
if re.search(rf"^{re.escape(key)}=.*$", text, flags=re.M):
    text = re.sub(rf"^{re.escape(key)}=.*$", lambda _m: line, text, flags=re.M)
else:
    text = text.rstrip("\n") + "\n" + line + "\n"
open(path, "w", encoding="utf-8").write(text)
PYEOF
}
set_env DEFAULT_LLM_PROVIDER auto
echo "DEFAULT_LLM_PROVIDER=auto"
if [ -n "$GATEWAY" ] && ! command -v opencode >/dev/null 2>&1; then
  set_env OPENCODE_WELLKNOWN_URLS "$GATEWAY"   # .env is gitignored: the URL stays on this machine
fi
if [ -z "$CODING_AGENT" ] && command -v opencode >/dev/null 2>&1 && ask "Use opencode as the coding agent for new projects?"; then
  CODING_AGENT=opencode
fi
if [ -n "$CODING_AGENT" ]; then
  set_env DEFAULT_CODING_AGENT "$CODING_AGENT"
  echo "DEFAULT_CODING_AGENT=$CODING_AGENT"
fi

# ---------------------------------------------------------------- 5. credentials
bold "5/7 API key environment variables"
NEEDED="$(cd "$BACKEND" && "$PY" -c '
from app.agent_platform.opencode_config import load_layered_config
from app.agents.coding_agents import ADAPTER_REGISTRY
print(" ".join(ADAPTER_REGISTRY["opencode"]._needed_env(load_layered_config(None))))
' 2>/dev/null || true)"
RC_FILE="$HOME/.zshrc"; case "${SHELL:-}" in */bash) RC_FILE="$HOME/.bashrc" ;; esac
for name in $NEEDED; do
  if [ -n "${!name:-}" ]; then
    echo "$name is set"
    continue
  fi
  warn "$name is not set in this shell; the company config reads the API key from it"
  if [ "$ASSUME_YES" = 0 ] && ask "Enter it now and add 'export $name=...' to $RC_FILE (only this machine)?"; then
    read -r -s -p "$name: " value </dev/tty; echo
    if [ -n "$value" ]; then
      printf '\nexport %s=%q\n' "$name" "$value" >> "$RC_FILE"
      export "$name=$value"
      echo "saved to $RC_FILE"
    fi
  fi
done

# ---------------------------------------------------------------- 6. doctor
bold "6/7 check"
DOCTOR_ARGS=""
[ "$DO_PING" = 1 ] && DOCTOR_ARGS="--ping"
if [ -z "$SWITCH_PROJECTS" ] && [ "$ASSUME_YES" = 0 ] && ask "Switch existing projects (not tutorials) from the local analyzer to auto?"; then
  SWITCH_PROJECTS=1
fi
[ -n "$SWITCH_PROJECTS" ] && DOCTOR_ARGS="$DOCTOR_ARGS --switch-projects"
DOCTOR_OK=1
# shellcheck disable=SC2086
(cd "$BACKEND" && "$PY" -m app.opencode_doctor $DOCTOR_ARGS) || DOCTOR_OK=0

# ---------------------------------------------------------------- 7. frontend
bold "7/7 frontend"
if [ -d "$ROOT/frontend/node_modules" ]; then
  echo "node_modules present"
elif command -v npm >/dev/null 2>&1; then
  (cd "$ROOT/frontend" && npm install --silent)
else
  warn "npm not found: install Node.js 20+ and run 'npm install' in frontend/"
fi

bold "Done"
cat <<EOF
Start (or restart) CrowdCode from a shell where the API key variable is set:
  cd "$BACKEND" && .venv/bin/python -m app.seed && .venv/bin/uvicorn app.main:app --port 8000
  cd "$ROOT/frontend" && npm run dev
Re-check any time:  cd backend && .venv/bin/python -m app.opencode_doctor --ping
EOF
[ "$DOCTOR_OK" = 1 ] || { warn "the check above found problems: fix the [!!] lines, then re-run this script"; exit 1; }
