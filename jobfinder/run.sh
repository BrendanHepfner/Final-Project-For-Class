#!/usr/bin/env bash
# JobFinder launcher for macOS/Linux: sets up a virtual environment on first run, then starts the app.
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  echo "First run: creating virtual environment..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
fi
echo "Starting JobFinder at http://localhost:8765 (Ctrl+C to stop)"
( sleep 2; (open http://localhost:8765 2>/dev/null || xdg-open http://localhost:8765 2>/dev/null || true) ) &
exec .venv/bin/python -m uvicorn app.main:app --port 8765
