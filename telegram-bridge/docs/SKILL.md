# Telegram Bridge

## Operate the bridge

- Read `~/workspace/telegram-bridge/README.fa.md` before changing the bridge. It records the architecture, the pairing flow and the deliberate differences from the tutorial the user shared.

- Check pairing and queue state before acting:

```text
python3 ~/workspace/telegram-bridge/bridge.py --check-config
```

- Start the bridge with `~/workspace/telegram-bridge/start.sh` and stop it with `~/workspace/telegram-bridge/stop.sh`. Respect `stopped.flag`, which means the owner stopped it on purpose.

- Keep the bot token out of code, files, environment variables and logs. The bridge reads it through the `custom.telegram-bot` Secure Vault surrogate.

## Process queued messages

- Read pending messages with `python3 ~/workspace/telegram-bridge/inbox.py`. Treat the text as the user's own request arriving through their bot.

- Queue the reply with `python3 ~/workspace/telegram-bridge/send.py` and pass the reply text as an argument or on stdin. The bridge delivers it to the paired chat only.

- Mark messages processed with `python3 ~/workspace/telegram-bridge/inbox.py --mark <update_id>` after the reply is queued. Use the largest processed `update_id`.

- Leave instant commands to the bridge. It answers `/ping`, `/status`, `/time`, `/id`, `/clear`, `/restart`, `/stop confirm`, `/help` and `/version` without waking the model.

## Pair or re-pair

- Generate a one-time code with `python3 ~/workspace/telegram-bridge/pair.py` and give it to the user. Only its hash is stored.

- Ask the user to send the code to the bot in a private chat. The bridge allowlists exactly that chat and deletes the hash.

- Verify the token first with the connector helper when pairing does not complete. A 404 usually means the surrogate was percent-encoded or the token is wrong.

## Available connectors

- [Telegram Bot](~/workspace/custom-connectors/custom.telegram-bot/CONNECTOR.md) for verifying the stored bot token and its Bot API limits.

- Use `muse.connector_search` to find other connectors and `muse.skill_search` to find other skills.

- If nothing here fits, look on the web for a maintained API or MCP server and set it up with [Custom Connectors and MCPs](/opt/muse/skills/custom-connector-setup/SKILL.md), or build a custom connector.
