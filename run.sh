#!/usr/bin/env bash
set -euo pipefail

# Activate venv if it exists
if [ -f ".venv/bin/activate" ]; then
  source .venv/bin/activate
  UVICORN="uvicorn"
else
  # Fallback: user-installed uvicorn
  UVICORN="${HOME}/.local/bin/uvicorn"
fi

HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"

echo "Starting ERCOT Dashboard on http://${HOST}:${PORT}"
exec "$UVICORN" app:app --host "$HOST" --port "$PORT" --reload
