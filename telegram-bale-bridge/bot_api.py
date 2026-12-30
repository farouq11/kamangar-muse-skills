#!/usr/bin/env python3
"""Unified Bot API client for Telegram and Bale (zero dependencies, stdlib only).

Features
--------
- One client class for both platforms via configurable ``base_url``:
    Telegram: https://api.telegram.org/bot{token}
    Bale:     https://tapi.bale.ai/bot{token}
- Persistent HTTP keep-alive connections (thread-local, auto reconnect) for
  low-latency replies.
- Optional proxy support per platform, through ``proxy_url`` / env:
    http://host:port      (HTTP CONNECT tunnel)
    socks5://host:port    (local DNS resolution)
    socks5h://host:port   (remote DNS resolution via proxy)
- Strict token hygiene: tokens are never hardcoded, logged or echoed in
  errors. Every error message is redacted (``***``) before it leaves here.
- Token sources: explicit ``token``, Muse Secure Vault surrogate
  (``vault_credential`` with dynamic_credentials' ``url_path_segment``),
  environment variable (``token_env``) or ``token_file``.
- Message chunking on paragraph/line/word boundaries (4096 chars default).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import ssl
import struct
import sys
import threading
import urllib.parse
from pathlib import Path

VERSION = "1.0.0"
MAX_MESSAGE_CHARS = 4096

DEFAULT_BASE_URLS = {
    "telegram": "https://api.telegram.org/bot{token}",
    "bale": "https://tapi.bale.ai/bot{token}",
}
DEFAULT_TOKEN_ENVS = {
    "telegram": "TELEGRAM_BOT_TOKEN",
    "bale": "BALE_BOT_TOKEN",
}
DEFAULT_PROXY_ENVS = {
    "telegram": "TELEGRAM_PROXY_URL",
    "bale": "BALE_PROXY_URL",
}

# Telegram/Bale bot token look like 123456789:AAH... (digits:secret)
_TOKEN_RE = re.compile(r"\b\d{5,}:[A-Za-z0-9_-]{15,}\b")
# Muse Secure Vault surrogates look like hsurr:...
_SURROGATE_RE = re.compile(r"\bhsurr:[A-Za-z0-9_\-.:=]+")
_BEARER_RE = re.compile(r"(?i)(bearer\s+)[A-Za-z0-9_\-.:=]+")


# ---------------------------------------------------------------------------
# Errors & redaction
# ---------------------------------------------------------------------------
class TokenError(RuntimeError):
    """No usable token/credential for a platform (message never holds secrets)."""


class BotAPIError(RuntimeError):
    """A Bot API or transport error. ``description`` is already redacted."""

    def __init__(
        self,
        description: str,
        error_code: int | None = None,
        retry_after: int | None = None,
        method: str | None = None,
        platform: str | None = None,
    ):
        self.description = description
        self.error_code = error_code
        self.retry_after = retry_after
        self.method = method
        self.platform = platform
        who = " ".join(x for x in (platform, method) if x) or "bot api"
        code = f" [{error_code}]" if error_code is not None else ""
        super().__init__(f"{who}{code}: {description}")


def redact(text: object, secrets: tuple[str, ...] | list[str] = ()) -> str:
    """Return *text* with every known secret and token-shaped string masked."""
    out = str(text)
    for secret in secrets:
        if secret and len(str(secret)) >= 4:
            out = out.replace(str(secret), "***")
    out = _TOKEN_RE.sub("***", out)
    out = _SURROGATE_RE.sub("***", out)
    out = _BEARER_RE.sub(r"\1***", out)
    return out


# ---------------------------------------------------------------------------
# Token resolution (env, file, Muse Secure Vault surrogate)
# ---------------------------------------------------------------------------
def _muse_dc_dirs() -> list[str]:
    dirs = []
    custom = os.environ.get("MUSE_DYNAMIC_CREDENTIALS_DIR")
    if custom:
        dirs.append(custom)
    dirs.append("/opt/muse/skills/custom-connector-setup/bin")
    return dirs


def load_dynamic_credentials():
    """Import Muse's dynamic_credentials helper if present, else return None."""
    import importlib

    for directory in _muse_dc_dirs():
        if directory and os.path.isdir(directory):
            if directory not in sys.path:
                sys.path.insert(0, directory)
            try:
                return importlib.import_module("dynamic_credentials")
            except Exception:
                continue
    return None


