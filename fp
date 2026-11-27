#!/usr/bin/env bash
# ./fp <command>  — runs the pipeline with the project's own Python (see ./fp --help)
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || { echo "Run ./setup.sh first."; exit 1; }
exec .venv/bin/python -m fanpages "$@"
