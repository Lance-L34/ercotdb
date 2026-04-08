#!/usr/bin/env bash
set -euo pipefail

echo "=== ERCOT Dashboard setup ==="

if ! command -v python3 &>/dev/null; then
  echo "ERROR: python3 not found." >&2
  exit 1
fi

PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
echo "Python $PY_VER detected"

# ── Install pip if missing ────────────────────────────────────────────────────
if ! python3 -m pip --version &>/dev/null 2>&1; then
  echo "Installing pip…"
  curl -sS https://bootstrap.pypa.io/get-pip.py -o /tmp/get-pip.py
  python3 /tmp/get-pip.py --break-system-packages
fi

# ── Try venv first; fall back to --user install ───────────────────────────────
if python3 -m venv --help &>/dev/null 2>&1; then
  echo "Creating virtual environment…"
  python3 -m venv .venv
  source .venv/bin/activate
  pip install --quiet -r requirements.txt
  echo "Packages installed in .venv"
  UVICORN_CMD=".venv/bin/uvicorn"
else
  echo "python3-venv not available — installing packages with --user…"
  echo "  (to use a venv later: sudo apt install python3-venv)"
  python3 -m pip install --quiet --user --break-system-packages -r requirements.txt
  echo "Packages installed to ~/.local"
  UVICORN_CMD="$HOME/.local/bin/uvicorn"
fi

# ── Copy .env ─────────────────────────────────────────────────────────────────
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo ".env created — edit it to add your ERCOT API key (optional)"
fi

echo ""
echo "=== Setup complete ==="
echo "Run:  ./run.sh"
echo "Then open: http://localhost:8000"