def resolve_token(
    platform: str,
    *,
    token: str | None = None,
    token_env: str | None = None,
    token_file: str | None = None,
    vault_credential: str | None = None,
    env: dict | None = None,
) -> tuple[str, str]:
    """Return (token_or_surrogate, source). Raises TokenError (no secrets)."""
    env = os.environ if env is None else env

    if token:
        return str(token).strip(), "explicit"

    if vault_credential:
        dc = load_dynamic_credentials()
        if dc is None:
            raise TokenError(
                f"vault_credential requested for {platform} but Muse "
                "dynamic_credentials is not available on this machine"
            )
        try:
            entry = dc.dynamic_credential_entry(vault_credential)
        except Exception as exc:  # never echo payloads; class name is enough
            raise TokenError(
                f"vault credential '{vault_credential}' unavailable for "
                f"{platform}: {exc.__class__.__name__}"
            ) from None
        placement = entry.get("placement") if isinstance(entry, dict) else None
        if not (isinstance(placement, dict) and "url_path_segment" in placement):
            raise TokenError(
                f"vault credential '{vault_credential}' for {platform} is not "
                "url_path_segment placement"
            )
        surrogate = str(entry.get("surrogate", "")).strip()
        if not surrogate:
            raise TokenError(
                f"vault credential '{vault_credential}' for {platform} "
                "returned an empty surrogate"
            )
        return surrogate, "vault"

    env_name = token_env or DEFAULT_TOKEN_ENVS.get(platform, "")
    if env_name:
        value = str(env.get(env_name, "") or "").strip()
        if value:
            return value, "env"

    if token_file:
        try:
            value = Path(token_file).expanduser().read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise TokenError(
                f"cannot read token_file for {platform}: {exc.__class__.__name__}"
            ) from None
        if value:
            return value, "file"

    hint = env_name or "token_env"
    raise TokenError(
        f"no token configured for {platform} "
        f"(set {hint}, or token_file / vault_credential in config.json)"
    )


# ---------------------------------------------------------------------------
# Minimal SOCKS5 / HTTP proxy plumbing (stdlib sockets only)
# ---------------------------------------------------------------------------
def _recv_exact(sock: socket.socket, size: int) -> bytes:
    chunks = []
    remaining = size
    while remaining > 0:
        chunk = sock.recv(remaining)
        if not chunk:
            raise OSError("SOCKS5 proxy closed the connection")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _socks5_connect(
    proxy_host: str,
    proxy_port: int,
    dest_host: str,
    dest_port: int,
    remote_dns: bool,
    timeout: float,
) -> socket.socket:
    """Open a TCP tunnel to dest via a no-auth SOCKS5 proxy."""
    sock = socket.create_connection((proxy_host, proxy_port), timeout=timeout)
    try:
        sock.settimeout(timeout)
        # Greeting: version 5, one method, "no authentication required".
        sock.sendall(b"\x05\x01\x00")
        greeting = _recv_exact(sock, 2)
        if greeting != b"\x05\x00":
            raise OSError("SOCKS5 proxy rejected no-auth handshake")

        if remote_dns:
            host_bytes = dest_host.encode("idna")
            if len(host_bytes) > 255:
                raise OSError("SOCKS5 destination host name too long")
            address = b"\x03" + bytes([len(host_bytes)]) + host_bytes
        else:
            infos = socket.getaddrinfo(dest_host, dest_port, type=socket.SOCK_STREAM)
            family, _type, _proto, _canon, sockaddr = infos[0]
            if family == socket.AF_INET:
                address = b"\x01" + socket.inet_aton(sockaddr[0])
            elif family == socket.AF_INET6:
                address = b"\x04" + socket.inet_pton(socket.AF_INET6, sockaddr[0])
            else:
                raise OSError("SOCKS5: unsupported destination address family")

        sock.sendall(
            b"\x05\x01\x00" + address + struct.pack("!H", int(dest_port))
        )
        head = _recv_exact(sock, 4)
        if head[0] != 5 or head[1] != 0:
            raise OSError(f"SOCKS5 connect refused (reply code {head[1]})")
        atyp = head[3]
        if atyp == 1:
            _recv_exact(sock, 4 + 2)
        elif atyp == 4:
            _recv_exact(sock, 16 + 2)
        elif atyp == 3:
            length = _recv_exact(sock, 1)[0]
            _recv_exact(sock, length + 2)
        else:
            raise OSError("SOCKS5: invalid bound address type")
        return sock
    except Exception:
        try:
            sock.close()
        except OSError:
            pass
        raise


