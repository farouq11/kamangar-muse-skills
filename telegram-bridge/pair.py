#!/usr/bin/env python3
"""Generate a one-time pairing code.

Only the SHA-256 hash is stored. The owner sends the printed code to the
bot in a private chat; the bridge then allowlists exactly that chat and
deletes the hash. Generating a new code invalidates the previous one.
"""

from __future__ import annotations

import hashlib
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import Bridge  # noqa: E402


def main() -> int:
    bridge = Bridge(Path(__file__).resolve().parent)
    if bridge.allowed_chat_id is not None:
        print("already paired; clear allowed_chat_id in config.json to re-pair")
        return 1
    code = "KODA-" + secrets.token_hex(3).upper()
    bridge.config["pairing_code_sha256"] = hashlib.sha256(
        code.encode("utf-8")
    ).hexdigest()
    bridge.save_config()
    print(code)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
