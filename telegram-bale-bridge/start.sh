#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -f bridge.pid ]; then
  pid="$(cat bridge.pid)"
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null \
     && grep -qa "telegram-bale-bridge/run.sh" "/proc/$pid/cmdline" 2>/dev/null; then
    echo "already running (pid $pid)"
    exit 0
  fi
fi

if [ ! -f config.json ]; then
  cp config.example.json config.json
  chmod 600 config.json
  echo "created config.json from config.example.json"
fi

# Tokens stay out of this script: bridge.py reads them from env vars
# (TELEGRAM_BOT_TOKEN / BALE_BOT_TOKEN), a token_file, or a Muse Secure Vault
# surrogate (vault_credential in config.json).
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
