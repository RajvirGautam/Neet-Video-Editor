#!/usr/bin/env bash
# Double-click on a Mac: transcribe everything new in this machine's footage, and keep watching.
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "Run setup.sh first."; read -r; exit 1; }
caffeinate -i .venv/bin/python -m fanpages worker --loop 2>/dev/null || .venv/bin/python -m fanpages worker --loop
