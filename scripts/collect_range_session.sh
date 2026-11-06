#!/bin/bash
# Bounded local collection with automatic restoration of the live mouse service.
set -euo pipefail
ROOT="$(cd "$(dirname "$(realpath "$0")")/.." && pwd)"
PROFILE="${1:?profile required}"
SESSION_NAME="${2:?session name required}"
[[ "$PROFILE" =~ ^[a-zA-Z0-9_-]+$ && "$SESSION_NAME" =~ ^[a-zA-Z0-9_-]+$ ]]
SESSION="$ROOT/dataset/$SESSION_NAME"
mkdir -p "$SESSION"
restore() {
    systemctl stop jetson-aimbot-passthrough 2>/dev/null || true
    systemd-run --unit=jetson-aimbot-passthrough --collect --property=Type=exec \
      --property=Restart=always --property=RestartSec=1 \
      --working-directory="$ROOT" /usr/bin/python3 "$ROOT/scripts/models.py" \
      run "$PROFILE" --mode hidg
}
trap restore EXIT
systemctl stop jetson-aimbot-passthrough 2>/dev/null || true
systemd-run --unit=jetson-aimbot-passthrough --collect --property=Type=exec \
  --property=RuntimeMaxSec=95 --working-directory="$ROOT" \
  /usr/bin/python3 "$ROOT/scripts/models.py" run "$PROFILE" --mode hidg --passthrough \
  --collect "$SESSION/images" --sample-hz 2 --telemetry "$SESSION/events" --max-frames 3500
echo "COLLECTION_STARTED $SESSION"
while systemctl is-active --quiet jetson-aimbot-passthrough; do sleep 1; done
echo "COLLECTION_COMPLETE $SESSION"
