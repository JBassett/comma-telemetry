#!/usr/bin/env bash
# Starts the telemetry agent at low priority and restarts it if it exits.
# Safe to call more than once: a lock makes the second call a no-op.
#
# Stop it:      touch /data/comma-telemetry/disabled
# Start again:  rm /data/comma-telemetry/disabled, then reboot or run this script
#
# An update installed from Home Assistant lives in releases/, and the link
# "current" points to it. Without that link, this starts the version next to
# this script. See comma_telemetry_agent/update.py.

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
export COMMA_TELEMETRY_HOME="$DIR"
# Tells the agent that this script can start releases and go back from them.
export COMMA_TELEMETRY_RUNS_RELEASES=1

# The file "trial" is there until a new version has reached Home Assistant. It
# holds what "current" pointed to before. Empty means the version next to this script.
roll_back() {
  local before
  before="$(cat "$DIR/trial")"
  if [ -n "$before" ] && [ -d "$DIR/$before" ]; then
    ln -sfn "$before" "$DIR/current"
  else
    rm -f "$DIR/current"
  fi
  rm -f "$DIR/trial"
}

# Still there after a reboot: the new version ran, or tried to, and never got through.
[ -e "$DIR/trial" ] && roll_back

while true; do
  CODE="$DIR"
  if [ -d "$DIR/current/comma_telemetry_agent" ]; then
    CODE="$(cd -P "$DIR/current" && pwd)"
  fi
  on_trial=0
  [ -e "$DIR/trial" ] && on_trial=1

  cd "$CODE" || exit 1
  export PYTHONPATH="${OPENPILOT_DIR:-/data/openpilot}:$CODE"
  nice -n 19 ionice -c 3 python3 -m comma_telemetry_agent >/tmp/comma-telemetry.stderr 2>&1
  status=$?

  [ -e "$DIR/disabled" ] && exit 0
  if [ "$on_trial" -eq 1 ] && [ -e "$DIR/trial" ]; then
    # The new version exited before it reached Home Assistant.
    roll_back
  elif [ "$status" -eq 2 ]; then
    # config.json is missing or wrong. Retrying will not help.
    exit 2
  fi
  # Without the lock, so that a new copy of this script does not have to wait for it.
  sleep 15 9>&-
done
