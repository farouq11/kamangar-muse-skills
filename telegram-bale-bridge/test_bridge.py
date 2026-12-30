#!/usr/bin/env python3
"""Comprehensive offline test suite for the unified Telegram + Bale bridge.

Runs against an in-process mock Bot API HTTP server simulating Telegram AND
Bale concurrently (two independent ThreadingHTTPServer instances on 127.0.0.1).

Run:  python3 test_bridge.py
"""

from __future__ import annotations

import hashlib
import http.server
import io
import json
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BRIDGE_DIR))

import bot_api  # noqa: E402
from bot_api import (  # noqa: E402
    VERSION,
    BotAPI,
    BotAPIError,
    redact,
    split_text,
)
from bridge import (  # noqa: E402
    AlreadyPairedError,
    Bridge,
    ack_inbox,
    create_pairing,
    default_config,
    fa_digits,
    hash_pairing_code,
    load_config,
    pending_inbox,
    read_jsonl,
)

TG_TOKEN = "1000001:AAFakeTelegramToken_abcdefghijklmnopqrstuv"
BALE_TOKEN = "2000002:AAGFakeBaleToken_abcdefghijklmnopqrstuvwxyz"
WRONG_TG_TOKEN = "8888888:AAWrongTelegramToken_zzzzzzzzzzzzzzzzzzzz"

_FA2EN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٫", "0123456789.")


def fa2en(text: str) -> str:
    return str(text).translate(_FA2EN)


def wait_until(predicate, timeout: float = 3.0, interval: float = 0.01) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


# ---------------------------------------------------------------------------
# In-process mock Bot API server
# ---------------------------------------------------------------------------
class _MockHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *args):  # silence default stderr logging
        pass

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):  # noqa: N802
        mock: MockBotServer = self.server.mock  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            params = json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            params = {}
        path = urllib.parse.urlsplit(self.path).path
        match = re.match(r"^/bot([^/]+)/([A-Za-z0-9_]+)$", path)
        if not match or match.group(1) != mock.token:
            with mock.lock:
                mock.unauthorized += 1
                mock.api_calls += 1
            self._reply(
                401,
                {
                    "ok": False,
                    "error_code": 401,
                    "description": "Unauthorized (token echoed: "
                    + (match.group(1) if match else "none")
                    + ")",
                },
            )
            return
        method = match.group(2)
        now = time.perf_counter()
        with mock.lock:
            mock.api_calls += 1
            mock.methods.append((method, dict(params), now))
            fail = mock.fail_next
            mock.fail_next = None
        if fail is not None:
            status, code, description = fail
            self._reply(
                status, {"ok": False, "error_code": code, "description": description}
            )
            return

        if method == "getMe":
            self._reply(
                200,
                {
                    "ok": True,
                    "result": {
                        "id": 999001,
                        "is_bot": True,
                        "first_name": mock.platform.title(),
                        "username": f"{mock.platform}_mock_bot",
                    },
                },
            )
            return

        if method == "getUpdates":
            offset = int(params.get("offset") or 0)
            timeout = float(params.get("timeout") or 0)
            with mock.lock:
                mock.offset_requests.append((offset, now))
                mock.get_updates_calls += 1
                hang = mock.hang_get_updates
            if hang:
                time.sleep(hang)
            deadline = time.monotonic() + min(timeout, 5.0)
            with mock.cond:
                while True:
                    updates = [
                        u for u in mock.updates if int(u.get("update_id", 0)) >= offset
                    ]
                    if updates:
                        result = updates
                        break
                    remaining = deadline - time.monotonic()
                    if timeout <= 0 or remaining <= 0:
                        result = []
                        break
                    mock.cond.wait(remaining)
            self._reply(200, {"ok": True, "result": result})
            return

        if method == "sendMessage":
            chat_id = params.get("chat_id")
            text = str(params.get("text") or "")
            with mock.cond:
                message_id = len(mock.sent) + 1
                mock.sent.append(
                    {
                        "chat_id": chat_id,
                        "text": text,
                        "ts": time.perf_counter(),
                        "message_id": message_id,
                    }
                )
                mock.cond.notify_all()
            self._reply(
                200,
                {
                    "ok": True,
                    "result": {
                        "message_id": message_id,
                        "chat": {"id": chat_id, "type": "private"},
                        "text": text,
                        "date": int(time.time()),
                    },
                },
            )
            return

        if method == "sendChatAction":
            with mock.lock:
                mock.actions.append(dict(params))
            self._reply(200, {"ok": True, "result": True})
            return

        if method == "getChat":
            chat_id = params.get("chat_id")
            self._reply(
                200,
                {
                    "ok": True,
                    "result": {
                        "id": chat_id,
                        "type": "private",
                        "username": "owner",
                    },
                },
            )
            return

        if method == "editMessageText":
            self._reply(
                200,
                {
                    "ok": True,
                    "result": {
                        "message_id": params.get("message_id", 1),
                        "text": params.get("text", ""),
                    },
                },
            )
            return

        self._reply(
            200,
            {
                "ok": True,
                "result": True,
            },
        )


class MockBotServer:
    """In-process HTTP server mimicking one platform's Bot API."""

    def __init__(self, platform: str, token: str):
        self.platform = platform
        self.token = token
        self.lock = threading.Lock()
        self.cond = threading.Condition(self.lock)
        self.updates: list[dict] = []
        self.next_update_id = 1
        self.sent: list[dict] = []
        self.actions: list[dict] = []
        self.methods: list[tuple] = []
        self.offset_requests: list[tuple] = []
        self.api_calls = 0
        self.unauthorized = 0
        self.get_updates_calls = 0
        self.fail_next: tuple | None = None
        self.hang_get_updates = 0.0

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
        self.httpd.daemon_threads = True
        self.httpd.mock = self  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, name=f"mock-{platform}", daemon=True
        )
        self._thread.start()

    # -- test helpers ------------------------------------------------------
    def push(
        self,
        chat_id: int,
        text: str,
        *,
        chat_type: str = "private",
        username: str = "owner",
        message_id: int | None = None,
        extra: dict | None = None,
    ) -> dict:
        with self.cond:
            uid = self.next_update_id
            self.next_update_id += 1
            message = {
                "message_id": message_id or uid,
                "date": int(time.time()),
                "chat": {"id": chat_id, "type": chat_type},
                "from": {"id": chat_id, "username": username},
                "text": text,
            }
            if extra:
                message.update(extra)
            update = {"update_id": uid, "message": message}
            self.updates.append(update)
            self.cond.notify_all()
            return update

    def sent_len(self) -> int:
        with self.lock:
            return len(self.sent)

    def sent_after(self, start: int) -> list[dict]:
        with self.lock:
            return list(self.sent[start:])

    def texts(self) -> list[str]:
        with self.lock:
            return [item["text"] for item in self.sent]

    def wait_sent(self, start: int, count: int = 1, timeout: float = 3.0) -> list[dict]:
        if not wait_until(lambda: self.sent_len() >= start + count, timeout):
            raise AssertionError(
                f"{self.platform}: expected {count} new message(s), "
                f"got {self.sent_len() - start}"
            )
        return self.sent_after(start)[:count]

    def wait_inbox(self, base: Path, count: int, timeout: float = 3.0) -> list[dict]:
        if not wait_until(lambda: len(pending_inbox(base)) >= count, timeout):
            raise AssertionError(
                f"expected {count} pending inbox, got {len(pending_inbox(base))}"
            )
        return pending_inbox(base)

    def close(self) -> None:
        try:
            self.httpd.shutdown()
        except Exception:
            pass
        try:
            self.httpd.server_close()
        except Exception:
            pass


