#!/usr/bin/env python3
"""Queue (default) or directly send a message to the paired Telegram chat."""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import Bridge, _append_jsonl  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="*", help="message text; stdin if omitted")
    parser.add_argument("--direct", action="store_true",
                        help="send now via the API instead of queueing in outbox.jsonl")
    args = parser.parse_args()

    text = " ".join(args.text).strip() or sys.stdin.read().strip()
    if not text:
        print("empty message", file=sys.stderr)
        return 2

    bridge = Bridge(Path(__file__).resolve().parent)
    if bridge.allowed_chat_id is None:
        print("not paired yet; refusing to send", file=sys.stderr)
        return 78

    if args.direct:
        bridge.reply(bridge.allowed_chat_id, text)
        print("sent directly")
        return 0

    entry = {
        "id": uuid.uuid4().hex,
        "chat_id": bridge.allowed_chat_id,
        "text": text,
        "queued_at": datetime.now(ZoneInfo("Asia/Tehran")).isoformat(),
    }
    _append_jsonl(bridge.outbox_path, entry)
    print(json.dumps({"queued": entry["id"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
