#!/usr/bin/env python3
"""List unread bridge inbox messages and mark them processed (acked).

Examples:
  python3 inbox.py                          # JSON lines of unread messages
  python3 inbox.py --platform bale          # only Bale unread messages
  python3 inbox.py --json                   # pretty JSON array
  python3 inbox.py --count                  # just the unread count
  python3 inbox.py --ack <id> [<id> ...]    # mark those ids processed
  python3 inbox.py --ack all                # mark all unread processed
  python3 inbox.py --platform telegram --ack all
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import ack_inbox, pending_inbox  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=["telegram", "bale"], default=None)
    parser.add_argument("--json", action="store_true", help="pretty JSON array output")
    parser.add_argument(
        "--ack",
        nargs="*",
        metavar="ID",
        default=None,
        help="ack message id(s), or 'all' / no ids to ack every unread message",
    )
    parser.add_argument("--count", action="store_true", help="print unread count only")
    parser.add_argument(
        "--dir", default=None, help="bridge data dir (default: script dir)"
    )
    args = parser.parse_args()

    base = Path(args.dir).resolve() if args.dir else Path(__file__).resolve().parent

    if args.ack is not None:
        tokens = []
        for item in args.ack:
            tokens.extend(part for part in str(item).split(",") if part)
        if not tokens or any(token.lower() == "all" for token in tokens):
            ids = None
        else:
            ids = tokens
        acked = ack_inbox(base, ids=ids, platform=args.platform)
        print(f"acked {len(acked)} message(s)")
        return 0

    entries = pending_inbox(base, args.platform)

    if args.count:
        print(len(entries))
        return 0

    if args.json:
        print(json.dumps(entries, ensure_ascii=False, indent=2))
        return 0

    for entry in entries:
        print(json.dumps(entry, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
