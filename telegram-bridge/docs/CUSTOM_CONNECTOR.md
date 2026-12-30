# Telegram Bot

- `custom.telegram-bot` connects Muse to the user's personal Telegram bot through the Telegram Bot API. It authenticates with the registered `api_key` credential and calls only `api.telegram.org`.

- Run the read helper at `~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py` to verify the token. Send and receive messages through the bridge in `~/workspace/telegram-bridge/`, which enforces the paired-chat allowlist.

## Connect

- Reuse these exact details to reconnect, because the placement cannot be read back later:

```json
{
  "provider": "telegram-bot",
  "auth_scheme": "api_key",
  "placement": "url_path_segment:/bot{}",
  "api_hosts": ["api.telegram.org"]
}
```

- Prove access with a harmless read before the first change in a conversation:

```text
python3 ~/workspace/custom-connectors/custom.telegram-bot/bin/telegram_bot.py get-me
```

- Read the returned `id`, `first_name`, `username` and `is_bot` fields. This call was verified on 2026-12-30 and returned the user's bot.

## Credentials

- The registered connection holds the credential. Helpers import `/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py`, which returns an `hsurr:` surrogate and places it where the provider reads the key. Muse swaps in the real credential only on an approved request to a registered host.

- Build the Bot API URL with the surrogate unquoted in the path. Percent-encoding its colon stops the swap and Telegram answers 404, which was verified on 2026-12-30.

- Never put a key, token, password or cookie in this doc, a helper, a command argument, an environment variable or a log. Never ask the user to paste one in chat.

- Keep redirects disabled on authenticated requests.

- On a 401 or 403, check the request first. Confirm that the helper attached the credential, that the host is registered and that the placement and scopes match.

- Only when a request that carried the credential is still rejected, call `credentials.request_api_access` with the details above and `"reconnect": true`.

## Verify the bot

- Run the `get-me` command above to confirm which bot the stored token belongs to. It reads only and changes nothing.

## Send and receive

- Use the bridge scripts instead of calling `sendMessage` or `getUpdates` directly. A second `getUpdates` consumer conflicts with the running bridge and Telegram returns 409.

```text
python3 ~/workspace/telegram-bridge/inbox.py
python3 ~/workspace/telegram-bridge/send.py "reply text"
python3 ~/workspace/telegram-bridge/inbox.py --mark <update_id>
```

- Read pending owner messages from `inbox.py`, queue the reply with `send.py`, then mark the processed `update_id`. The bridge sends queued replies only to the paired chat.

## Recover from errors

- Treat a 404 from `getMe` as a token or placement problem. Check that the surrogate reached the URL unquoted before asking the user to reconnect.

- Treat a 409 as a second polling consumer on the same token. Stop the extra consumer and keep one bridge instance.

- After a failed or timed-out change, check the current state with a read before trying again, because the first request may have completed.

## Limits

- Reach only the one bot whose token is stored. This connector does not read the user's personal Telegram account, chats or contacts.

- Keep one polling bridge per token. Telegram keeps unconfirmed updates for up to 24 hours.

## Related skills

- [Telegram Bridge](~/workspace/custom-skills/telegram-bridge/SKILL.md)

- Use `muse.skill_search` to find other skills and `muse.connector_search` to find other connectors.