def write_config(
    base: Path,
    tg_port: int,
    bale_port: int,
    *,
    tg_enabled: bool = True,
    bale_enabled: bool = True,
    long_poll_timeout: int = 1,
) -> Path:
    cfg = default_config()
    cfg["long_poll_timeout"] = long_poll_timeout
    cfg["outbox_poll_interval"] = 0.05
    cfg["platforms"]["telegram"]["enabled"] = tg_enabled
    cfg["platforms"]["telegram"]["base_url"] = f"http://127.0.0.1:{tg_port}/bot{{token}}"
    cfg["platforms"]["bale"]["enabled"] = bale_enabled
    cfg["platforms"]["bale"]["base_url"] = f"http://127.0.0.1:{bale_port}/bot{{token}}"
    path = base / "config.json"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class Harness:
    """Temp dir + two mock servers + a running Bridge in a background thread."""

    def __init__(self, *, long_poll_timeout: int = 1, tg_enabled: bool = True,
                 bale_enabled: bool = True, env: dict | None = None):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.tg = MockBotServer("telegram", TG_TOKEN)
        self.bale = MockBotServer("bale", BALE_TOKEN)
        write_config(
            self.dir,
            self.tg.port,
            self.bale.port,
            tg_enabled=tg_enabled,
            bale_enabled=bale_enabled,
            long_poll_timeout=long_poll_timeout,
        )
        self.log_stream = io.StringIO()
        self.env = {
            "TELEGRAM_BOT_TOKEN": TG_TOKEN,
            "BALE_BOT_TOKEN": BALE_TOKEN,
        }
        if env:
            self.env.update(env)
        self.bridge: Bridge | None = None
        self.thread: threading.Thread | None = None
        self.exit_code: int | None = None

    def _run(self) -> None:
        assert self.bridge is not None
        self.exit_code = self.bridge.run()

    def start_bridge(self) -> Bridge:
        self.bridge = Bridge(self.dir, log_stream=self.log_stream, env=self.env)
        self.thread = threading.Thread(target=self._run, name="bridge-test", daemon=True)
        self.thread.start()
        return self.bridge

    def wait_polling(self, timeout: float = 4.0) -> None:
        if not wait_until(
            lambda: self.tg.get_updates_calls >= 1 and self.bale.get_updates_calls >= 1,
            timeout,
        ):
            raise AssertionError("bridge workers did not start polling both platforms")
        # give getMe a moment to finish
        if not wait_until(
            lambda: (self.bridge.platform_status["telegram"]["state"] == "polling"
                     and self.bridge.platform_status["bale"]["state"] == "polling"),
            timeout,
        ):
            raise AssertionError("bridge platform status did not reach polling")

    def pair(self, platform: str = "both") -> str:
        code, _ = create_pairing(self.dir, platform)
        return code

    def pair_both(self, tg_chat: int = 111, bale_chat: int = 222) -> None:
        code = self.pair("both")
        tg_start = self.tg.sent_len()
        self.tg.push(tg_chat, code)
        self.tg.wait_sent(tg_start, 1, timeout=3.0)
        bale_start = self.bale.sent_len()
        self.bale.push(bale_chat, code)
        self.bale.wait_sent(bale_start, 1, timeout=3.0)

    def stop_bridge(self) -> None:
        if self.bridge is not None:
            self.bridge.request_stop()
        if self.thread is not None:
            self.thread.join(timeout=6.0)
            assert not self.thread.is_alive(), "bridge thread did not stop"

    def close(self) -> None:
        try:
            if self.bridge is not None and self.thread is not None and self.thread.is_alive():
                self.stop_bridge()
        finally:
            self.tg.close()
            self.bale.close()
            self.tmp.cleanup()


def run_cli(script: str, base: Path, *args: str, input_text: str | None = None,
            timeout: float = 20.0, extra_env: dict | None = None):
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("TELEGRAM_PROXY_URL", "BALE_PROXY_URL", "TELEGRAM_BOT_TOKEN",
                     "BALE_BOT_TOKEN", "PICKLE_FORWARD_PROXY")
    }
    env["TELEGRAM_BOT_TOKEN"] = TG_TOKEN
    env["BALE_BOT_TOKEN"] = BALE_TOKEN
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(BRIDGE_DIR / script), "--dir", str(base), *args],
        input=input_text,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def make_update(update_id: int, chat_id: int, text: str, chat_type: str = "private") -> dict:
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


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
def test_01_token_redaction_in_api_errors():
    tg = MockBotServer("telegram", TG_TOKEN)
    try:
        api = BotAPI(
            "telegram",
            base_url=f"http://127.0.0.1:{tg.port}/bot{{token}}",
            token=TG_TOKEN,
            timeout=5.0,
        )
        assert TG_TOKEN not in repr(api) and "***" in repr(api)
        assert TG_TOKEN not in str(api)

        # Error description echoing the token URL must be redacted.
        tg.fail_next = (
            500,
            500,
            f"upstream failed for https://api.telegram.org/bot{TG_TOKEN}/getMe",
        )
        try:
            api.call("getMe")
            raise AssertionError("expected BotAPIError")
        except BotAPIError as exc:
            message = str(exc)
            assert TG_TOKEN not in message, message
            assert "***" in message
            assert exc.error_code == 500
            assert exc.method == "getMe"
            assert exc.platform == "telegram"

        # Network error (unreachable port) also carries no token.
        dead = BotAPI(
            "telegram",
            base_url="http://127.0.0.1:1/bot{token}",
            token=TG_TOKEN,
            timeout=2.0,
        )
        try:
            dead.call("getMe")
            raise AssertionError("expected BotAPIError")
        except BotAPIError as exc:
            assert TG_TOKEN not in str(exc)
            assert "network error" in str(exc)

        # Generic redaction masks token-shaped strings, surrogates, bearers.
        blob = redact(f"x {TG_TOKEN} hsurr:abc123def Bearer s3cr3t.token")
        assert TG_TOKEN not in blob
        assert "hsurr:" not in blob
        assert "abc123def" not in blob
        assert "s3cr3t.token" not in blob
        assert blob.count("***") == 3
        api.close()
        dead.close()
    finally:
        tg.close()


def test_02_split_text_chunking():
    para = "این یک جملهٔ آزمایشی برای تست تکه‌کردن پیام است. " * 12
    text = "\n\n".join(f"[{i}] {para}" for i in range(22))
    assert len(text) > 4096 * 2
    chunks = split_text(text, 4096)
    assert len(chunks) >= 3
    assert all(0 < len(c) <= 4096 for c in chunks)
    assert "".join("".join(c.split()) for c in chunks) == "".join(text.split())

    hard = "x" * 5000
    hard_chunks = split_text(hard, 4096)
    assert [len(c) for c in hard_chunks] == [4096, 904]
    assert "".join(hard_chunks) == hard

    assert split_text("", 4096) == []
    assert split_text("   ", 4096) == []
    assert split_text("short", 4096) == ["short"]
    assert split_text("a" * 4096, 4096) == ["a" * 4096]


