#!/usr/bin/env bash
# Copies the integration into a Home Assistant configuration folder.
#
#   scripts/install-ha.sh /path/to/homeassistant/config
#       A folder on this computer, for example a mounted share.
#
#   scripts/install-ha.sh root@homeassistant.local:/config
#       Over SSH. Set SSH_OPTS for a port or key, for example SSH_OPTS="-p 22222".
#
# The folder is the one that holds configuration.yaml. Restart Home Assistant
# afterwards, then add the integration under Settings > Devices & services.
set -euo pipefail

if [ $# -ne 1 ]; then
  sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
  exit 1
fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="$ROOT/custom_components/comma_telemetry"
NAME=comma_telemetry

pack() {
  tar -C "$SRC" --exclude='__pycache__' -cf - .
}

case "$1" in
  *:*)
    HOST="${1%%:*}"
    CONFIG="${1#*:}"
    # shellcheck disable=SC2086
    if ! ssh ${SSH_OPTS:-} "$HOST" "test -f '$CONFIG/configuration.yaml'"; then
      echo "$HOST:$CONFIG has no configuration.yaml, so it is not a Home Assistant configuration folder." >&2
      exit 1
    fi
    # shellcheck disable=SC2086
    pack | ssh ${SSH_OPTS:-} "$HOST" "mkdir -p '$CONFIG/custom_components/$NAME' && tar -C '$CONFIG/custom_components/$NAME' -xf -"
    ;;
  *)
    CONFIG="${1%/}"
    if [ ! -f "$CONFIG/configuration.yaml" ]; then
      echo "$CONFIG has no configuration.yaml, so it is not a Home Assistant configuration folder." >&2
      exit 1
    fi
    mkdir -p "$CONFIG/custom_components/$NAME"
    pack | tar -C "$CONFIG/custom_components/$NAME" -xf -
    ;;
esac

VERSION="$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$SRC/manifest.json")"
echo "Copied Comma Telemetry $VERSION to ${1%/}/custom_components/$NAME"
echo "Next: restart Home Assistant, then Settings > Devices & services > Add integration > Comma Telemetry."
