#!/usr/bin/env bash
# One-command benchmark. `./bench.sh --stub` checks the plumbing for free.
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
if ! cmp -s requirements.txt .venv/.installed; then
  .venv/bin/pip install -q --disable-pip-version-check -r requirements.txt
  cp requirements.txt .venv/.installed
fi
exec .venv/bin/python -m swarm.bench "$@"
