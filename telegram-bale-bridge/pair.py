#!/usr/bin/env python3
"""Generate a one-time pairing code for Telegram, Bale, or both.

Only a salted SHA-256 hash is stored in config.json (the plaintext code is
printed once and never written to disk). The owner sends the code to the bot
in a private chat; the bridge then allowlists exactly that chat for that
platform and deletes the hash. Generating a new code invalidates the old one.

Examples:
  python3 pair.py --platform telegram
  python3 pair.py --platform bale
  python3 pair.py --platform both
  python3 pair.py --platform telegram --force   # re-pair (clears old chat id)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import AlreadyPairedError, create_pairing  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--platform",
        choices=["telegram", "bale", "both"],
        default="both",
        help="which platform(s) the code pairs (default: both)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="clear an existing paired chat id and issue a new code",
    )
    parser.add_argument(
        "--dir", default=None, help="bridge data dir (default: script dir)"
    )
    args = parser.parse_args()

    base = Path(args.dir).resolve() if args.dir else Path(__file__).resolve().parent
    try:
        code, targets = create_pairing(base, args.platform, force=args.force)
    except AlreadyPairedError as exc:
        print(str(exc))
        return 1

    print(code)
    print(
        f"platforms: {', '.join(targets)} — send this code to the bot in a private chat; "
        "only its salted SHA-256 hash is stored."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
