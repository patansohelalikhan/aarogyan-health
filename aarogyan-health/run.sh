#!/usr/bin/env bash
cd "$(dirname "$0")/backend" || exit 1
command -v python3 >/dev/null || { echo "Install Python 3 from python.org first"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
. .venv/bin/activate
pip install -q -r requirements.txt || exit 1
(sleep 2; (open http://localhost:8000 || xdg-open http://localhost:8000) >/dev/null 2>&1) &
python -m uvicorn main:app --port 8000
