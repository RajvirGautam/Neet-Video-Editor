#!/usr/bin/env bash
# The face checker's own Python environment, .venv-face (once per machine; safe to run again).
# The face gate and the avatar kit's face check use FaceNet: torch + facenet-pytorch. Those pin numpy below 2
# and Pillow below 10.3, so they never go in .venv (that would break the fan-page pipeline and Pillow's Hindi
# shaping). The gates and the kit find .venv-face by themselves. About 1 GB. Run ./setup.sh first.
set -euo pipefail
cd "$(dirname "$0")"

pick_python() {                      # torch 2.2 has wheels for Python 3.10-3.12 (not 3.13)
  for py in python3.12 python3.11 python3.10 python3; do
    if command -v "$py" >/dev/null 2>&1 &&
       "$py" -c 'import sys, venv, ensurepip; sys.exit(0 if (3,10) <= sys.version_info[:2] <= (3,12) else 1)' 2>/dev/null; then
      echo "$py"; return 0
    fi
  done
  return 1
}

PY=$(pick_python || true)
if [ -z "$PY" ]; then
  echo "Python 3.10-3.12 is needed for the face checker. macOS: brew install python@3.12; then run this again."
  exit 1
fi
echo "Using $($PY --version) ($PY)"

[ -x .venv-face/bin/python ] || "$PY" -m venv .venv-face
if .venv-face/bin/python -c 'import torch, facenet_pytorch' 2>/dev/null; then
  echo "The face checker is already installed."
else
  .venv-face/bin/python -m pip install --quiet --upgrade pip
  if [ "$(uname)" = "Darwin" ]; then
    .venv-face/bin/python -m pip install --quiet torch==2.2.2 torchvision==0.17.2 facenet-pytorch==2.6.0
  else                               # Linux: the CPU build (PyPI's default is the 2.5 GB CUDA one)
    .venv-face/bin/python -m pip install --quiet torch==2.2.2 torchvision==0.17.2 facenet-pytorch==2.6.0 \
      --index-url https://download.pytorch.org/whl/cpu --extra-index-url https://pypi.org/simple
  fi
fi

echo
if [ -x .venv/bin/python ]; then
  .venv/bin/python -m gates doctor || true
else
  echo ".venv is missing: run ./setup.sh, then .venv/bin/python -m gates doctor"
fi
echo
echo "Done. The face checker is in .venv-face."
