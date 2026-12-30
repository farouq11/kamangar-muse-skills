#!/usr/bin/env python3
"""Queue (default) or directly send a message to the paired Telegram/Bale chat.

Examples:
  python3 send.py --platform telegram "سلام"
  echo "متن طولانی" | python3 send.py --platform bale
  python3 send.py --platform telegram --direct "ارسال فوری"

Without --platform the only paired platform is used (Telegram preferred when
both are paired). Queued entries go to outbox.jsonl and the bridge delivers
them to the paired chat only.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_api import BotAPIError, TokenError  # noqa: E402
from bridge import Bridge, append_jsonl, now_iso  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("text", nargs="*", help="message text; stdin if omitted")
    parser.add_argument(
        "--platform",
        choices=["telegram", "bale"],
        default=None,
        help="target platform (default: the paired platform)",
    )
    parser.add_argument(
        "--direct",
        action="store_true",
        help="send now via the API instead of queueing in outbox.jsonl",
    )
    parser.add_argument(
        "--dir", default=None, help="bridge data dir (default: script dir)"
    )
    args = parser.parse_args()

    text = " ".join(args.text).strip() or sys.stdin.read().strip()
    if not text:
        print("empty message", file=sys.stderr)
        return 2

    base = Path(args.dir).resolve() if args.dir else Path(__file__).resolve().parent
    bridge = Bridge(base)

    platform = args.platform or bridge._default_platform()
    if platform is None:
        print("not paired yet; refusing to send", file=sys.stderr)
        return 78
    chat_id = bridge.paired_chat_id(platform)
    if chat_id is None:
        print(f"{platform} is not paired; refusing to send", file=sys.stderr)
        return 78

    if args.direct:
        try:
            api = bridge.build_api(platform)
            chunks = api.send_text(chat_id, text)
        except (TokenError, BotAPIError, ValueError) as exc:
            print(f"send failed ({platform}): {bridge.redact(str(exc))}", file=sys.stderr)
            return 1
        print(f"sent directly ({platform}, {chunks} chunk(s))")
        return 0

    entry = {
        "id": uuid.uuid4().hex,
        "platform": platform,
        "chat_id": chat_id,
        "text": text,
        "queued_at": now_iso(),
    }
    append_jsonl(bridge.outbox_path, entry)
    print(json.dumps({"queued": entry["id"], "platform": platform}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
