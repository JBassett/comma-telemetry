#!/usr/bin/env bash
# Runs the agent in the foreground for a few seconds and reports what it
# found, with the same Python environment openpilot uses. It posts one
# message to Home Assistant when a webhook URL is known.
#
#   ./tools/check.sh                      use the URL in config.json, if any
#   ./tools/check.sh --url 'https://...'  test a URL before installing
#   ./tools/check.sh --seconds 30
#
# It runs the version that run.sh starts, which can be one installed from
# Home Assistant.
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [ -x /usr/local/venv/bin/python3 ]; then
  export PATH="/usr/local/venv/bin:$PATH"
fi
if [ -f /AGNOS ] && [ -z "${PARAMS_ROOT:-}" ]; then
  export PARAMS_ROOT="/data/params"
fi
CODE="$DIR"
if [ -d "$DIR/current/comma_telemetry_agent" ]; then
  CODE="$(cd -P "$DIR/current" && pwd)"
fi
export COMMA_TELEMETRY_HOME="$DIR"
export PYTHONPATH="${OPENPILOT_DIR:-/data/openpilot}:$CODE"
cd "$CODE" || exit 1
exec python3 -m comma_telemetry_agent --check "$@"