def test_03_pairing_hash_storage_and_rules():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        code, targets = create_pairing(base, "both")
        assert targets == ["telegram", "bale"]
        assert re.fullmatch(r"BRG-[0-9A-F]{8}", code)
        raw = (base / "config.json").read_text(encoding="utf-8")
        assert code not in raw, "plaintext pairing code must never hit disk"
        cfg = json.loads(raw)
        for platform in ("telegram", "bale"):
            pairing = cfg["platforms"][platform]["pairing"]
            assert set(pairing) >= {"salt", "sha256", "created_at"}
            assert len(pairing["salt"]) == 32
            assert len(pairing["sha256"]) == 64
            assert pairing["sha256"] == hash_pairing_code(code, pairing["salt"])
            # salted: hash differs from plain sha256 of the code
            assert pairing["sha256"] != hashlib.sha256(code.encode()).hexdigest()
        assert cfg["telegram_chat_id"] is None and cfg["bale_chat_id"] is None

        # Separate platform code only lives under that platform.
        code_tg, tg_targets = create_pairing(base, "telegram")
        assert tg_targets == ["telegram"]
        cfg = json.loads((base / "config.json").read_text(encoding="utf-8"))
        assert cfg["platforms"]["telegram"]["pairing"]["sha256"] == hash_pairing_code(
            code_tg, cfg["platforms"]["telegram"]["pairing"]["salt"]
        )
        # Bale's pairing from the previous "both" call is untouched.
        assert cfg["platforms"]["bale"]["pairing"]["sha256"] == hash_pairing_code(
            code, cfg["platforms"]["bale"]["pairing"]["salt"]
        )

        # Already paired -> refuses unless --force.
        cfg["telegram_chat_id"] = 555
        (base / "config.json").write_text(json.dumps(cfg), encoding="utf-8")
        try:
            create_pairing(base, "telegram")
            raise AssertionError("expected AlreadyPairedError")
        except AlreadyPairedError:
            pass
        code_force, _ = create_pairing(base, "telegram", force=True)
        cfg = json.loads((base / "config.json").read_text(encoding="utf-8"))
        assert cfg["telegram_chat_id"] is None
        raw = (base / "config.json").read_text(encoding="utf-8")
        assert code_force not in raw


