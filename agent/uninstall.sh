#!/usr/bin/env bash
# Removes the boot hook and stops the agent. Leaves /data/comma-telemetry in
# place so config and logs survive; delete that directory yourself if wanted.
set -euo pipefail

DEST=/data/comma-telemetry
CONTINUE=/data/continue.sh
MARK="# comma-telemetry"

touch "$DEST/disabled"
if [ -f "$CONTINUE" ] && grep -qF "$MARK" "$CONTINUE"; then
  sed -i "/$MARK/d" "$CONTINUE"
  echo "Removed boot hook from $CONTINUE"
fi
pkill -f "comma_telemetry_agent" 2>/dev/null || true
echo "Agent stopped and disabled."
