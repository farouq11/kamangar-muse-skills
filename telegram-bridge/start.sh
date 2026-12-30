#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -f bridge.pid ]; then
  pid="$(cat bridge.pid)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null \
     && grep -qa "telegram-bridge/run.sh" "/proc/$pid/cmdline" 2>/dev/null; then
    echo "already running (pid $pid)"
    exit 0
  fi
fi

# No token in the environment: bridge.py gets a Secure Vault surrogate.
rm -f stopped.flag
setsid nohup ./run.sh >> bridge.log 2>&1 < /dev/null &
pid=$!
echo "$pid" > bridge.pid
sleep 2
if kill -0 "$pid" 2>/dev/null; then
  echo "started (pid $pid)"
else
  echo "failed to start; last log lines:" >&2
  tail -n 20 bridge.log >&2 || true
  exit 1
fi
