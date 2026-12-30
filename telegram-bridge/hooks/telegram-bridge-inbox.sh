#!/usr/bin/env bash
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

BRIDGE_DIR="${TELEGRAM_BRIDGE_DIR:-$HOME/workspace/telegram-bridge}"
STATE_FILE="$HATCH_HOOK_STATE_DIR/telegram-bridge-state.txt"

# Prints: "<paired 0|1> <max pending update_id or 0>"
read -r paired pending_max <<EOF
$(python3 - "$BRIDGE_DIR" <<'PY'
import json, sys
from pathlib import Path
base = Path(sys.argv[1])
def load(name, default):
    try:
        return json.loads((base / name).read_text(encoding="utf-8"))
    except Exception:
        return default
config = load("config.json", {})
paired = 1 if config.get("allowed_chat_id") is not None else 0
processed = load("agent_state.json", {}).get("last_processed_update_id", 0)
pending_max = 0
try:
    for line in (base / "inbox.jsonl").read_text(encoding="utf-8").splitlines():
        try:
            uid = int(json.loads(line).get("update_id", 0))
        except Exception:
            continue
        if uid > int(processed):
            pending_max = max(pending_max, uid)
except FileNotFoundError:
    pass
print(paired, pending_max)
PY
)
EOF

# Revive a paired bridge that died (e.g. after VM replacement), unless the
# owner deliberately stopped it. Never do this on a dry run.
if [ "$paired" = "1" ] && [ ! -f "$BRIDGE_DIR/stopped.flag" ] && [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
  alive=0
  if [ -f "$BRIDGE_DIR/bridge.pid" ]; then
    pid="$(cat "$BRIDGE_DIR/bridge.pid" 2>/dev/null || true)"
    if [ -n "${pid:-}" ] && kill -0 "$pid" 2>/dev/null; then
      alive=1
    fi
  fi
  if [ "$alive" = "0" ]; then
    log "bridge_not_running" '{"action":"starting"}'
    "$BRIDGE_DIR/start.sh" >> "$BRIDGE_DIR/bridge.log" 2>&1 || true
  fi
fi

if [ "$pending_max" = "0" ]; then
  silent "no pending telegram messages" '{}'
fi

last_woken_max=0
last_wake_epoch=0
if [ -f "$STATE_FILE" ]; then
  read -r last_woken_max last_wake_epoch < "$STATE_FILE" || true
fi
now_epoch="$(date +%s)"

# Wake for a newer message, or re-wake after 5 minutes if an earlier wake
# did not finish processing (so a failed run cannot strand a message).
if [ "$pending_max" -gt "$last_woken_max" ] || [ $((now_epoch - last_wake_epoch)) -ge 300 ]; then
  if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
    mkdir -p "$HATCH_HOOK_STATE_DIR"
    printf '%s %s\n' "$pending_max" "$now_epoch" > "$STATE_FILE"
  fi
  wake "new telegram message for Koda" "{\"pending_max_update_id\": $pending_max}"
fi

silent "telegram message already woken for" "{\"pending_max_update_id\": $pending_max}"
