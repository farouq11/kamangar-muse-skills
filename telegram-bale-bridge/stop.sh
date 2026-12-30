#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
touch stopped.flag
if [ ! -f bridge.pid ]; then
  echo "no pid file; nothing to stop"
  exit 0
fi
pid="$(cat bridge.pid)"
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
  # Negative pid: stop the whole process group started with setsid.
  kill -TERM "-$pid" 2>/dev/null || kill -TERM "$pid"
  echo "stopped (pid $pid)"
else
  echo "not running"
fi
rm -f bridge.pid
