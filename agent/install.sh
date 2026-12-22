#!/usr/bin/env bash
# Installs the telemetry agent on a comma device. Run it ON the device, from
# a copy of this agent/ directory:
#
#   ./install.sh 'https://your-home-assistant/api/webhook/<id>'
#
# It copies the agent to /data/comma-telemetry and writes config.json. Then
# it runs the agent for a few seconds as a check (tools/check.sh). Only when
# the agent works and Home Assistant accepts its message does it add one
# line to /data/continue.sh, so the agent starts at boot, and start it. It
# does not touch /data/openpilot.
#
#   ./install.sh --skip-check 'https://...'    install without the check
set -euo pipefail

SKIP_CHECK=0
if [ "${1:-}" = "--skip-check" ]; then
  SKIP_CHECK=1
  shift
fi

DEST=/data/comma-telemetry
CONTINUE=/data/continue.sh
MARK="# comma-telemetry"
HOOK="[ -x $DEST/run.sh ] && ($DEST/run.sh >/dev/null 2>&1 &)  $MARK"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -d /data ] || [ ! -f "$CONTINUE" ]; then
  echo "This does not look like a comma device ($CONTINUE is missing)." >&2
  exit 1
fi

mkdir -p "$DEST"
if [ "$SRC" != "$DEST" ]; then
  cp -r "$SRC/comma_telemetry_agent" "$SRC/profiles" "$SRC/tools" "$DEST/"
  # Remove first: writing into run.sh would change the script under a running loop.
  rm -f "$DEST/run.sh"
  cp "$SRC/run.sh" "$SRC/install.sh" "$SRC/uninstall.sh" "$SRC/config.example.json" "$DEST/"
  # This version takes the place of one installed from Home Assistant.
  rm -f "$DEST/current" "$DEST/trial" "$DEST/update.json"
fi
chmod +x "$DEST/run.sh" "$DEST/install.sh" "$DEST/uninstall.sh" "$DEST/tools/discover.sh" "$DEST/tools/check.sh"

if [ $# -ge 1 ]; then
  umask 077
  printf '{\n  "webhook_url": "%s"\n}\n' "$1" > "$DEST/config.json"
  echo "Wrote $DEST/config.json"
elif [ ! -f "$DEST/config.json" ]; then
  echo "No webhook URL given and no config.json yet." >&2
  echo "Usage: $0 'https://your-home-assistant/api/webhook/<id>'" >&2
  exit 1
fi

if [ "$SKIP_CHECK" -eq 0 ]; then
  echo "Checking the agent before it is set to start at boot ..."
  if ! "$DEST/tools/check.sh"; then
    echo >&2
    echo "The check failed, so the boot hook and any running agent were left as they were." >&2
    echo "Fix what it reported and run this again. To install regardless, add --skip-check." >&2
    exit 1
  fi
fi

if grep -qF "$MARK" "$CONTINUE"; then
  echo "Boot hook already present in $CONTINUE"
else
  cp "$CONTINUE" "$CONTINUE.before-comma-telemetry"
  # Insert after the first line (the shebang), before openpilot is launched.
  sed -i "1a $HOOK" "$CONTINUE"
  echo "Added boot hook to $CONTINUE (backup: $CONTINUE.before-comma-telemetry)"
fi

rm -f "$DEST/disabled"
# Stop the restart loop first, so that the new run.sh takes over and not the
# copy in memory. Then stop the agent.
pkill -f "$DEST/run.sh" 2>/dev/null || true
pkill -f "python3 -m comma_telemetry_agent" 2>/dev/null || true
for _ in $(seq 1 10); do
  pgrep -f "python3 -m comma_telemetry_agent" >/dev/null 2>&1 || break
  sleep 0.5
done
# The old loop may have been in its 15 second pause, which holds the lock.
flock -w 20 /tmp/comma-telemetry.lock true || true
[ -e "$DEST/current" ] || rm -rf "$DEST/releases"
# Start detached, so the agent outlives this SSH session.
if command -v setsid >/dev/null 2>&1; then
  (setsid "$DEST/run.sh" >/dev/null 2>&1 </dev/null &)
else
  (nohup "$DEST/run.sh" >/dev/null 2>&1 </dev/null &)
fi

for _ in $(seq 1 25); do
  if pgrep -f "python3 -m comma_telemetry_agent" >/dev/null 2>&1; then
    echo "Agent is running. Log: $DEST/log/agent.log"
    exit 0
  fi
  sleep 1
done
echo "The agent did not start. Look at /tmp/comma-telemetry.stderr and $DEST/log/agent.log" >&2
exit 1