class _SocksHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, proxy, host, port, *, remote_dns, context, timeout):
        super().__init__(host, port, timeout=timeout, context=context)
        self._socks_proxy = proxy
        self._socks_remote_dns = remote_dns

    def connect(self):
        raw = _socks5_connect(
            self._socks_proxy[0],
            self._socks_proxy[1],
            self.host,
            self.port,
            self._socks_remote_dns,
            self.timeout,
        )
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _SocksHTTPConnection(http.client.HTTPConnection):
    def __init__(self, proxy, host, port, *, remote_dns, timeout):
        super().__init__(host, port, timeout=timeout)
        self._socks_proxy = proxy
        self._socks_remote_dns = remote_dns

    def connect(self):
        self.sock = _socks5_connect(
            self._socks_proxy[0],
            self._socks_proxy[1],
            self.host,
            self.port,
            self._socks_remote_dns,
            self.timeout,
        )


def _parse_proxy(url: str) -> dict:
    raw = url.strip()
    if "://" not in raw:
        raw = "http://" + raw
    parts = urllib.parse.urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https", "socks5", "socks5h"}:
        raise ValueError(f"unsupported proxy scheme: {scheme}")
    host = parts.hostname
    if not host:
        raise ValueError("proxy URL is missing a host")
    port = parts.port or (1080 if scheme.startswith("socks") else 8080)
    return {"scheme": scheme, "host": host, "port": int(port)}


class _Transport:
    """One persistent http.client connection owned by a single thread."""

    def __init__(
        self,
        scheme: str,
        host: str,
        port: int,
        *,
        proxy: dict | None = None,
        ssl_context: ssl.SSLContext | None = None,
    ):
        self.scheme = scheme
        self.host = host
        self.port = port
        self.proxy = proxy
        self.ssl_context = ssl_context or ssl.create_default_context()
        self.conn: http.client.HTTPConnection | None = None

    def _new_conn(self, timeout: float) -> http.client.HTTPConnection:
        timeout = max(float(timeout), 1.0)
        if self.scheme == "https":
            if self.proxy is None:
                return http.client.HTTPSConnection(
                    self.host, self.port, timeout=timeout, context=self.ssl_context
                )
            scheme = self.proxy["scheme"]
            if scheme in {"http", "https"}:
                conn = http.client.HTTPSConnection(
                    self.proxy["host"],
                    self.proxy["port"],
                    timeout=timeout,
                    context=self.ssl_context,
                )
                conn.set_tunnel(self.host, self.port)
                return conn
            if scheme in {"socks5", "socks5h"}:
                return _SocksHTTPSConnection(
                    (self.proxy["host"], self.proxy["port"]),
                    self.host,
                    self.port,
                    remote_dns=(scheme == "socks5h"),
                    context=self.ssl_context,
                    timeout=timeout,
                )
        else:
            if self.proxy is None:
                return http.client.HTTPConnection(
                    self.host, self.port, timeout=timeout
                )
            scheme = self.proxy["scheme"]
            if scheme in {"http", "https"}:
                conn = http.client.HTTPConnection(
                    self.proxy["host"], self.proxy["port"], timeout=timeout
                )
                conn.set_tunnel(self.host, self.port)
                return conn
            if scheme in {"socks5", "socks5h"}:
                return _SocksHTTPConnection(
                    (self.proxy["host"], self.proxy["port"]),
                    self.host,
                    self.port,
                    remote_dns=(scheme == "socks5h"),
                    timeout=timeout,
                )
        raise ValueError(f"unsupported proxy scheme: {self.proxy['scheme']}")

    def close(self) -> None:
        conn, self.conn = self.conn, None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def post(
        self,
        path: str,
        body: bytes,
        headers: dict,
        timeout: float,
    ) -> tuple[int, bytes]:
        """POST and return (status, body). Reconnects once on a stale socket."""
        last_exc: Exception | None = None
        for attempt in range(2):
            fresh = self.conn is None
            if self.conn is None:
                self.conn = self._new_conn(timeout)
            conn = self.conn
            try:
                conn.timeout = max(float(timeout), 1.0)
                if conn.sock is None:
                    conn.connect()
                    # TCP_NODELAY avoids the 40ms delayed-ACK stall when
                    # headers and body travel in separate writes.
                    try:
                        conn.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    except OSError:
                        pass
                conn.sock.settimeout(conn.timeout)
                conn.request("POST", path, body=body, headers=headers)
                resp = conn.getresponse()
                data = resp.read()
                status = resp.status
                if resp.will_close:
                    self.close()
                return status, data
            except ssl.SSLCertVerificationError as exc:
                last_exc = exc
                self.close()
                break
            except (
                http.client.HTTPException,
                OSError,
                ssl.SSLError,
                TimeoutError,
                ConnectionError,
            ) as exc:
                last_exc = exc
                self.close()
                if attempt == 1 or fresh:
                    # A brand-new connection failing is not a stale keep-alive;
                    # retrying the same broken network immediately adds nothing.
                    break
        assert last_exc is not None
        raise last_exc


