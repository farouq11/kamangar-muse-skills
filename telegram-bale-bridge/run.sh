#!/usr/bin/env bash
# Supervisor loop: restart the bridge only when it asks for a restart
# (exit 75, e.g. /restart from Telegram or Bale). Any other exit stops the
# loop, so a bad token (exit 78) cannot spin forever.
set -u
cd "$(dirname "$0")"
while true; do
  python3 bridge.py
  code=$?
  if [ "$code" -ne 75 ]; then
    echo "bridge exited with code $code; supervisor stopping"
    exit "$code"
  fi
  echo "bridge restart requested; relaunching"
  sleep 1
done
