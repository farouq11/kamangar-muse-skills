#!/usr/bin/env python3
"""Show unprocessed Telegram messages and mark them processed.

Usage:
  python3 inbox.py                 # JSON lines of pending messages
  python3 inbox.py --mark 12345    # mark up to update_id 12345 processed
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import Bridge, _atomic_write_json  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mark", type=int, metavar="UPDATE_ID")
    args = parser.parse_args()

    bridge = Bridge(Path(__file__).resolve().parent)
    if args.mark is not None:
        _atomic_write_json(
            bridge.agent_state_path, {"last_processed_update_id": args.mark}
        )
        print(f"marked processed up to {args.mark}")
        return 0

    for entry in bridge.pending_inbox():
        print(json.dumps(entry, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
