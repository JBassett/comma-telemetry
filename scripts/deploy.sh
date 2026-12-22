#!/usr/bin/env bash
# Copies the agent to a comma device over SSH.
#
#   scripts/deploy.sh comma@192.168.1.50 --copy-only
#       Copy the files to /data/comma-telemetry and stop there. Enough to
#       run tools/discover.sh. Adds no boot hook and starts nothing.
#
#   scripts/deploy.sh comma@192.168.1.50 'https://your-home-assistant/api/webhook/<id>'
#       Copy, write config.json and run a short check on the device. If the
#       agent works and Home Assistant accepts its message, add the boot
#       hook and start the agent. Otherwise stop and change nothing else.
#
#   scripts/deploy.sh comma@192.168.1.50
#       Update the code of an installed agent and keep its config.json. This
#       also replaces a version that was installed from Home Assistant.
#
# Put --skip-check before the URL to install without the check.
set -euo pipefail

if [ $# -lt 1 ]; then
  sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
fi
TARGET="$1"
ARG="${2:-}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST=/data/comma-telemetry
STAGE=/data/comma-telemetry-src

copy_to() {
  ssh "$TARGET" "mkdir -p $1"
  tar -C "$ROOT/agent" --exclude='__pycache__' --exclude='config.json' --exclude='log' --exclude='outbox' -cf - . \
    | ssh "$TARGET" "tar -C $1 -xf -"
}

if [ "$ARG" = "--copy-only" ]; then
  copy_to "$DEST"
  echo "Copied to $TARGET:$DEST. Nothing was started."
  echo "Next: ssh $TARGET, then: $DEST/tools/discover.sh --seconds 120"
  exit 0
fi

ssh "$TARGET" "rm -rf $STAGE"
copy_to "$STAGE"
shift
QUOTED=""
for arg in "$@"; do
  QUOTED="$QUOTED '$arg'"
done
ssh "$TARGET" "bash $STAGE/install.sh$QUOTED"