def test_04_instant_commands_unit():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        tg = MockBotServer("telegram", TG_TOKEN)
        bale = MockBotServer("bale", BALE_TOKEN)
        try:
            write_config(base, tg.port, bale.port)
            cfg = load_config(base / "config.json")
            cfg["telegram_chat_id"] = 111
            cfg["bale_chat_id"] = 222
            (base / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
            env = {"TELEGRAM_BOT_TOKEN": TG_TOKEN, "BALE_BOT_TOKEN": BALE_TOKEN}
            bridge = Bridge(base, env=env, log_stream=io.StringIO())
            bridge.build_api("telegram")
            bridge.build_api("bale")
            bridge._set_platform_status("telegram", "polling", bot="telegram_mock_bot")
            bridge._set_platform_status("bale", "polling", bot="bale_mock_bot")
            bridge.started_at = time.time() - 3725  # > 1 hour uptime

            # /ping reports processing latency in ms.
            assert bridge.handle_update("telegram", make_update(1, 111, "/ping")) == "command"
            ping_reply = tg.sent[-1]["text"]
            match = re.search(r"([0-9۰-۹]+[.٫][0-9۰-۹]+)\s*ms", ping_reply)
            assert match, ping_reply
            ping_ms = float(fa2en(match.group(1)))
            assert 0.0 <= ping_ms < 100.0, ping_ms

            # /status: uptime, both platform states, queue counts, pairing.
            assert bridge.handle_update("bale", make_update(2, 222, "/status")) == "command"
            status = bale.sent[-1]["text"]
            assert "تلگرام" in status and "بله" in status
            assert "فعال" in status
            assert "جفت‌شده" in status
            assert "صف ورودی" in status and "صف خروجی" in status
            assert "۱ ساعت" in status

            # /time: Tehran + UTC.
            assert bridge.handle_update("telegram", make_update(3, 111, "/time")) == "command"
            time_reply = tg.sent[-1]["text"]
            assert "ساعت تهران:" in time_reply and "UTC:" in time_reply
            assert re.search(r"[۰-۹]{4}-[۰-۹]{2}-[۰-۹]{2}", time_reply)

            # /id shows the platform + chat id in Persian digits.
            assert bridge.handle_update("telegram", make_update(4, 111, "/id")) == "command"
            assert fa_digits(111) in tg.sent[-1]["text"]
            assert "تلگرام" in tg.sent[-1]["text"]

            # /help and /start.
            for command in ("/help", "/start"):
                assert bridge.handle_update("telegram", make_update(5, 111, command)) == "command"
                assert "/ping" in tg.sent[-1]["text"]
                assert "/stop confirm" in tg.sent[-1]["text"]

            # /version.
            assert bridge.handle_update("telegram", make_update(6, 111, "/version")) == "command"
            assert fa2en(tg.sent[-1]["text"]).find(VERSION) != -1

            # Unknown command.
            assert bridge.handle_update("telegram", make_update(7, 111, "/nope")) == "command"
            assert "نمی‌شناسم" in tg.sent[-1]["text"]

            # /stop without confirm must NOT stop.
            assert bridge.handle_update("telegram", make_update(8, 111, "/stop")) == "command"
            assert "confirm" in tg.sent[-1]["text"]
            assert bridge.stop_requested is False
            assert not (base / "stopped.flag").exists()

            # /stop confirm stops and writes stopped.flag.
            assert bridge.handle_update("telegram", make_update(9, 111, "/stop confirm")) == "command"
            assert bridge.stop_requested is True
            assert bridge.shutdown_event.is_set()
            assert (base / "stopped.flag").exists()

            # Reset and check /restart.
            bridge.stop_requested = False
            bridge.restart_requested = False
            bridge.shutdown_event.clear()
            (base / "stopped.flag").unlink()
            assert bridge.handle_update("telegram", make_update(10, 111, "/restart")) == "command"
            assert bridge.restart_requested is True
            assert bridge.shutdown_event.is_set()

            # Queue a message then /clear empties the pending inbox.
            bridge.restart_requested = False
            bridge.shutdown_event.clear()
            assert bridge.handle_update("bale", make_update(11, 222, "سلام")) == "queued"
            assert len(pending_inbox(base)) == 1
            assert bridge.handle_update("bale", make_update(12, 222, "/clear")) == "command"
            assert "۱ پیام" in bale.sent[-1]["text"]
            assert pending_inbox(base) == []

            # Non-private chats and strangers are rejected.
            assert bridge.handle_update("telegram", make_update(13, 111, "x", "group")) == "ignored_non_private"
            assert bridge.handle_update("telegram", make_update(14, 999, "x")) == "ignored_stranger"
            assert bridge.handle_update("telegram", {"update_id": 15, "edited_message": {}}) == "ignored_non_message"
            assert pending_inbox(base) == []
        finally:
            tg.close()
            bale.close()


def test_05_e2e_pairing_flow_concurrent():
    h = Harness()
    try:
        bridge = h.start_bridge()
        h.wait_polling()
        # Both workers connected, /status reports polling via getMe usernames.
        assert bridge.platform_status["telegram"]["bot"] == "telegram_mock_bot"
        assert bridge.platform_status["bale"]["bot"] == "bale_mock_bot"

        # 1) Unpaired chat without a code is ignored silently (no reply).
        h.tg.push(111, "hello before pair")
        time.sleep(0.25)
        assert h.tg.sent_len() == 0

        # 2) Wrong code is ignored silently.
        h.tg.push(111, "BRG-WRONGCODE")
        time.sleep(0.25)
        assert h.tg.sent_len() == 0

        # 3) Valid shared code in a group chat is rejected (non-private).
        code = h.pair("both")
        h.tg.push(111, code, chat_type="group")
        time.sleep(0.25)
        assert h.tg.sent_len() == 0
        cfg = load_config(h.dir / "config.json")
        assert cfg["telegram_chat_id"] is None

        # 4) Valid code in a private chat pairs Telegram exactly once.
        start = h.tg.sent_len()
        h.tg.push(111, code)
        reply = h.tg.wait_sent(start, 1, timeout=3.0)[0]
        assert "جفت شد" in reply["text"]
        assert reply["chat_id"] == 111
        cfg = load_config(h.dir / "config.json")
        assert cfg["telegram_chat_id"] == 111
        assert cfg["platforms"]["telegram"]["pairing"] is None
        # Bale slot of the shared code is still pending until used there.
        assert cfg["platforms"]["bale"]["pairing"] is not None
        assert cfg["bale_chat_id"] is None

        # 5) Reused code on Telegram from another chat is ignored (stranger).
        start = h.tg.sent_len()
        h.tg.push(333, code)
        time.sleep(0.25)
        assert h.tg.sent_len() == start
        cfg = load_config(h.dir / "config.json")
        assert cfg["telegram_chat_id"] == 111

        # 6) Same shared code on Bale pairs Bale's chat.
        start = h.bale.sent_len()
        h.bale.push(222, code)
        reply = h.bale.wait_sent(start, 1, timeout=3.0)[0]
        assert "جفت شد" in reply["text"] and reply["chat_id"] == 222
        cfg = load_config(h.dir / "config.json")
        assert cfg["bale_chat_id"] == 222
        assert cfg["platforms"]["bale"]["pairing"] is None

        # 7) Reused code on Bale afterwards is ignored.
        start = h.bale.sent_len()
        h.bale.push(444, code)
        time.sleep(0.25)
        assert h.bale.sent_len() == start
        assert load_config(h.dir / "config.json")["bale_chat_id"] == 222

        # 8) Stranger message on a paired platform is ignored silently.
        start = h.bale.sent_len()
        h.bale.push(999, "let me in")
        time.sleep(0.25)
        assert h.bale.sent_len() == start
        assert pending_inbox(h.dir) == []

        # 9) Owner message on Bale works after pairing.
        h.bale.push(222, "سلام از بله")
        entries = h.tg.wait_inbox  # noqa: F841  (placeholder for readability)
        assert wait_until(lambda: len(pending_inbox(h.dir)) == 1, 3.0)
        entry = pending_inbox(h.dir)[0]
        assert entry["platform"] == "bale" and entry["chat_id"] == 222
        assert entry["text"] == "سلام از بله"
    finally:
        h.close()


def test_06_e2e_instant_commands_and_latency():
    h = Harness()
    try:
        h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)

        latencies: list[float] = []
        self_reported: list[float] = []
        for i in range(4):
            mock = h.tg if i % 2 == 0 else h.bale
            chat = 111 if i % 2 == 0 else 222
            start = mock.sent_len()
            t0 = time.perf_counter()
            mock.push(chat, "/ping")
            reply = mock.wait_sent(start, 1, timeout=3.0)[0]
            latencies.append((reply["ts"] - t0) * 1000.0)
            match = re.search(r"([0-9۰-۹]+[.٫][0-9۰-۹]+)\s*ms", reply["text"])
            assert match, reply["text"]
            value = float(fa2en(match.group(1)))
            self_reported.append(value)
            assert 0.0 <= value < 50.0, value
            assert reply["chat_id"] == chat

        assert max(latencies) < 500.0, latencies
        print(
            f"    [latency] /ping processing: "
            f"min={min(self_reported):.2f}ms avg={sum(self_reported)/len(self_reported):.2f}ms "
            f"max={max(self_reported):.2f}ms"
        )
        print(
            f"    [latency] mock round-trip push→reply: "
            f"min={min(latencies):.2f}ms avg={sum(latencies)/len(latencies):.2f}ms "
            f"max={max(latencies):.2f}ms"
        )

        # /status on both platforms
        for mock, chat, label in ((h.tg, 111, "تلگرام"), (h.bale, 222, "بله")):
            start = mock.sent_len()
            mock.push(chat, "/status")
            reply = mock.wait_sent(start, 1, timeout=3.0)[0]["text"]
            assert label in reply and "فعال" in reply and "جفت‌شده" in reply
            assert "صف ورودی" in reply

        # /time
        start = h.tg.sent_len()
        h.tg.push(111, "/time")
        reply = h.tg.wait_sent(start, 1, timeout=3.0)[0]["text"]
        assert "تهران:" in reply and "UTC:" in reply

        # /id
        start = h.bale.sent_len()
        h.bale.push(222, "/id")
        reply = h.bale.wait_sent(start, 1, timeout=3.0)[0]["text"]
        assert fa_digits(222) in reply and "بله" in reply

        # /help and /version
        start = h.tg.sent_len()
        h.tg.push(111, "/help")
        reply = h.tg.wait_sent(start, 1, timeout=3.0)[0]["text"]
        assert "/ping" in reply and "/status" in reply
        start = h.tg.sent_len()
        h.tg.push(111, "/version")
        reply = h.tg.wait_sent(start, 1, timeout=3.0)[0]["text"]
        assert VERSION in fa2en(reply)

        # Instant commands must never queue into inbox.
        assert pending_inbox(h.dir) == []
    finally:
        h.close()


def test_07_e2e_message_queue_inbox_ack():
    h = Harness()
    try:
        h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)
        base_count = len(pending_inbox(h.dir))

        h.tg.push(111, "سلام از تلگرام")
        h.bale.push(222, "سلام از بله")
        entries = h.bale.wait_inbox(h.dir, base_count + 2, timeout=3.0)
        new_entries = entries[base_count:]
        assert len(new_entries) == 2
        by_platform = {e["platform"]: e for e in new_entries}
        assert set(by_platform) == {"telegram", "bale"}

        tg_entry = by_platform["telegram"]
        for field in ("id", "platform", "chat_id", "message_id", "text", "ts", "seq"):
            assert field in tg_entry, field
        assert tg_entry["chat_id"] == 111
        assert tg_entry["text"] == "سلام از تلگرام"
        assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", tg_entry["ts"])
        bale_entry = by_platform["bale"]
        assert bale_entry["chat_id"] == 222 and bale_entry["text"] == "سلام از بله"
        # seq values are unique positive integers (append order is concurrent)
        assert isinstance(tg_entry["seq"], int) and isinstance(bale_entry["seq"], int)
        assert tg_entry["seq"] != bale_entry["seq"]
        assert min(tg_entry["seq"], bale_entry["seq"]) >= 1
        # typing action was sent to the right chats
        assert any(a.get("chat_id") == 111 and a.get("action") == "typing" for a in h.tg.actions)
        assert any(a.get("chat_id") == 222 and a.get("action") == "typing" for a in h.bale.actions)

        # inbox.py --json (all), --platform filter, --count
        result = run_cli("inbox.py", h.dir, "--json")
        assert result.returncode == 0, result.stderr
        listed = json.loads(result.stdout)
        assert len(listed) == 2
        result = run_cli("inbox.py", h.dir, "--platform", "telegram", "--json")
        tg_listed = json.loads(result.stdout)
        assert len(tg_listed) == 1 and tg_listed[0]["platform"] == "telegram"
        result = run_cli("inbox.py", h.dir, "--platform", "bale", "--json")
        assert json.loads(result.stdout)[0]["platform"] == "bale"
        result = run_cli("inbox.py", h.dir, "--count")
        assert result.stdout.strip() == "2"

        # --ack <id> marks just that one
        result = run_cli("inbox.py", h.dir, "--ack", tg_entry["id"])
        assert "acked 1" in result.stdout
        assert run_cli("inbox.py", h.dir, "--count").stdout.strip() == "1"
        assert [e["platform"] for e in pending_inbox(h.dir)] == ["bale"]

        # --ack all marks the rest
        result = run_cli("inbox.py", h.dir, "--ack", "all")
        assert "acked 1" in result.stdout
        assert run_cli("inbox.py", h.dir, "--count").stdout.strip() == "0"

        # agent_state.json holds only ids, and a new message becomes unread again.
        agent_state = json.loads((h.dir / "agent_state.json").read_text(encoding="utf-8"))
        assert set(agent_state["acked_ids"]) == {tg_entry["id"], bale_entry["id"]}
        h.tg.push(111, "پیام بعدی")
        assert wait_until(lambda: len(pending_inbox(h.dir)) == 1, 3.0)
        new_entry = pending_inbox(h.dir)[0]
        assert new_entry["text"] == "پیام بعدی"
        assert new_entry["seq"] > bale_entry["seq"]
    finally:
        h.close()


