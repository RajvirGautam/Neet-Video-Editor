#!/usr/bin/env bash
# One-time setup on macOS or Linux: Python venv, then ffmpeg + whisper.cpp + the model, then a check.
# Safe to run again (it skips what is already there, and resumes an interrupted model download).
set -euo pipefail
cd "$(dirname "$0")"

pick_python() {
  for py in python3.12 python3.13 python3.11 python3.10 python3; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys, venv, ensurepip; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)' 2>/dev/null; then
      echo "$py"; return 0
    fi
  done
  return 1
}

PY=$(pick_python || true)
if [ -z "$PY" ]; then
  if [ "$(uname)" = "Darwin" ] && command -v brew >/dev/null 2>&1; then
    echo "Installing Python 3.12 with Homebrew…"; brew install python@3.12; PY=$(pick_python)
  else
    echo "Python 3.10–3.13 is needed. macOS: install Homebrew (https://brew.sh) and run this again."
    echo "Linux: sudo apt install python3.12 python3.12-venv   (or your distro's equivalent)"; exit 1
  fi
fi
echo "Using $($PY --version) ($PY)"

if [ ! -x .venv/bin/python ]; then "$PY" -m venv .venv; fi
.venv/bin/python -m pip install --quiet --upgrade pip
.venv/bin/python -m pip install --quiet -r requirements.txt
chmod +x fp worker.command 2>/dev/null || true
[ -f config/settings.local.json ] || echo '{}' > config/settings.local.json

.venv/bin/python -m fanpages setup
echo
echo "Ready. Next: edit config/settings.local.json (data_dir, footage_roots, machine_name) if this machine"
echo "shares work with others, then double-click worker.command or run:  ./fp worker --loop"
