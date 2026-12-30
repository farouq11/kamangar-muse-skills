#!/usr/bin/env bash
# Muse hook: wake the agent only when the Telegram + Bale bridge has unread
# inbox messages. Also revives a paired bridge that died (e.g. after a VM
# replacement), unless the owner deliberately stopped it (stopped.flag).
set -euo pipefail
source "$HATCH_HOOK_RUNTIME"

BRIDGE_DIR="${TELEGRAM_BALE_BRIDGE_DIR:-$HOME/workspace/telegram-bale-bridge}"
STATE_FILE="$HATCH_HOOK_STATE_DIR/telegram-bale-bridge-state.txt"

# Prints: "<paired 0|1> <unread count> <max pending seq or 0>"
read -r paired unread max_seq <<EOF || true
$(python3 - "$BRIDGE_DIR" <<'PY' || true
import json, sys
from pathlib import Path
base = Path(sys.argv[1])
def load(name, default):
    try:
        return json.loads((base / name).read_text(encoding="utf-8"))
    except Exception:
        return default
config = load("config.json", {})
platforms = config.get("platforms") or {}
paired = 0
for p in ("telegram", "bale"):
    pcfg = platforms.get(p) or {}
    if pcfg.get("enabled", True) and config.get(f"{p}_chat_id") is not None:
        paired = 1
agent = load("agent_state.json", {})
acked = set(agent.get("acked_ids") or [])
unread = 0
max_seq = 0
try:
    for line in (base / "inbox.jsonl").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("id") in acked:
            continue
        unread += 1
        max_seq = max(max_seq, int(e.get("seq") or 0))
except FileNotFoundError:
    pass
print(paired, unread, max_seq)
PY
)
EOF
paired="${paired:-0}"; unread="${unread:-0}"; max_seq="${max_seq:-0}"

# Revive a paired bridge that died, unless the owner stopped it on purpose.
# Never do this on a dry run.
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

if [ "$unread" = "0" ]; then
  silent "no pending telegram/bale messages" '{}'
fi

last_woken_seq=0
last_wake_epoch=0
if [ -f "$STATE_FILE" ]; then
  read -r last_woken_seq last_wake_epoch < "$STATE_FILE" || true
fi
now_epoch="$(date +%s)"

# Wake for a newer message, or re-wake after 5 minutes if an earlier wake
# did not finish processing (so a failed run cannot strand a message).
if [ "$max_seq" -gt "$last_woken_seq" ] || [ $((now_epoch - last_wake_epoch)) -ge 300 ]; then
  if [ "${HATCH_HOOK_DRY_RUN:-0}" != "1" ]; then
    mkdir -p "$HATCH_HOOK_STATE_DIR"
    printf '%s %s\n' "$max_seq" "$now_epoch" > "$STATE_FILE"
  fi
  wake "new telegram/bale message" "{\"unread\": $unread, \"max_seq\": $max_seq}"
fi

silent "telegram/bale message already woken for" "{\"unread\": $unread, \"max_seq\": $max_seq}"