# ---------------------------------------------------------------------------
# Unified Bot API client
# ---------------------------------------------------------------------------
class BotAPI:
    """Minimal Bot API client shared by Telegram and Bale."""

    def __init__(
        self,
        platform: str,
        *,
        base_url: str | None = None,
        token: str | None = None,
        token_env: str | None = None,
        token_file: str | None = None,
        vault_credential: str | None = None,
        proxy_url: str | None = None,
        proxy_env: str | None = None,
        timeout: float = 35.0,
        max_message_chars: int = MAX_MESSAGE_CHARS,
        env: dict | None = None,
        ssl_context: ssl.SSLContext | None = None,
        user_agent: str | None = None,
    ):
        self.platform = str(platform)
        base = base_url or DEFAULT_BASE_URLS.get(self.platform)
        if not base:
            raise ValueError(f"unknown platform {platform!r} needs a base_url")
        base = str(base).strip()
        if "{token}" not in base:
            base = base.rstrip("/") + "/bot{token}"
        self.base_url = base

        env = os.environ if env is None else env
        token_value, source = resolve_token(
            self.platform,
            token=token,
            token_env=token_env,
            token_file=token_file,
            vault_credential=vault_credential,
            env=env,
        )
        self._token = token_value
        self.token_source = source
        self._secrets = (self._token,)

        parts = urllib.parse.urlsplit(self.base_url.replace("{token}", "TOKEN"))
        self.scheme = (parts.scheme or "https").lower()
        self.host = parts.hostname
        if not self.host:
            raise ValueError("base_url is missing a host")
        self.port = parts.port or (443 if self.scheme == "https" else 80)

        if source == "vault":
            dc = load_dynamic_credentials()
            if dc is not None and hasattr(dc, "ensure_allowed_url"):
                try:
                    dc.ensure_allowed_url(
                        self.base_url.replace("{token}", self._token), [self.host]
                    )
                except Exception as exc:
                    raise TokenError(
                        f"vault credential host not allowed for {self.platform}: "
                        f"{self.host} ({exc.__class__.__name__})"
                    ) from None

        effective_proxy = (proxy_url or "").strip() or None
        if effective_proxy is None and proxy_env:
            effective_proxy = str(env.get(proxy_env, "") or "").strip() or None
        self.proxy_url = effective_proxy
        self._proxy = _parse_proxy(effective_proxy) if effective_proxy else None

        self.timeout = float(timeout)
        self.max_message_chars = int(max_message_chars)
        self.user_agent = user_agent or f"telegram-bale-bridge/{VERSION}"
        self._ssl_context = ssl_context or ssl.create_default_context()

        # Keep the token unquoted in the path: Secure Vault surrogates are only
        # swapped when they reach the URL verbatim (percent-encoding breaks it).
        template_path = urllib.parse.urlsplit(self.base_url).path.rstrip("/")
        self._base_path = template_path.replace("{token}", self._token)
        if not self._base_path.startswith("/"):
            self._base_path = "/" + self._base_path

        self._local = threading.local()
        self._all_lock = threading.Lock()
        self._all_transports: list[_Transport] = []

    # -- representation hides credentials ----------------------------------
    def __repr__(self) -> str:  # pragma: no cover - trivial
        return (
            f"<BotAPI platform={self.platform} host={self.host} "
            f"scheme={self.scheme} token=***>"
        )

    __str__ = __repr__

    @property
    def secrets(self) -> tuple[str, ...]:
        return self._secrets

    def redact(self, text: object) -> str:
        return redact(text, self._secrets)

    def _transport(self) -> _Transport:
        transports = getattr(self._local, "transports", None)
        if transports is None:
            transports = {}
            self._local.transports = transports
        key = (self.scheme, self.host, self.port, self.proxy_url)
        transport = transports.get(key)
        if transport is None:
            transport = _Transport(
                self.scheme,
                self.host,
                self.port,
                proxy=self._proxy,
                ssl_context=self._ssl_context,
            )
            transports[key] = transport
            with self._all_lock:
                self._all_transports.append(transport)
        return transport

    def close(self) -> None:
        with self._all_lock:
            transports = list(self._all_transports)
            self._all_transports.clear()
        for transport in transports:
            transport.close()
        self._local = threading.local()

    # -- core call ----------------------------------------------------------
    def call(
        self,
        method: str,
        params: dict | None = None,
        timeout: float | None = None,
    ) -> object:
        """Call one Bot API method and return its ``result``."""
        body = json.dumps(params or {}, ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "Connection": "keep-alive",
            "User-Agent": self.user_agent,
        }
        effective_timeout = self.timeout if timeout is None else float(timeout)
        path = f"{self._base_path}/{method}"
        try:
            status, data = self._transport().post(
                path, body, headers, effective_timeout
            )
        except Exception as exc:
            raise BotAPIError(
                redact(
                    f"network error: {exc.__class__.__name__}: {exc}", self._secrets
                ),
                method=method,
                platform=self.platform,
            ) from None

        payload: dict = {}
        if data:
            try:
                parsed = json.loads(data.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict):
                    payload = parsed
            except ValueError:
                payload = {}

        ok = bool(payload.get("ok")) if payload else False
        if status != 200 or not ok:
            description = payload.get("description")
            if not description:
                description = (
                    f"invalid response (HTTP {status})"
                    if status == 200
                    else f"HTTP {status}"
                )
            code = payload.get("error_code") or status
            retry_after = None
            parameters = payload.get("parameters")
            if isinstance(parameters, dict):
                retry_after = parameters.get("retry_after")
            raise BotAPIError(
                redact(str(description), self._secrets),
                error_code=code,
                retry_after=retry_after,
                method=method,
                platform=self.platform,
            )
        return payload.get("result")

    # -- convenience --------------------------------------------------------
    def get_me(self, timeout: float = 10.0) -> dict:
        result = self.call("getMe", timeout=timeout)
        return result if isinstance(result, dict) else {}

    def send_text(
        self,
        chat_id: int,
        text: str,
        *,
        disable_web_page_preview: bool | None = None,
    ) -> int:
        """Send *text* split into platform-sized chunks. Returns chunk count."""
        chunks = split_text(text, self.max_message_chars)
        sent = 0
        for chunk in chunks:
            params: dict = {"chat_id": chat_id, "text": chunk}
            if disable_web_page_preview is not None:
                params["disable_web_page_preview"] = disable_web_page_preview
            self.call("sendMessage", params)
            sent += 1
        return sent


def split_text(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split a long reply on paragraph/line/word boundaries where possible."""
    limit = max(int(limit), 1)
    text = str(text).strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n\n", 0, limit)
        if cut < limit // 2:
            cut = rest.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = rest.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        piece = rest[:cut].strip()
        if piece:
            chunks.append(piece)
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks
