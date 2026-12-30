#!/usr/bin/env python3
"""Unified Telegram + Bale bot bridge daemon.

Long-polls every enabled platform concurrently (one worker thread per
platform), answers a small set of instant commands locally without waking
an AI model, queues every other private message from the paired owner chat
into inbox.jsonl, and delivers replies from outbox.jsonl.

Security model
--------------
- Only the paired private chat of each platform is accepted. Pairing uses a
  one-time code stored only as a salted SHA-256 hash.
- Messages from unpaired chats/strangers are ignored silently and logged
  locally (no reply, no information leak).
- 401/403/404 from a platform halts that platform's worker (no retry storm).
- JSON/JSONL writes are atomic (tmp + os.replace) and protected by
  fcntl.flock + a process-wide lock.

Exit codes: 0 = stopped on request, 75 = restart requested,
78 = configuration/credential problem (do not loop).
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import secrets
import signal
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot_api import (  # noqa: E402
    DEFAULT_BASE_URLS,
    VERSION,
    BotAPI,
    BotAPIError,
    TokenError,
    redact,
    split_text,
)

TEHRAN = ZoneInfo("Asia/Tehran")
PLATFORMS = ("telegram", "bale")
PLATFORM_LABELS_FA = {"telegram": "تلگرام", "bale": "بله"}
CHAT_ID_KEYS = {"telegram": "telegram_chat_id", "bale": "bale_chat_id"}
NON_PRIVATE_CHAT_TYPES = {"group", "supergroup", "channel"}
ALLOWED_PRIVATE_CHAT_TYPES = {None, "private", "user"}
OUTBOX_KEEP_SENT = 500
ACKED_KEEP = 5000

_FA_DIGITS = str.maketrans("0123456789.", "۰۱۲۳۴۵۶۷۸۹٫")


def fa_digits(value: object) -> str:
    """Persian digits (و ممیز فارسی) for user-facing Persian text."""
    return str(value).translate(_FA_DIGITS)


def now_iso() -> str:
    return datetime.now(TEHRAN).isoformat(timespec="seconds")


HELP_TEXT = """سلام! من ربات پل تلگرام + بله هستم 🤖
پیام معمولی بفرست تا برای دستیار بفرستم و جوابش رو همین‌جا بگیری.
دستورهای فوری (بدون بیدارکردن مدل):
/ping — تست زنده بودن و تأخیر
/status — وضعیت پل و صف‌ها
/time — ساعت تهران و UTC
/id — شناسهٔ چت تو
/clear — پاک‌کردن صف پیام‌های پردازش‌نشده
/restart — راه‌اندازی دوبارهٔ پل
/stop confirm — خاموش‌کردن پل
/version — نسخهٔ پل
/help — همین راهنما"""


# ---------------------------------------------------------------------------
# Config / state helpers (locked, atomic)
# ---------------------------------------------------------------------------
def default_config() -> dict:
    return {
        "version": 1,
        "long_poll_timeout": 25,
        "message_limit": 4096,
        "outbox_poll_interval": 0.3,
        "telegram_chat_id": None,
        "bale_chat_id": None,
        "platforms": {
            "telegram": {
                "enabled": True,
                "base_url": DEFAULT_BASE_URLS["telegram"],
                "token_env": "TELEGRAM_BOT_TOKEN",
                "token_file": None,
                "vault_credential": None,
                "proxy_env": "TELEGRAM_PROXY_URL",
                "proxy_url": None,
                "pairing": None,
            },
            "bale": {
                "enabled": True,
                "base_url": DEFAULT_BASE_URLS["bale"],
                "token_env": "BALE_BOT_TOKEN",
                "token_file": None,
                "vault_credential": None,
                "proxy_env": "BALE_PROXY_URL",
                "proxy_url": None,
                "pairing": None,
            },
        },
    }


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def default_state() -> dict:
    return {
        "offsets": {"telegram": 0, "bale": 0},
        "last_poll_at": {"telegram": None, "bale": None},
        "sent_outbox_ids": [],
        "inbox_seq": 0,
    }


@contextmanager
def file_lock(path: Path):
    """Cross-process exclusive lock via a sidecar ``<file>.lock``."""
    lock_path = Path(str(path) + ".lock")
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    with lock_path.open("a+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except OSError:
            pass
        try:
            yield
        finally:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass


def _atomic_write_json(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _read_json(path: Path, default: dict) -> dict:
    try:
        loaded = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            return loaded
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return dict(default)


def load_config(path: Path) -> dict:
    loaded = _read_json(path, {})
    if not loaded:
        return default_config()
    return _deep_merge(default_config(), loaded)


def load_state(path: Path) -> dict:
    loaded = _read_json(path, {})
    return _deep_merge(default_state(), loaded)


def append_jsonl(path: Path, entry: dict) -> None:
    path = Path(path)
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    with file_lock(path):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())


def read_jsonl(path: Path) -> list[dict]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    entries: list[dict] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
            if isinstance(item, dict):
                entries.append(item)
        except json.JSONDecodeError:
            continue
    return entries


# ---------------------------------------------------------------------------
# Pairing (salted SHA-256 hash only)
# ---------------------------------------------------------------------------
class AlreadyPairedError(RuntimeError):
    pass


def hash_pairing_code(code: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()


def create_pairing(
    base_dir: Path, platform: str = "both", force: bool = False
) -> tuple[str, list[str]]:
    """Write a one-time pairing code hash for the target platform(s).

    ``platform`` is ``telegram``, ``bale`` or ``both`` (one code valid once
    per platform). Returns ``(code, targets)``. Only salted SHA-256 hashes
    are stored in config.json; the plaintext code is never written anywhere.
    """
    if platform not in {"telegram", "bale", "both"}:
        raise ValueError("platform must be telegram, bale or both")
    targets = list(PLATFORMS) if platform == "both" else [platform]
    base_dir = Path(base_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    config_path = base_dir / "config.json"

    with file_lock(config_path):
        config = load_config(config_path)
        for name in targets:
            paired = config.get(CHAT_ID_KEYS[name])
            if paired is not None and not force:
                raise AlreadyPairedError(
                    f"{name} is already paired (chat {paired}); use --force to re-pair"
                )
        code = "BRG-" + secrets.token_hex(4).upper()
        for name in targets:
            if force:
                config[CHAT_ID_KEYS[name]] = None
            salt = secrets.token_hex(16)
            config["platforms"][name]["pairing"] = {
                "salt": salt,
                "sha256": hash_pairing_code(code, salt),
                "created_at": now_iso(),
            }
        _atomic_write_json(config_path, config)
    return code, targets


def pending_inbox(base_dir: Path, platform: str | None = None) -> list[dict]:
    base_dir = Path(base_dir)
    agent_state = _read_json(base_dir / "agent_state.json", {"acked_ids": []})
    acked = set(agent_state.get("acked_ids") or [])
    entries = [
        entry
        for entry in read_jsonl(base_dir / "inbox.jsonl")
        if entry.get("id") not in acked
    ]
    if platform:
        entries = [entry for entry in entries if entry.get("platform") == platform]
    return entries


def ack_inbox(
    base_dir: Path,
    ids: list[str] | None = None,
    platform: str | None = None,
) -> list[str]:
    """Mark inbox messages acked. ``ids=None`` acks every unread message."""
    base_dir = Path(base_dir)
    agent_path = base_dir / "agent_state.json"
    with file_lock(agent_path):
        agent_state = _read_json(agent_path, {"acked_ids": []})
        acked_list = list(agent_state.get("acked_ids") or [])
        acked_set = set(acked_list)
        if ids is None:
            targets = pending_inbox(base_dir, platform)
        else:
            wanted = {str(item) for item in ids}
            targets = [
                entry
                for entry in read_jsonl(base_dir / "inbox.jsonl")
                if str(entry.get("id")) in wanted
                and (platform is None or entry.get("platform") == platform)
            ]
        acked_now: list[str] = []
        for entry in targets:
            entry_id = str(entry.get("id") or "")
            if entry_id and entry_id not in acked_set:
                acked_list.append(entry_id)
                acked_set.add(entry_id)
                acked_now.append(entry_id)
        agent_state["acked_ids"] = acked_list[-ACKED_KEEP:]
        agent_state["last_ack_at"] = now_iso()
        _atomic_write_json(agent_path, agent_state)
    return acked_now


# ---------------------------------------------------------------------------
# Bridge daemon
# ---------------------------------------------------------------------------
class Bridge:
    def __init__(
        self,
        base_dir: Path,
        *,
        apis: dict[str, BotAPI] | None = None,
        log_stream=None,
        env: dict | None = None,
    ):
        self.base = Path(base_dir)
        self.base.mkdir(parents=True, exist_ok=True)
        self.config_path = self.base / "config.json"
        self.state_path = self.base / "state.json"
        self.agent_state_path = self.base / "agent_state.json"
        self.inbox_path = self.base / "inbox.jsonl"
        self.outbox_path = self.base / "outbox.jsonl"
        self.stopped_flag = self.base / "stopped.flag"

        self.lock = threading.Lock()  # protects in-memory status/config
        self._state_mutex = threading.RLock()
        self._outbox_mutex = threading.Lock()
        self.log_stream = log_stream
        self._env = env

        if not self.config_path.exists():
            _atomic_write_json(self.config_path, default_config())
        self.config = load_config(self.config_path)
        self.state = load_state(self.state_path)

        self.apis: dict[str, BotAPI] = dict(apis or {})
        self.platform_status: dict[str, dict] = {
            platform: {"state": "starting", "error": None, "bot": None}
            for platform in PLATFORMS
        }
        self.workers: dict[str, _PollWorker] = {}
        self.shutdown_event = threading.Event()
        self.stop_requested = False
        self.restart_requested = False
        self.halted_all = False
        self.started_at = time.time()
        self._outbox_thread: threading.Thread | None = None

    # -- logging (always redacted) ----------------------------------------
    def redact(self, text: object) -> str:
        secrets_list: list[str] = []
        for api in self.apis.values():
            secrets_list.extend(api.secrets)
        return redact(text, secrets_list)

    def log(self, message: object) -> None:
        line = f"[{datetime.now(TEHRAN).strftime('%Y-%m-%d %H:%M:%S')}] {self.redact(message)}"
        stream = self.log_stream if self.log_stream is not None else sys.stdout
        try:
            stream.write(line + "\n")
            stream.flush()
        except Exception:
            pass

    # -- config & pairing --------------------------------------------------
    def _apply_config(self, config: dict) -> None:
        with self.lock:
            self.config = config

    def paired_chat_id(self, platform: str) -> int | None:
        with self.lock:
            value = self.config.get(CHAT_ID_KEYS.get(platform, ""))
        if value is None or value == "":
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _try_pair(self, platform: str, chat_id: int, text: str) -> str:
        """Reload config from disk and check the one-time pairing code."""
        with file_lock(self.config_path):
            config = load_config(self.config_path)
            pairing = (
                (config.get("platforms") or {}).get(platform) or {}
            ).get("pairing")
            if not isinstance(pairing, dict):
                return "ignored_unpaired"
            salt = str(pairing.get("salt") or "")
            expected = str(pairing.get("sha256") or "")
            if not expected:
                return "ignored_unpaired"
            digest = hash_pairing_code(text.strip(), salt)
            if hmac.compare_digest(digest, expected):
                config[CHAT_ID_KEYS[platform]] = int(chat_id)
                config["platforms"][platform]["pairing"] = None
                _atomic_write_json(self.config_path, config)
                self._apply_config(config)
                return "paired"
            return "ignored_unpaired"

    def _set_platform_status(self, platform: str, state: str, error: str | None = None,
                             bot: str | None = None) -> None:
        with self.lock:
            status = self.platform_status.setdefault(
                platform, {"state": state, "error": None, "bot": None}
            )
            status["state"] = state
            status["error"] = self.redact(error) if error else None
            if bot is not None:
                status["bot"] = bot

    # -- state persistence -------------------------------------------------
    def _mutate_state(self, mutator) -> dict:
        with self._state_mutex:
            with file_lock(self.state_path):
                state = load_state(self.state_path)
                mutator(state)
                _atomic_write_json(self.state_path, state)
                self.state = state
                return state

    def get_offset(self, platform: str) -> int:
        with self.lock:
            return int((self.state.get("offsets") or {}).get(platform, 0) or 0)

    def save_offset(self, platform: str, offset: int, poll_at: str | None = None) -> None:
        def apply(state: dict) -> None:
            state.setdefault("offsets", {})[platform] = int(offset)
            if poll_at:
                state.setdefault("last_poll_at", {})[platform] = poll_at

        self._mutate_state(apply)

    def touch_poll_time(self, platform: str, poll_at: str) -> None:
        def apply(state: dict) -> None:
            state.setdefault("last_poll_at", {})[platform] = poll_at

        self._mutate_state(apply)

    def _append_inbox_entry(self, entry: dict) -> dict:
        with file_lock(self.inbox_path):
            def bump(state: dict) -> None:
                state["inbox_seq"] = int(state.get("inbox_seq", 0)) + 1

            state = self._mutate_state(bump)
            entry["seq"] = int(state.get("inbox_seq", 0))
            with self.inbox_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return entry

    def _mark_sent(self, entry_id: str) -> None:
        def apply(state: dict) -> None:
            ids = [str(x) for x in state.get("sent_outbox_ids") or []]
            if entry_id not in ids:
                ids.append(entry_id)
            state["sent_outbox_ids"] = ids[-OUTBOX_KEEP_SENT:]

        self._mutate_state(apply)

    # -- queues ------------------------------------------------------------
    def pending_outbox(self) -> list[dict]:
        sent = set(str(x) for x in (self.state.get("sent_outbox_ids") or []))
        return [
            entry
            for entry in read_jsonl(self.outbox_path)
            if str(entry.get("id") or "") not in sent
        ]

    def clear_pending_inbox(self) -> int:
        return len(ack_inbox(self.base, ids=None))

    # -- sending -----------------------------------------------------------
    def _default_platform(self) -> str | None:
        for platform in ("telegram", "bale"):
            if self.paired_chat_id(platform) is not None and platform in self.apis:
                return platform
        for platform in PLATFORMS:
            if self.paired_chat_id(platform) is not None:
                return platform
        return None

    def reply(self, platform: str, chat_id: int, text: str) -> None:
        api = self.apis.get(platform)
        if api is None:
            raise BotAPIError(
                f"no API client for platform {platform}", platform=platform
            )
        api.send_text(chat_id, text)

    def flush_outbox(self) -> int:
        with self._outbox_mutex:
            return self._flush_outbox_locked()

    def _flush_outbox_locked(self) -> int:
        sent_ids = set(str(x) for x in (self.state.get("sent_outbox_ids") or []))
        sent = 0
        for entry in read_jsonl(self.outbox_path):
            entry_id = str(entry.get("id") or "")
            if not entry_id or entry_id in sent_ids:
                continue
            platform = entry.get("platform") or self._default_platform()
            if not platform:
                continue
            api = self.apis.get(platform)
            if api is None:
                continue  # platform disabled or missing token; keep queued
            allowed = self.paired_chat_id(platform)
            if allowed is None:
                continue
            chat_id = entry.get("chat_id")
            if chat_id is not None and int(chat_id) != int(allowed):
                continue  # never deliver to anyone except the paired owner
            text = str(entry.get("text") or "")
            if not text.strip():
                self._mark_sent(entry_id)
                sent_ids.add(entry_id)
                continue
            try:
                api.send_text(int(allowed), text)
            except Exception as exc:
                self.log(f"outbox send error ({platform}): {self.redact(str(exc))}")
                continue  # leave queued; retry on next tick
            self._mark_sent(entry_id)
            sent_ids.add(entry_id)
            sent += 1
        return sent

    # -- incoming ----------------------------------------------------------
    def handle_update(
        self, platform: str, update: dict, received_at: float | None = None
    ) -> str:
        t0 = time.perf_counter() if received_at is None else received_at
        message = update.get("message")
        if not isinstance(message, dict):
            return "ignored_non_message"
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        chat_type = chat.get("type")
        if chat_id is None:
            return "ignored_no_chat"
        if chat_type in NON_PRIVATE_CHAT_TYPES or chat_type not in ALLOWED_PRIVATE_CHAT_TYPES:
            return "ignored_non_private"

        chat_id = int(chat_id)
        text = str(message.get("text") or message.get("caption") or "").strip()
        allowed = self.paired_chat_id(platform)

        if allowed is None:
            if not text:
                return "ignored_unpaired"
            result = self._try_pair(platform, chat_id, text)
            if result == "paired":
                self.reply(
                    platform,
                    chat_id,
                    "جفت شد ✅ از حالا همین‌جا بهم پیام بده.\n\n" + HELP_TEXT,
                )
                return "paired"
            self.log(
                f"ignored unpaired message platform={platform} chat_id={chat_id}"
            )
            return "ignored_unpaired"

        if chat_id != int(allowed):
            self.log(f"ignored message from stranger platform={platform} chat_id={chat_id}")
            return "ignored_stranger"

        if text.startswith("/"):
            return self.handle_command(platform, chat_id, text, t0=t0)

        entry = {
            "id": uuid.uuid4().hex,
            "platform": platform,
            "update_id": update.get("update_id"),
            "message_id": message.get("message_id"),
            "chat_id": chat_id,
            "from_id": (message.get("from") or {}).get("id"),
            "username": (message.get("from") or {}).get("username"),
            "text": text,
            "date": message.get("date"),
            "ts": now_iso(),
        }
        if not text:
            entry["non_text_keys"] = sorted(
                key
                for key in message
                if key
                in {
                    "photo",
                    "document",
                    "voice",
                    "audio",
                    "video",
                    "sticker",
                    "contact",
                    "location",
                }
            )
        self._append_inbox_entry(entry)
        api = self.apis.get(platform)
        if api is not None:
            try:
                api.call(
                    "sendChatAction",
                    {"chat_id": chat_id, "action": "typing"},
                    timeout=5.0,
                )
            except Exception:
                pass
        return "queued"

    # -- instant commands --------------------------------------------------
    def handle_command(
        self, platform: str, chat_id: int, text: str, t0: float | None = None
    ) -> str:
        t0 = time.perf_counter() if t0 is None else t0
        parts = text.split()
        command = parts[0].split("@", 1)[0].lower()
        arg = parts[1].lower() if len(parts) > 1 else ""
        label = PLATFORM_LABELS_FA.get(platform, platform)

        if command in {"/start", "/help"}:
            self.reply(platform, chat_id, HELP_TEXT)
        elif command == "/ping":
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.reply(
                platform,
                chat_id,
                f"pong 🏓 — {fa_digits(f'{elapsed_ms:.2f}')} ms",
            )
        elif command == "/time":
            tehran_now = datetime.now(TEHRAN)
            utc_now = datetime.now(timezone.utc)
            self.reply(
                platform,
                chat_id,
                f"ساعت تهران: {fa_digits(tehran_now.strftime('%Y-%m-%d %H:%M:%S'))}\n"
                f"UTC: {fa_digits(utc_now.strftime('%Y-%m-%d %H:%M:%S'))}",
            )
        elif command == "/id":
            self.reply(
                platform,
                chat_id,
                f"شناسهٔ چت تو ({label}): {fa_digits(chat_id)}",
            )
        elif command == "/version":
            self.reply(platform, chat_id, f"پل تلگرام + بله نسخهٔ {fa_digits(VERSION)}")
        elif command == "/status":
            self.reply(platform, chat_id, self.status_text())
        elif command == "/clear":
            cleared = self.clear_pending_inbox()
            self.reply(
                platform,
                chat_id,
                f"صف پاک شد؛ {fa_digits(cleared)} پیام کنار گذاشته شد.",
            )
        elif command == "/restart":
            self.reply(platform, chat_id, "دارم پل رو دوباره راه می‌اندازم…")
            self.request_restart()
        elif command == "/stop":
            if arg == "confirm":
                self.reply(
                    platform,
                    chat_id,
                    "پل خاموش شد. برای روشن‌کردنش دوباره از start.sh استفاده کن یا بهم بگو.",
                )
                # The inbox hook respects this flag and will not revive a
                # bridge the owner deliberately stopped. start.sh clears it.
                try:
                    self.stopped_flag.write_text("stopped\n", encoding="utf-8")
                except OSError:
                    pass
                self.request_stop()
            else:
                self.reply(platform, chat_id, "برای خاموش‌کردن بنویس: /stop confirm")
        else:
            self.reply(platform, chat_id, "این دستور رو نمی‌شناسم. /help رو بفرست.")
        return "command"

    def status_text(self) -> str:
        uptime = int(max(0, time.time() - self.started_at))
        minutes, seconds = divmod(uptime, 60)
        hours, minutes = divmod(minutes, 60)
        if hours:
            up = f"{fa_digits(hours)} ساعت و {fa_digits(minutes)} دقیقه"
        elif minutes:
            up = f"{fa_digits(minutes)} دقیقه و {fa_digits(seconds)} ثانیه"
        else:
            up = f"{fa_digits(seconds)} ثانیه"

        lines = [
            f"📊 وضعیت پل نسخهٔ {fa_digits(VERSION)}",
            f"مدت روشن بودن: {up}",
        ]
        with self.lock:
            statuses = {p: dict(self.platform_status.get(p) or {}) for p in PLATFORMS}
            config = self.config
        state_fa = {
            "polling": "فعال ✅",
            "backoff": "تلاش دوباره ⏳",
            "halted": "متوقف ⛔",
            "disabled": "غیرفعال ⏸",
            "config_error": "خطای تنظیمات ⚠️",
            "starting": "در حال شروع",
        }
        for platform in PLATFORMS:
            pcfg = (config.get("platforms") or {}).get(platform) or {}
            label = PLATFORM_LABELS_FA[platform]
            paired_id = self.paired_chat_id(platform)
            status = statuses.get(platform) or {}
            state = status.get("state") or (
                "disabled" if not pcfg.get("enabled", False) else "starting"
            )
            state_label = state_fa.get(state, state)
            bot_username = status.get("bot")
            bot_part = f" — @{bot_username}" if bot_username else ""
            paired_part = (
                f"جفت‌شده ({fa_digits(paired_id)})" if paired_id is not None else "جفت نشده"
            )
            lines.append(f"{label}: {state_label} | {paired_part}{bot_part}")
        pending = len(pending_inbox(self.base))
        outbox_pending = len(self.pending_outbox())
        lines.append(f"صف ورودی پردازش‌نشده: {fa_digits(pending)} پیام")
        lines.append(f"صف خروجی در انتظار: {fa_digits(outbox_pending)} پیام")
        return "\n".join(lines)

    # -- lifecycle controls ------------------------------------------------
    def request_stop(self) -> None:
        self.stop_requested = True
        self.shutdown_event.set()

    def request_restart(self) -> None:
        self.restart_requested = True
        self.shutdown_event.set()

    def build_api(self, platform: str) -> BotAPI:
        """Return (and cache) the BotAPI client for one platform from config."""
        if platform in self.apis:
            return self.apis[platform]
        pcfg = (self.config.get("platforms") or {}).get(platform) or {}
        api = BotAPI(
            platform,
            base_url=pcfg.get("base_url"),
            token_env=pcfg.get("token_env"),
            token_file=pcfg.get("token_file"),
            vault_credential=pcfg.get("vault_credential"),
            proxy_url=pcfg.get("proxy_url"),
            proxy_env=pcfg.get("proxy_env"),
            max_message_chars=int(self.config.get("message_limit", 4096) or 4096),
            env=self._env,
        )
        self.apis[platform] = api
        return api

    def setup_apis(self) -> list[str]:
        """Build BotAPI clients for enabled platforms; returns active list."""
        active: list[str] = []
        for platform in PLATFORMS:
            pcfg = (self.config.get("platforms") or {}).get(platform) or {}
            if not pcfg.get("enabled", False):
                self._set_platform_status(platform, "disabled")
                continue
            try:
                self.build_api(platform)
                active.append(platform)
            except (TokenError, ValueError) as exc:
                self._set_platform_status(platform, "config_error", error=self.redact(str(exc)))
                self.log(f"{platform} disabled: {self.redact(str(exc))}")
            except Exception as exc:
                self._set_platform_status(platform, "config_error", error=self.redact(str(exc)))
                self.log(f"{platform} setup error: {self.redact(str(exc))}")
        return active

    def active_platforms(self) -> list[str]:
        return [p for p in PLATFORMS if p in self.apis]

    # -- polling -----------------------------------------------------------
    def poll_once(self, platform: str, timeout: int = 0) -> int:
        api = self.apis[platform]
        offset = self.get_offset(platform)
        updates = api.call(
            "getUpdates",
            {
                "offset": offset,
                "timeout": int(timeout),
                "allowed_updates": ["message"],
            },
            timeout=int(timeout) + 10,
        ) or []
        count = 0
        for update in updates:
            received_at = time.perf_counter()
            try:
                self.handle_update(platform, update, received_at=received_at)
            except Exception as exc:
                self.log(f"{platform} handle error: {self.redact(str(exc))}")
            offset = int(update.get("update_id", 0)) + 1
            self.save_offset(platform, offset, poll_at=now_iso())
            count += 1
        return count

    def _outbox_loop(self) -> None:
        interval = float(self.config.get("outbox_poll_interval", 0.3) or 0.3)
        while not self.shutdown_event.is_set():
            try:
                self.flush_outbox()
            except Exception as exc:
                self.log(f"outbox error: {self.redact(str(exc))}")
            self.shutdown_event.wait(interval)

    def run(self) -> int:
        self.started_at = time.time()
        self.shutdown_event.clear()
        self.stop_requested = False
        self.restart_requested = False
        self.halted_all = False

        active = self.setup_apis()
        if not active:
            self.log("no platform configured with a token; exiting with 78")
            return 78

        for platform in active:
            worker = _PollWorker(self, platform, self.apis[platform])
            self.workers[platform] = worker
        self._outbox_thread = threading.Thread(
            target=self._outbox_loop, name="outbox", daemon=True
        )
        self._outbox_thread.start()
        for worker in self.workers.values():
            worker.start()

        self.log(
            f"telegram-bale bridge v{VERSION} started; platforms={','.join(active)}"
        )

        while not self.shutdown_event.is_set():
            time.sleep(0.05)
            if self.workers and all(not w.is_alive() for w in self.workers.values()):
                with self.lock:
                    if all(
                        (self.platform_status.get(p) or {}).get("state") == "halted"
                        for p in self.workers
                    ):
                        self.halted_all = True
                self.shutdown_event.set()

        # Graceful-ish shutdown: don't block forever on another platform's
        # long poll; give workers a short grace window then drop sockets.
        for worker in self.workers.values():
            worker.join(timeout=1.5)
        if self._outbox_thread is not None:
            self._outbox_thread.join(timeout=1.0)
        try:
            self.flush_outbox()
        except Exception:
            pass
        for api in self.apis.values():
            api.close()

        if self.restart_requested:
            return 75
        if self.halted_all:
            return 78
        return 0

    # -- summaries for CLIs ------------------------------------------------
    def check_config_summary(self) -> dict:
        platforms = {}
        for platform in PLATFORMS:
            pcfg = (self.config.get("platforms") or {}).get(platform) or {}
            pairing = pcfg.get("pairing")
            platforms[platform] = {
                "enabled": bool(pcfg.get("enabled", False)),
                "paired": self.paired_chat_id(platform) is not None,
                "pairing_code_set": isinstance(pairing, dict) and bool(pairing.get("sha256")),
                "chat_id": self.paired_chat_id(platform),
                "offset": self.get_offset(platform),
                "last_poll_at": (self.state.get("last_poll_at") or {}).get(platform),
            }
        return {
            "version": VERSION,
            "platforms": platforms,
            "pending_inbox": len(pending_inbox(self.base)),
            "pending_outbox": len(self.pending_outbox()),
        }


class _PollWorker(threading.Thread):
    """One long-polling worker per platform; fully independent threads."""

    def __init__(self, bridge: Bridge, platform: str, api: BotAPI):
        super().__init__(name=f"poll-{platform}", daemon=True)
        self.bridge = bridge
        self.platform = platform
        self.api = api
        self.offset = bridge.get_offset(platform)

    def run(self) -> None:
        bridge = self.bridge
        platform = self.platform

        # getMe proves the credential and gives /status the bot username.
        try:
            me = self.api.get_me(timeout=10.0)
            username = me.get("username")
            bridge._set_platform_status(platform, "polling", error=None, bot=username)
            bridge.log(f"{platform}: connected as @{username or 'unknown'}")
        except BotAPIError as exc:
            if exc.error_code in {401, 403, 404}:
                bridge._set_platform_status(platform, "halted", error=str(exc))
                bridge.log(f"{platform} halted: {exc}")
                return
            bridge.log(f"{platform} getMe warning: {exc}")
        except Exception as exc:
            bridge.log(f"{platform} getMe warning: {bridge.redact(str(exc))}")

        poll_timeout = int(bridge.config.get("long_poll_timeout", 25) or 25)
        backoff = 1.0
        while not bridge.shutdown_event.is_set():
            try:
                updates = self.api.call(
                    "getUpdates",
                    {
                        "offset": int(self.offset),
                        "timeout": poll_timeout,
                        "allowed_updates": ["message"],
                    },
                    timeout=poll_timeout + 10,
                ) or []
                bridge._set_platform_status(platform, "polling", error=None)
                polled_at = now_iso()
                if updates:
                    for update in updates:
                        received_at = time.perf_counter()
                        try:
                            bridge.handle_update(
                                platform, update, received_at=received_at
                            )
                        except Exception as exc:
                            bridge.log(
                                f"{platform} handle error: {bridge.redact(str(exc))}"
                            )
                        self.offset = int(update.get("update_id", 0)) + 1
                        bridge.save_offset(platform, self.offset, poll_at=polled_at)
                        if bridge.shutdown_event.is_set():
                            break
                else:
                    bridge.touch_poll_time(platform, polled_at)
                backoff = 1.0
            except BotAPIError as exc:
                if exc.error_code in {401, 403, 404}:
                    bridge._set_platform_status(platform, "halted", error=str(exc))
                    bridge.log(f"{platform} halted ({exc.error_code}): {exc}")
                    return
                wait = exc.retry_after or (30 if exc.error_code == 409 else backoff)
                wait = min(float(wait), 60.0)
                bridge._set_platform_status(platform, "backoff", error=str(exc))
                bridge.log(
                    f"{platform} error: {exc} — retrying in {int(wait)}s"
                )
                bridge.shutdown_event.wait(wait)
                backoff = min(backoff * 2, 30.0)
            except Exception as exc:
                bridge._set_platform_status(
                    platform, "backoff", error=bridge.redact(str(exc))
                )
                bridge.log(f"{platform} bridge error: {bridge.redact(str(exc))}")
                bridge.shutdown_event.wait(backoff)
                backoff = min(backoff * 2, 30.0)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default=None, help="bridge data dir (default: script dir)")
    parser.add_argument(
        "--once", action="store_true",
        help="flush outbox, poll each enabled platform once, flush again, exit",
    )
    parser.add_argument(
        "--check-config", action="store_true",
        help="print pairing/queue summary as JSON (no secrets) and exit",
    )
    args = parser.parse_args()

    base = Path(args.dir).resolve() if args.dir else Path(__file__).resolve().parent
    bridge = Bridge(base)

    if args.check_config:
        print(json.dumps(bridge.check_config_summary(), ensure_ascii=False))
        return 0

    if args.once:
        active = bridge.setup_apis()
        if not active:
            print("no platform configured with a token", file=sys.stderr)
            return 78
        bridge.flush_outbox()
        total = 0
        for platform in active:
            total += bridge.poll_once(platform, timeout=0)
        bridge.flush_outbox()
        print(
            f"polled once; {total} update(s); paired "
            f"telegram={bridge.paired_chat_id('telegram') is not None} "
            f"bale={bridge.paired_chat_id('bale') is not None}"
        )
        return 0

    def _signal(_signum, _frame):
        bridge.request_stop()

    signal.signal(signal.SIGTERM, _signal)
    signal.signal(signal.SIGINT, _signal)
    return bridge.run()


if __name__ == "__main__":
    raise SystemExit(main())