def test_08_e2e_send_outbox_and_direct():
    h = Harness()
    try:
        bridge = h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)

        # Queue to Bale via send.py -> outbox -> delivered by bridge to 222 only.
        tg_start, bale_start = h.tg.sent_len(), h.bale.sent_len()
        result = run_cli("send.py", h.dir, "--platform", "bale", "پیام از صف")
        assert result.returncode == 0, result.stderr
        queued = json.loads(result.stdout)
        assert queued["platform"] == "bale" and queued["queued"]
        reply = h.bale.wait_sent(bale_start, 1, timeout=3.0)[0]
        assert reply["text"] == "پیام از صف" and reply["chat_id"] == 222
        assert h.tg.sent_len() == tg_start
        # idempotent: once marked sent, flushing again sends nothing
        assert wait_until(lambda: bridge.pending_outbox() == [], 2.0)
        assert bridge.flush_outbox() == 0
        time.sleep(0.2)
        assert h.bale.sent_len() == bale_start + 1

        # Direct send to Telegram via send.py --direct.
        tg_start = h.tg.sent_len()
        result = run_cli("send.py", h.dir, "--platform", "telegram", "--direct", "ارسال مستقیم")
        assert result.returncode == 0, result.stderr
        assert "sent directly" in result.stdout
        reply = h.tg.wait_sent(tg_start, 1, timeout=3.0)[0]
        assert reply["text"] == "ارسال مستقیم" and reply["chat_id"] == 111

        # Queue to Telegram via send.py (default platform = telegram when both paired).
        tg_start = h.tg.sent_len()
        result = run_cli("send.py", h.dir, "بدون پلتفرم")
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["platform"] == "telegram"
        reply = h.tg.wait_sent(tg_start, 1, timeout=3.0)[0]
        assert reply["text"] == "بدون پلتفرم" and reply["chat_id"] == 111

        # A forged outbox entry aimed at a non-paired chat is never delivered.
        from bridge import append_jsonl, now_iso

        append_jsonl(
            h.dir / "outbox.jsonl",
            {
                "id": "forged-entry",
                "platform": "telegram",
                "chat_id": 999,
                "text": "must not send",
                "queued_at": now_iso(),
            },
        )
        time.sleep(0.4)
        assert all(m["chat_id"] != 999 for m in h.tg.sent_after(0))
        assert "must not send" not in h.tg.texts()

        # send.py --direct with an unpaired platform refuses (78).
        cfg = load_config(h.dir / "config.json")
        cfg["bale_chat_id"] = None
        (h.dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        result = run_cli("send.py", h.dir, "--platform", "bale", "--direct", "نباید برود")
        assert result.returncode == 78
    finally:
        h.close()


def test_09_e2e_message_chunking():
    h = Harness()
    try:
        bridge = h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)

        paragraphs = [f"[{i}] " + ("متن طولانی آزمایشی برای تکه‌کردن. " * 40) for i in range(12)]
        long_text = "\n\n".join(paragraphs)
        assert len(long_text) > 4096 * 2

        # Direct send: Telegram receives multiple chunks, each <= 4096.
        tg_start = h.tg.sent_len()
        result = run_cli(
            "send.py", h.dir, "--platform", "telegram", "--direct",
            input_text=long_text, timeout=25.0,
        )
        assert result.returncode == 0, result.stderr
        assert wait_until(lambda: h.tg.sent_len() > tg_start, 5.0)
        # wait for all chunks of this send
        time.sleep(0.3)
        chunks = [m["text"] for m in h.tg.sent_after(tg_start)]
        assert len(chunks) >= 3, len(chunks)
        assert all(0 < len(c) <= 4096 for c in chunks)
        assert all(m["chat_id"] == 111 for m in h.tg.sent_after(tg_start))
        assert "".join("".join(c.split()) for c in chunks) == "".join(long_text.split())

        # Outbox path: Bale receives a 5000-char unbreakable block as 2 chunks.
        bale_start = h.bale.sent_len()
        huge = "A" * 5000
        result = run_cli("send.py", h.dir, "--platform", "bale", input_text=huge)
        assert result.returncode == 0, result.stderr
        assert wait_until(lambda: h.bale.sent_len() >= bale_start + 2, 5.0)
        bale_chunks = [m["text"] for m in h.bale.sent_after(bale_start)]
        assert [len(c) for c in bale_chunks] == [4096, 904]
        assert "".join(bale_chunks) == huge
        assert wait_until(lambda: bridge.pending_outbox() == [], 2.0)
    finally:
        h.close()


def test_10_offset_persistence_across_restart():
    h = Harness()
    try:
        h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)
        h.tg.push(111, "پیام اول")
        h.bale.push(222, "پیام اول بله")
        assert wait_until(lambda: len(pending_inbox(h.dir)) == 2, 3.0)

        # Wait until offsets reach the mock's next update ids.
        assert wait_until(
            lambda: json.loads((h.dir / "state.json").read_text(encoding="utf-8"))["offsets"]
            == {"telegram": h.tg.next_update_id, "bale": h.bale.next_update_id},
            3.0,
        )
        saved_state = json.loads((h.dir / "state.json").read_text(encoding="utf-8"))
        tg_offset = saved_state["offsets"]["telegram"]
        bale_offset = saved_state["offsets"]["bale"]
        # pairing code (update_id 1) + message (update_id 2) -> offset 3
        assert tg_offset == 3 and bale_offset == 3

        # No leftover tmp files; state.json is valid JSON.
        leftover = list(h.dir.glob(".*.tmp"))
        assert leftover == [], leftover

        h.stop_bridge()
        assert h.exit_code == 0
        inbox_before = len(read_jsonl(h.dir / "inbox.jsonl"))
        assert inbox_before == 2

        # --- Restart on the same data dir, fresh log stream ----------------
        h.log_stream = io.StringIO()
        tg_offsets_before = len(h.tg.offset_requests)
        bale_offsets_before = len(h.bale.offset_requests)
        h.start_bridge()
        assert wait_until(
            lambda: len(h.tg.offset_requests) > tg_offsets_before
            and len(h.bale.offset_requests) > bale_offsets_before,
            4.0,
        )
        # First getUpdates after restart must resume from the saved offsets.
        assert h.tg.offset_requests[tg_offsets_before][0] == tg_offset
        assert h.bale.offset_requests[bale_offsets_before][0] == bale_offset
        time.sleep(1.2)
        assert len(read_jsonl(h.dir / "inbox.jsonl")) == inbox_before, "duplicate after restart"

        # A brand new message is processed exactly once after restart.
        h.tg.push(111, "پیام بعد از ری‌استارت")
        assert wait_until(lambda: len(pending_inbox(h.dir)) == 3, 3.0)
        time.sleep(0.6)
        texts = [e["text"] for e in pending_inbox(h.dir)]
        assert texts.count("پیام بعد از ری‌استارت") == 1
        assert texts.count("پیام اول") == 1
    finally:
        h.close()


