#!/usr/bin/env python3
"""Offline tests with a fake Telegram API. Run: python3 test_bridge.py"""

from __future__ import annotations

import hashlib
import json
import tempfile
from pathlib import Path

from bridge import Bridge


class FakeAPI:
    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self.actions: list[dict] = []

    def __call__(self, method, params=None, timeout=35.0):
        params = params or {}
        if method == "sendMessage":
            self.sent.append((params["chat_id"], params["text"]))
            return {"message_id": len(self.sent)}
        if method == "sendChatAction":
            self.actions.append(params)
            return True
        if method == "getUpdates":
            return []
        raise AssertionError(method)


def update(update_id: int, chat_id: int, text: str, chat_type: str = "private"):
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "date": 0,
            "chat": {"id": chat_id, "type": chat_type},
            "from": {"id": chat_id, "username": "owner"},
            "text": text,
        },
    }


def main() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        api = FakeAPI()
        bridge = Bridge(Path(tmp), api_call=api)
        code = "KODA-TEST01"
        bridge.config["pairing_code_sha256"] = hashlib.sha256(
            code.encode()
        ).hexdigest()
        bridge.save_config()

        # Strangers and wrong codes are ignored before pairing.
        assert bridge.handle_update(update(1, 111, "hello")) == "ignored_unpaired"
        assert bridge.handle_update(update(2, 111, "KODA-WRONG")) == "ignored_unpaired"
        assert api.sent == []

        # The pairing code allowlists exactly that private chat.
        assert bridge.handle_update(update(3, 111, code)) == "paired"
        assert bridge.allowed_chat_id == 111
        assert "pairing_code_sha256" not in bridge.config

        # Other chats and groups are ignored after pairing.
        assert bridge.handle_update(update(4, 222, "hi")) == "ignored_stranger"
        assert bridge.handle_update(
            update(5, 111, "hi", chat_type="group")
        ) == "ignored_non_private"

        # Instant commands answer without queueing.
        assert bridge.handle_update(update(6, 111, "/ping")) == "command"
        assert any("pong" in text for _, text in api.sent)
        assert bridge.pending_inbox() == []

        # Normal messages queue for Koda and trigger a typing action.
        assert bridge.handle_update(update(7, 111, "سلام کوادا")) == "queued"
        pending = bridge.pending_inbox()
        assert len(pending) == 1 and pending[0]["text"] == "سلام کوادا"
        assert api.actions and api.actions[-1]["action"] == "typing"

        # Outbox sends once, only to the paired chat.
        outbox = Path(tmp) / "outbox.jsonl"
        outbox.write_text(
            json.dumps({"id": "a", "chat_id": 111, "text": "جواب"}) + "\n"
            + json.dumps({"id": "b", "chat_id": 222, "text": "نباید برود"}) + "\n",
            encoding="utf-8",
        )
        assert bridge.flush_outbox() == 1
        assert bridge.flush_outbox() == 0
        assert (111, "جواب") in api.sent
        assert all(chat != 222 for chat, _ in api.sent)

        # /clear drops the pending queue.
        assert bridge.handle_update(update(8, 111, "/clear")) == "command"
        assert bridge.pending_inbox() == []

    print("all bridge tests passed")


if __name__ == "__main__":
    main()
