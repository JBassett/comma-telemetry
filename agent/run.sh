#!/usr/bin/env bash
# Starts the telemetry agent at low priority and restarts it if it exits.
# Safe to call more than once: a lock makes the second call a no-op.
#
# Stop it:      touch /data/comma-telemetry/disabled
# Start again:  rm /data/comma-telemetry/disabled, then reboot or run this script

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -e "$DIR/disabled" ] && exit 0

exec 9>/tmp/comma-telemetry.lock
flock -n 9 || exit 0

# Same interpreter openpilot uses on AGNOS.
if [ -x /usr/local/venv/bin/python3 ]; then
  export PATH="/usr/local/venv/bin:$PATH"
fi
if [ -f /AGNOS ] && [ -z "${PARAMS_ROOT:-}" ]; then
  export PARAMS_ROOT="/data/params"
fi
export PYTHONPATH="${OPENPILOT_DIR:-/data/openpilot}:$DIR"
cd "$DIR" || exit 1

while true; do
  nice -n 19 ionice -c 3 python3 -m comma_telemetry_agent >/tmp/comma-telemetry.stderr 2>&1
  status=$?
  # Exit code 2 means config.json is missing or wrong. Retrying will not help.
  [ "$status" -eq 2 ] && exit 2
  [ -e "$DIR/disabled" ] && exit 0
  sleep 15
done
