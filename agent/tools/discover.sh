#!/usr/bin/env bash
# Runs discover.py with the same Python environment openpilot uses.
#   ./tools/discover.sh --seconds 120 --report /tmp/report.json
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -x /usr/local/venv/bin/python3 ]; then
  export PATH="/usr/local/venv/bin:$PATH"
fi
if [ -f /AGNOS ] && [ -z "${PARAMS_ROOT:-}" ]; then
  export PARAMS_ROOT="/data/params"
fi
export PYTHONPATH="${OPENPILOT_DIR:-/data/openpilot}:$DIR"
exec python3 "$DIR/tools/discover.py" "$@"
