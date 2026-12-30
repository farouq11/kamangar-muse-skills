#!/usr/bin/env python3
"""Telegram bridge for Koda.

Long-polls the Bot API, answers a small set of instant commands itself,
queues every other private message from the paired owner chat into
inbox.jsonl for Koda to process, and sends queued replies from
outbox.jsonl. Messages from anyone else are ignored.

Exit codes: 0 = stopped on request, 75 = restart requested,
78 = configuration/credential problem (do not loop).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from telegram_api import TelegramError, call as telegram_call, send_text  # noqa: E402

VERSION = "1.0.0"
TEHRAN = ZoneInfo("Asia/Tehran")

HELP_TEXT = """سلام! من Koda هستم 🤖
پیام معمولی بفرست تا پردازشش کنم.
دستورهای فوری:
/ping — تست زنده بودن
/status — وضعیت پل
/time — ساعت تهران
/id — شناسهٔ چت
/clear — پاک‌کردن صف پیام‌های پردازش‌نشده
/restart — راه‌اندازی دوبارهٔ پل
/stop confirm — خاموش‌کردن پل
/help — همین راهنما"""


def _atomic_write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.flush()
        os.fsync(fh.fileno())
    tmp.replace(path)


def _read_json(path: Path, default: dict) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return dict(default)


def _append_jsonl(path: Path, entry: dict) -> None:
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _read_jsonl(path: Path) -> list[dict]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    entries = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


class Bridge:
    def __init__(self, base_dir: Path, api_call=telegram_call):
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)
        self.api = api_call
        self.config_path = self.base / "config.json"
        self.state_path = self.base / "state.json"
        self.agent_state_path = self.base / "agent_state.json"
        self.inbox_path = self.base / "inbox.jsonl"
        self.outbox_path = self.base / "outbox.jsonl"
        self.lock = threading.Lock()
        self.stop_requested = False
        self.restart_requested = False
        self.started_at = time.time()
        self.config = _read_json(self.config_path, {"allowed_chat_id": None})
        self.state = _read_json(
            self.state_path, {"offset": 0, "sent_outbox_ids": []}
        )

    # -- persistence -----------------------------------------------------
    def save_config(self) -> None:
        with self.lock:
            _atomic_write_json(self.config_path, self.config)

    def save_state(self) -> None:
        with self.lock:
            self.state["sent_outbox_ids"] = self.state.get(
                "sent_outbox_ids", []
            )[-500:]
            _atomic_write_json(self.state_path, self.state)

    @property
    def allowed_chat_id(self) -> int | None:
        value = self.config.get("allowed_chat_id")
        return int(value) if value is not None else None

    def pending_inbox(self) -> list[dict]:
        processed = _read_json(
            self.agent_state_path, {"last_processed_update_id": 0}
        ).get("last_processed_update_id", 0)
        return [
            e for e in _read_jsonl(self.inbox_path)
            if int(e.get("update_id", 0)) > int(processed)
        ]

    # -- sending ---------------------------------------------------------
    def reply(self, chat_id: int, text: str) -> None:
        send_text(chat_id, text, api_call=self.api)

    def flush_outbox(self) -> int:
        sent_ids = set(self.state.get("sent_outbox_ids", []))
        sent = 0
        for entry in _read_jsonl(self.outbox_path):
            entry_id = str(entry.get("id", ""))
            if not entry_id or entry_id in sent_ids:
                continue
            chat_id = entry.get("chat_id") or self.allowed_chat_id
            if chat_id is None or int(chat_id) != self.allowed_chat_id:
                continue
            self.reply(int(chat_id), str(entry.get("text", "")))
            sent_ids.add(entry_id)
            self.state["sent_outbox_ids"] = sorted(sent_ids)
            self.save_state()
            sent += 1
        return sent

    # -- incoming --------------------------------------------------------
    def handle_update(self, update: dict) -> str:
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        if chat_id is None or chat.get("type") != "private":
            return "ignored_non_private"
        text = str(message.get("text") or message.get("caption") or "").strip()

        if self.allowed_chat_id is None:
            expected = self.config.get("pairing_code_sha256") or ""
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if expected and digest == expected:
                self.config["allowed_chat_id"] = int(chat_id)
                self.config.pop("pairing_code_sha256", None)
                self.save_config()
                self.reply(int(chat_id), "جفت شد ✅ از حالا همین‌جا بهم پیام بده.\n\n" + HELP_TEXT)
                return "paired"
            return "ignored_unpaired"

        if int(chat_id) != self.allowed_chat_id:
            return "ignored_stranger"

        if text.startswith("/"):
            return self.handle_command(int(chat_id), text)

        entry = {
            "update_id": update.get("update_id"),
            "message_id": message.get("message_id"),
            "chat_id": int(chat_id),
            "from_id": (message.get("from") or {}).get("id"),
            "username": (message.get("from") or {}).get("username"),
            "text": text,
            "date": message.get("date"),
            "received_at": datetime.now(TEHRAN).isoformat(),
        }
        if not text:
            entry["non_text_keys"] = sorted(
                k for k in message
                if k in {"photo", "document", "voice", "audio", "video", "sticker"}
            )
        _append_jsonl(self.inbox_path, entry)
        try:
            self.api("sendChatAction", {"chat_id": int(chat_id), "action": "typing"})
        except Exception:
            pass
        return "queued"

    def handle_command(self, chat_id: int, text: str) -> str:
        parts = text.split()
        command = parts[0].split("@", 1)[0].lower()
        arg = parts[1].lower() if len(parts) > 1 else ""

        if command in {"/start", "/help"}:
            self.reply(chat_id, HELP_TEXT)
        elif command == "/ping":
            self.reply(chat_id, "pong 🏓 زنده‌ام.")
        elif command == "/time":
            now = datetime.now(TEHRAN)
            self.reply(chat_id, f"ساعت تهران: {now:%Y-%m-%d %H:%M:%S}")
        elif command == "/id":
            self.reply(chat_id, f"شناسهٔ چت تو: {chat_id}")
        elif command == "/version":
            self.reply(chat_id, f"Telegram bridge v{VERSION}")
        elif command == "/status":
            uptime_min = int((time.time() - self.started_at) // 60)
            pending = len(self.pending_inbox())
            self.reply(
                chat_id,
                f"پل فعاله ✅\nمدت روشن بودن: {uptime_min} دقیقه\n"
                f"پیام در صف پردازش: {pending}",
            )
        elif command == "/clear":
            pending = self.pending_inbox()
            if pending:
                last = max(int(e.get("update_id", 0)) for e in pending)
                _atomic_write_json(
                    self.agent_state_path, {"last_processed_update_id": last}
                )
            self.reply(chat_id, f"صف پاک شد؛ {len(pending)} پیام کنار گذاشته شد.")
        elif command == "/restart":
            self.reply(chat_id, "دارم پل رو دوباره راه می‌اندازم…")
            self.restart_requested = True
            return "restart"
        elif command == "/stop":
            if arg == "confirm":
                self.reply(chat_id, "پل خاموش شد. برای روشن‌کردنش از اپ Muse بهم بگو.")
                # The inbox hook respects this flag and will not revive a
                # bridge the owner deliberately stopped. start.sh clears it.
                (self.base / "stopped.flag").write_text("stopped\n", encoding="utf-8")
                self.stop_requested = True
                return "stop"
            self.reply(chat_id, "برای خاموش‌کردن بنویس: /stop confirm")
        else:
            self.reply(chat_id, "این دستور رو نمی‌شناسم. /help رو بفرست.")
        return "command"

    # -- main loops ------------------------------------------------------
    def poll_once(self, timeout: int = 0) -> int:
        updates = self.api(
            "getUpdates",
            {
                "offset": int(self.state.get("offset", 0)),
                "timeout": timeout,
                "allowed_updates": ["message"],
            },
            timeout=timeout + 10,
        ) or []
        for update in updates:
            self.handle_update(update)
            self.state["offset"] = int(update["update_id"]) + 1
            self.state["last_poll_at"] = datetime.now(TEHRAN).isoformat()
            self.save_state()
        return len(updates)

    def _outbox_worker(self) -> None:
        while not self.stop_requested and not self.restart_requested:
            try:
                self.flush_outbox()
            except Exception as exc:  # keep the bridge alive; log without secrets
                print(f"outbox error: {exc}", flush=True)
            time.sleep(0.5)

    def run(self) -> int:
        worker = threading.Thread(target=self._outbox_worker, daemon=True)
        worker.start()
        backoff = 1.0
        print(f"telegram bridge v{VERSION} started; paired={self.allowed_chat_id is not None}", flush=True)
        while not self.stop_requested and not self.restart_requested:
            try:
                self.poll_once(timeout=25)
                backoff = 1.0
            except TelegramError as exc:
                print(f"telegram error {exc.error_code}: {exc.description}", flush=True)
                if exc.error_code in {401, 404}:
                    return 78
                wait = exc.retry_after or (30 if exc.error_code == 409 else backoff)
                time.sleep(min(float(wait), 60.0))
                backoff = min(backoff * 2, 30.0)
            except Exception as exc:
                print(f"bridge error: {exc}", flush=True)
                time.sleep(backoff)
                backoff = min(backoff * 2, 30.0)
        return 75 if self.restart_requested else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true",
                        help="flush outbox, poll once, flush again, exit")
    parser.add_argument("--check-config", action="store_true",
                        help="print pairing status (no secrets) and exit")
    args = parser.parse_args()

    bridge = Bridge(Path(__file__).resolve().parent)

    if args.check_config:
        print(json.dumps({
            "paired": bridge.allowed_chat_id is not None,
            "pairing_code_set": bool(bridge.config.get("pairing_code_sha256")),
            "pending_inbox": len(bridge.pending_inbox()),
            "offset": bridge.state.get("offset", 0),
        }, ensure_ascii=False))
        return 0

    if args.once:
        bridge.flush_outbox()
        count = bridge.poll_once(timeout=0)
        bridge.flush_outbox()
        print(f"polled once; {count} update(s); paired={bridge.allowed_chat_id is not None}")
        return 0

    def _signal(_signum, _frame):
        bridge.stop_requested = True

    signal.signal(signal.SIGTERM, _signal)
    signal.signal(signal.SIGINT, _signal)
    return bridge.run()


if __name__ == "__main__":
    raise SystemExit(main())