def test_11_redaction_in_bridge_log_and_backoff_recovery():
    h = Harness()
    try:
        bridge = h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)

        # Make the next Bale getUpdates fail with a description echoing the token.
        h.bale.fail_next = (
            502,
            502,
            f"upstream echoed token {BALE_TOKEN} for https://tapi.bale.ai/bot{BALE_TOKEN}/getUpdates",
        )
        assert wait_until(
            lambda: "502" in h.log_stream.getvalue() and "retrying" in h.log_stream.getvalue(),
            4.0,
        ), h.log_stream.getvalue()
        log_text = h.log_stream.getvalue()
        assert BALE_TOKEN not in log_text, "token leaked into bridge log"
        assert "***" in log_text
        assert BALE_TOKEN not in json.dumps(bridge.platform_status)

        # Telegram is unaffected while Bale is in backoff.
        h.tg.push(111, "تلگرام سالم است")
        assert wait_until(
            lambda: any(e["platform"] == "telegram" and e["text"] == "تلگرام سالم است"
                        for e in pending_inbox(h.dir)),
            3.0,
        )

        # After the 1s backoff Bale recovers and processes a message.
        assert wait_until(
            lambda: bridge.platform_status["bale"]["state"] == "polling", 4.0
        )
        h.bale.push(222, "بله برگشت")
        assert wait_until(
            lambda: any(e["platform"] == "bale" and e["text"] == "بله برگشت"
                        for e in pending_inbox(h.dir)),
            3.0,
        )
    finally:
        h.close()


def test_12_401_halt_protection():
    # Gateway mock expects a different token -> bridge's Bale token gets 401.
    h = Harness()
    bad_bale = MockBotServer("bale", "9999999:AAExpectedOtherToken_qqqqqqqqqqqqqqqqqqqqq")
    try:
        cfg = load_config(h.dir / "config.json")
        cfg["platforms"]["bale"]["base_url"] = f"http://127.0.0.1:{bad_bale.port}/bot{{token}}"
        (h.dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

        bridge = h.start_bridge()
        # Telegram polls; Bale is halted on 401, so only wait for Telegram.
        assert wait_until(lambda: h.tg.get_updates_calls >= 1, 4.0)
        assert wait_until(
            lambda: bridge.platform_status["telegram"]["state"] == "polling", 4.0
        )
        # Bale worker halts fast on 401 (no retry storm).
        assert wait_until(
            lambda: bridge.platform_status["bale"]["state"] == "halted", 4.0
        )
        time.sleep(0.3)
        assert bad_bale.api_calls <= 3, bad_bale.api_calls
        assert "401" in h.log_stream.getvalue()

        # Telegram still works.
        code = h.pair("telegram")
        start = h.tg.sent_len()
        h.tg.push(111, code)
        assert "جفت شد" in h.tg.wait_sent(start, 1, 3.0)[0]["text"]
        h.tg.push(111, "بعد از هالت بله")
        assert wait_until(lambda: len(pending_inbox(h.dir)) == 1, 3.0)

        # /status reports Bale as halted.
        start = h.tg.sent_len()
        h.tg.push(111, "/status")
        status = h.tg.wait_sent(start, 1, 3.0)[0]["text"]
        assert "متوقف" in status

        h.stop_bridge()
        assert h.exit_code == 0  # telegram was healthy, so not all halted
    finally:
        bad_bale.close()
        h.close()

    # All platforms halted (bad token only) -> bridge exits 78 and does not loop.
    tg = MockBotServer("telegram", TG_TOKEN)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            write_config(base, tg.port, tg.port, bale_enabled=False)
            env = {"TELEGRAM_BOT_TOKEN": WRONG_TG_TOKEN}
            log_stream = io.StringIO()
            bridge = Bridge(base, log_stream=log_stream, env=env)
            t0 = time.monotonic()
            code = bridge.run()
            elapsed = time.monotonic() - t0
            assert code == 78, code
            assert elapsed < 4.0, elapsed
            assert tg.api_calls <= 2, tg.api_calls
            assert WRONG_TG_TOKEN not in log_stream.getvalue()
            assert "halted" in log_stream.getvalue()
    finally:
        tg.close()


def test_13_stop_confirm_e2e():
    h = Harness()
    try:
        h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)

        start = h.tg.sent_len()
        h.tg.push(111, "/stop")
        reply = h.tg.wait_sent(start, 1, 3.0)[0]["text"]
        assert "confirm" in reply
        time.sleep(0.15)
        assert h.thread is not None and h.thread.is_alive()
        assert not (h.dir / "stopped.flag").exists()

        start = h.tg.sent_len()
        h.tg.push(111, "/stop confirm")
        reply = h.tg.wait_sent(start, 1, 3.0)[0]["text"]
        assert "خاموش شد" in reply
        assert wait_until(lambda: (h.dir / "stopped.flag").exists(), 2.0)
        h.thread.join(timeout=5.0)
        assert not h.thread.is_alive()
        assert h.exit_code == 0
        # pending outbox is flushed on shutdown
        assert h.bridge is not None and h.bridge.pending_outbox() == []
    finally:
        h.close()


def test_14_concurrent_worker_independence():
    h = Harness()
    try:
        h.start_bridge()
        h.wait_polling()
        h.pair_both(111, 222)

        # Block Telegram's next getUpdates for 1.2s, then measure Bale latency.
        tg_before = len(h.tg.offset_requests)
        h.tg.hang_get_updates = 1.2
        assert wait_until(lambda: len(h.tg.offset_requests) > tg_before, 3.0)
        t0 = time.perf_counter()
        h.bale.push(222, "بله نباید منتظر تلگرام بماند")
        assert wait_until(
            lambda: any(e.get("text") == "بله نباید منتظر تلگرام بماند" for e in pending_inbox(h.dir)),
            1.0,
        ), "Bale was blocked by Telegram's slow getUpdates"
        elapsed = (time.perf_counter() - t0) * 1000.0
        assert elapsed < 600.0, elapsed
        print(f"    [latency] Bale handled while Telegram getUpdates blocked: {elapsed:.2f}ms")
        h.tg.hang_get_updates = 0.0

        # Telegram recovers afterwards and processes a message too.
        h.tg.push(111, "تلگرام هم برگشت")
        assert wait_until(
            lambda: any(e.get("text") == "تلگرام هم برگشت" for e in pending_inbox(h.dir)),
            4.0,
        )
    finally:
        h.close()


