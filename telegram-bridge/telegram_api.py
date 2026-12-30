"""Minimal Telegram Bot API client.

The bot token never appears in this code, in environment variables, or in
logs. It is held by Muse's Secure Vault as the custom.telegram-bot
credential; dynamic_credentials only hands us a surrogate that is swapped
for the real token on the approved HTTPS request to api.telegram.org.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
from dynamic_credentials import (  # noqa: E402
    DynamicCredentialError,
    dynamic_credential_entry,
    ensure_allowed_url,
    read_json_response,
)

CREDENTIAL_NAME = "custom.telegram-bot"
API_HOST = "api.telegram.org"
MAX_MESSAGE_CHARS = 4000


class TelegramError(RuntimeError):
    def __init__(self, description: str, error_code: int | None = None,
                 retry_after: int | None = None):
        super().__init__(description)
        self.description = description
        self.error_code = error_code
        self.retry_after = retry_after


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise TelegramError("redirect refused on authenticated Telegram request")


def call(method: str, params: dict | None = None, timeout: float = 35.0) -> object:
    """Call one Bot API method and return its `result`."""
    # Build the URL by hand instead of url_with_surrogate_path_segment:
    # that helper percent-encodes the surrogate's colon, and the encoded
    # form is not swapped for the real token (Telegram answers 404).
    # The unquoted surrogate in the path is swapped correctly, verified
    # against getMe on 2026-12-30.
    template = f"https://{API_HOST}/bot{{}}/{method}"
    ensure_allowed_url(template, [API_HOST])
    entry = dynamic_credential_entry(CREDENTIAL_NAME)
    placement = entry.get("placement")
    if not (isinstance(placement, dict) and "url_path_segment" in placement):
        raise DynamicCredentialError(f"credential is not url_path_segment: {placement!r}")
    url = template.replace("{}", str(entry["surrogate"]).strip(), 1)
    body = json.dumps(params or {}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(request, timeout=timeout) as response:
            payload = read_json_response(response)
    except urllib.error.HTTPError as exc:
        # Telegram returns a JSON error body; never echo the request URL,
        # because it carries the credential surrogate.
        try:
            payload = json.loads(exc.read().decode("utf-8", errors="replace"))
        except Exception:
            raise TelegramError(f"Telegram HTTP {exc.code}", exc.code) from None
    if not payload.get("ok"):
        retry_after = (payload.get("parameters") or {}).get("retry_after")
        raise TelegramError(
            str(payload.get("description") or "Telegram API error"),
            payload.get("error_code"),
            retry_after,
        )
    return payload.get("result")


def split_text(text: str, limit: int = MAX_MESSAGE_CHARS) -> list[str]:
    """Split a long reply on paragraph/line/word boundaries where possible."""
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []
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
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks


def send_text(chat_id: int, text: str, api_call=call) -> None:
    for chunk in split_text(text):
        api_call("sendMessage", {"chat_id": chat_id, "text": chunk})