def test_15_atomic_locking_concurrency_stress():
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        cfg = load_config(base / "config.json")
        cfg["telegram_chat_id"] = 111
        (base / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
        bridge = Bridge(base, log_stream=io.StringIO(), env={})
        threads = []
        errors: list[BaseException] = []

        def worker(worker_id: int) -> None:
            try:
                for i in range(20):
                    bridge._append_inbox_entry(
                        {
                            "id": f"{worker_id}-{i}",
                            "platform": "telegram" if worker_id % 2 == 0 else "bale",
                            "chat_id": 111,
                            "message_id": i,
                            "text": f"msg {worker_id}-{i}",
                            "ts": "2026-12-30T00:00:00+03:30",
                        }
                    )
                    if i % 5 == 0:
                        ack_inbox(base, ids=[f"{worker_id}-{i-1}"] if i else None)
            except BaseException as exc:  # pragma: no cover
                errors.append(exc)

        for w in range(6):
            threads.append(threading.Thread(target=worker, args=(w,)))
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20.0)
        assert not errors, errors

        lines = (base / "inbox.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == 120
        seqs = []
        for line in lines:
            parsed = json.loads(line)  # every line must be valid JSON
            seqs.append(parsed["seq"])
        assert sorted(seqs) == list(range(1, 121))
        state = json.loads((base / "state.json").read_text(encoding="utf-8"))
        assert state["inbox_seq"] == 120
        assert list(base.glob(".*.tmp")) == []


def test_16_hook_script():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        bridge_dir = root / "bridge"
        bridge_dir.mkdir()
        state_dir = root / "hook-state"
        out_file = root / "hook.out"
        runtime = root / "runtime.sh"
        runtime.write_text(
            'log(){ echo "LOG $1 $2" >> "$HOOK_OUT"; }\n'
            'silent(){ echo "SILENT $1 $2" >> "$HOOK_OUT"; exit 0; }\n'
            'wake(){ echo "WAKE $1 $2" >> "$HOOK_OUT"; exit 0; }\n',
            encoding="utf-8",
        )
        (bridge_dir / "config.json").write_text(
            json.dumps(
                {
                    "telegram_chat_id": 111,
                    "bale_chat_id": None,
                    "platforms": {
                        "telegram": {"enabled": True},
                        "bale": {"enabled": True},
                    },
                }
            ),
            encoding="utf-8",
        )
        (bridge_dir / "bridge.pid").write_text(str(os.getpid()), encoding="utf-8")
        (bridge_dir / "inbox.jsonl").write_text(
            json.dumps(
                {
                    "id": "m1",
                    "seq": 1,
                    "platform": "telegram",
                    "chat_id": 111,
                    "message_id": 1,
                    "text": "سلام",
                    "ts": "2026-12-30T00:00:00+03:30",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )

        env = {
            **os.environ,
            "HATCH_HOOK_RUNTIME": str(runtime),
            "HATCH_HOOK_STATE_DIR": str(state_dir),
            "HATCH_HOOK_DRY_RUN": "0",
            "TELEGRAM_BALE_BRIDGE_DIR": str(bridge_dir),
            "HOOK_OUT": str(out_file),
        }

        def run_hook() -> str:
            if out_file.exists():
                out_file.unlink()
            proc = subprocess.run(
                ["bash", str(BRIDGE_DIR / "hooks" / "bridge-inbox.sh")],
                capture_output=True, text=True, env=env, timeout=20.0,
            )
            assert proc.returncode == 0, proc.stderr
            return out_file.read_text(encoding="utf-8") if out_file.exists() else ""

        # Unread > 0 -> wake, and state file remembers max seq.
        first = run_hook()
        assert first.startswith("WAKE"), first
        assert '"unread": 1' in first and '"max_seq": 1' in first
        assert (state_dir / "telegram-bale-bridge-state.txt").read_text().startswith("1 ")

        # Same unread -> no duplicate wake.
        second = run_hook()
        assert second.startswith("SILENT"), second
        assert "already woken" in second

        # Ack everything -> silent no-pending.
        ack_inbox(bridge_dir, ids=["m1"])
        third = run_hook()
        assert third.startswith("SILENT"), third
        assert "no pending" in third

        # Revive path: no pid, paired, no stopped.flag -> start.sh invoked.
        (bridge_dir / "bridge.pid").unlink()
        fake_start = bridge_dir / "start.sh"
        fake_start.write_text(
            "#!/usr/bin/env bash\necho started > \"$(dirname \"$0\")/start_marker\"\n",
            encoding="utf-8",
        )
        fake_start.chmod(0o755)
        # make a new unread message so the hook wakes again
        with (bridge_dir / "inbox.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {"id": "m2", "seq": 2, "platform": "bale", "chat_id": 222,
                     "message_id": 2, "text": "دوباره", "ts": "2026-12-30T00:01:00+03:30"},
                    ensure_ascii=False,
                )
                + "\n"
            )
        fourth = run_hook()
        assert (bridge_dir / "start_marker").exists(), fourth
        assert "LOG bridge_not_running" in fourth
        assert fourth.startswith("WAKE") or "WAKE" in fourth

        # stopped.flag present -> hook must NOT revive the bridge.
        (bridge_dir / "start_marker").unlink()
        if (bridge_dir / "bridge.pid").exists():
            (bridge_dir / "bridge.pid").unlink()
        (bridge_dir / "stopped.flag").write_text("stopped\n", encoding="utf-8")
        run_hook()
        assert not (bridge_dir / "start_marker").exists()


def test_17_cli_check_config_and_once():
    h = Harness()
    try:
        cfg = load_config(h.dir / "config.json")
        cfg["telegram_chat_id"] = 111
        cfg["bale_chat_id"] = 222
        (h.dir / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")

        # Push one message per platform, then poll once via CLI.
        h.tg.push(111, "سلام یک‌بار")
        h.bale.push(222, "سلام بله یک‌بار")
        result = run_cli("bridge.py", h.dir, "--once")
        assert result.returncode == 0, result.stderr
        assert "2 update(s)" in result.stdout
        entries = pending_inbox(h.dir)
        assert len(entries) == 2
        assert {e["platform"] for e in entries} == {"telegram", "bale"}
        state = json.loads((h.dir / "state.json").read_text(encoding="utf-8"))
        assert state["offsets"] == {"telegram": 2, "bale": 2}

        # --check-config prints a JSON summary with no secrets.
        result = run_cli("bridge.py", h.dir, "--check-config")
        assert result.returncode == 0, result.stderr
        summary = json.loads(result.stdout)
        assert summary["platforms"]["telegram"]["paired"] is True
        assert summary["platforms"]["bale"]["paired"] is True
        assert summary["pending_inbox"] == 2
        assert summary["platforms"]["telegram"]["offset"] == 2
        assert summary["platforms"]["bale"]["offset"] == 2
        assert TG_TOKEN not in result.stdout and BALE_TOKEN not in result.stdout

        # --once again: no duplicate processing (offset persisted).
        result = run_cli("bridge.py", h.dir, "--once")
        assert result.returncode == 0, result.stderr
        assert "0 update(s)" in result.stdout
        assert len(pending_inbox(h.dir)) == 2
    finally:
        h.close()


def test_18_bot_api_keepalive_reuses_connection():
    tg = MockBotServer("telegram", TG_TOKEN)
    try:
        api = BotAPI(
            "telegram",
            base_url=f"http://127.0.0.1:{tg.port}/bot{{token}}",
            token=TG_TOKEN,
            timeout=5.0,
        )
        for _ in range(5):
            me = api.get_me()
            assert me["is_bot"] is True
        # Keep-alive: one connection to the mock server handles all 5 calls.
        assert tg.api_calls == 5
        # The transport kept a live socket (not closed/reopened each call).
        transport = api._transport()
        assert transport.conn is not None and transport.conn.sock is not None
        api.close()
        assert transport.conn is None
    finally:
        tg.close()


def test_19_proxy_http_connect_and_socks5():
    """Verify http:// (CONNECT) and socks5:// / socks5h:// proxy transports."""
    tg = MockBotServer("telegram", TG_TOKEN)
    http_proxy = _MiniHttpConnectProxy()
    socks_proxy = _MiniSocks5Proxy()
    try:
        # 1) HTTP CONNECT proxy via TELEGRAM_PROXY_URL env (proxy_env).
        api = BotAPI(
            "telegram",
            base_url=f"http://127.0.0.1:{tg.port}/bot{{token}}",
            token=TG_TOKEN,
            proxy_env="TELEGRAM_PROXY_URL",
            env={"TELEGRAM_PROXY_URL": f"http://127.0.0.1:{http_proxy.port}"},
            timeout=5.0,
        )
        assert api.proxy_url and api._proxy["scheme"] == "http"
        me = api.get_me()
        assert me["is_bot"] is True
        assert http_proxy.connects and http_proxy.connects[0] == f"127.0.0.1:{tg.port}"
        api.close()

        # 2) socks5h:// (remote DNS -> domain address type 3)
        api = BotAPI(
            "telegram",
            base_url=f"http://127.0.0.1:{tg.port}/bot{{token}}",
            token=TG_TOKEN,
            proxy_url=f"socks5h://127.0.0.1:{socks_proxy.port}",
            timeout=5.0,
        )
        me = api.get_me()
        assert me["is_bot"] is True
        atyp, addr, port = socks_proxy.requests[-1]
        assert atyp == 3 and addr == "127.0.0.1" and port == tg.port
        api.close()

        # 3) socks5:// (local DNS -> IPv4 address type 1)
        api = BotAPI(
            "telegram",
            base_url=f"http://127.0.0.1:{tg.port}/bot{{token}}",
            token=TG_TOKEN,
            proxy_url=f"socks5://127.0.0.1:{socks_proxy.port}",
            timeout=5.0,
        )
        me = api.get_me()
        assert me["is_bot"] is True
        atyp, addr, port = socks_proxy.requests[-1]
        assert atyp == 1 and addr == "127.0.0.1" and port == tg.port
        api.close()

        # 4) Unsupported proxy scheme fails cleanly with no token leak.
        try:
            BotAPI(
                "telegram",
                base_url=f"http://127.0.0.1:{tg.port}/bot{{token}}",
                token=TG_TOKEN,
                proxy_url="ftp://127.0.0.1:21",
            )
            raise AssertionError("expected ValueError for ftp proxy")
        except ValueError as exc:
            assert TG_TOKEN not in str(exc)
    finally:
        http_proxy.close()
        socks_proxy.close()
        tg.close()


class _MiniHttpConnectProxy:
    """Minimal HTTP CONNECT proxy for tests (records tunnel targets)."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.connects: list[str] = []
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def _accept_loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            head, rest = data.split(b"\r\n\r\n", 1)
            method, target, _ = head.split(b"\r\n")[0].decode().split()
            if method != "CONNECT":
                conn.sendall(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\n\r\n")
                return
            self.connects.append(target)
            host, port = target.rsplit(":", 1)
            upstream = socket.create_connection((host, int(port)), timeout=5)
            conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            if rest:
                upstream.sendall(rest)
            _pipe_sockets(conn, upstream)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class _MiniSocks5Proxy:
    """Minimal no-auth SOCKS5 proxy for tests (records connect requests)."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.requests: list[tuple] = []
        self.thread = threading.Thread(target=self._accept_loop, daemon=True)
        self.thread.start()

    def _accept_loop(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    @staticmethod
    def _recv_exact(sock, size):
        buf = b""
        while len(buf) < size:
            chunk = sock.recv(size - len(buf))
            if not chunk:
                raise OSError("eof")
            buf += chunk
        return buf

    def _handle(self, conn):
        try:
            greeting = self._recv_exact(conn, 2)
            self._recv_exact(conn, greeting[1])
            conn.sendall(b"\x05\x00")
            _ver, cmd, _rsv, atyp = self._recv_exact(conn, 4)
            if atyp == 1:
                addr = socket.inet_ntoa(self._recv_exact(conn, 4))
            elif atyp == 3:
                length = self._recv_exact(conn, 1)[0]
                addr = self._recv_exact(conn, length).decode()
            elif atyp == 4:
                addr = socket.inet_ntop(socket.AF_INET6, self._recv_exact(conn, 16))
            else:
                return
            port = struct.unpack("!H", self._recv_exact(conn, 2))[0]
            self.requests.append((atyp, addr, port))
            upstream = socket.create_connection((addr, port), timeout=5)
            reply = (
                b"\x05\x00\x00\x01"
                + socket.inet_aton("127.0.0.1")
                + struct.pack("!H", 0)
            )
            conn.sendall(reply)
            _pipe_sockets(conn, upstream)
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _pipe_sockets(a: socket.socket, b: socket.socket) -> None:
    def pump(src, dst):
        try:
            while True:
                data = src.recv(65536)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    t1 = threading.Thread(target=pump, args=(a, b), daemon=True)
    t1.start()
    pump(b, a)
    t1.join(timeout=5)
    try:
        b.close()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
TESTS = [
    test_01_token_redaction_in_api_errors,
    test_02_split_text_chunking,
    test_03_pairing_hash_storage_and_rules,
    test_04_instant_commands_unit,
    test_05_e2e_pairing_flow_concurrent,
    test_06_e2e_instant_commands_and_latency,
    test_07_e2e_message_queue_inbox_ack,
    test_08_e2e_send_outbox_and_direct,
    test_09_e2e_message_chunking,
    test_10_offset_persistence_across_restart,
    test_11_redaction_in_bridge_log_and_backoff_recovery,
    test_12_401_halt_protection,
    test_13_stop_confirm_e2e,
    test_14_concurrent_worker_independence,
    test_15_atomic_locking_concurrency_stress,
    test_16_hook_script,
    test_17_cli_check_config_and_once,
    test_18_bot_api_keepalive_reuses_connection,
    test_19_proxy_http_connect_and_socks5,
]


def main() -> int:
    passed = 0
    failures: list[tuple[str, BaseException]] = []
    started = time.monotonic()
    for test in TESTS:
        name = test.__name__
        t0 = time.monotonic()
        try:
            test()
        except BaseException as exc:  # noqa: BLE001
            failures.append((name, exc))
            print(f"[FAIL] {name} ({time.monotonic() - t0:.2f}s): {exc!r}")
            import traceback

            traceback.print_exc()
        else:
            passed += 1
            print(f"[PASS] {name} ({time.monotonic() - t0:.2f}s)")
    total = len(TESTS)
    print(f"\n{passed}/{total} passed in {time.monotonic() - started:.2f}s")
    if failures:
        print("Failures:")
        for name, exc in failures:
            print(f"  - {name}: {exc!r}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
