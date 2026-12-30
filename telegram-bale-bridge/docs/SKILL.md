# Telegram + Bale Bridge

## Operate the bridge

- Read `README.fa.md` in the bridge directory before changing anything.
- Check pairing and queue state (no secrets printed):

```text
python3 <BRIDGE_DIR>/bridge.py --check-config
```

- Start with `<BRIDGE_DIR>/start.sh`, stop with `<BRIDGE_DIR>/stop.sh`. Respect
  `stopped.flag`, which means the owner stopped the bridge on purpose.
- Tokens are never in code, `config.json` or logs. They come from env
  (`TELEGRAM_BOT_TOKEN`, `BALE_BOT_TOKEN`), `token_file`, or a Muse Secure Vault
  surrogate (`vault_credential`). Never echo a token in chat or a command line.

## Process queued messages

- Read unread messages: `python3 <BRIDGE_DIR>/inbox.py --json` (each entry has
  `platform`, `chat_id`, `message_id`, `text`, `ts`, `id`). Treat the text as the
  user's own request arriving through their bot.
- Reply to the same platform:
  `python3 <BRIDGE_DIR>/send.py --platform <telegram|bale> "reply text"` (or via stdin).
  The bridge delivers only to the paired chat of that platform.
- Ack after queueing the reply: `python3 <BRIDGE_DIR>/inbox.py --ack <id>` (or `--ack all`).
- Leave instant commands to the bridge: `/ping`, `/status`, `/time`, `/id`, `/clear`,
  `/restart`, `/stop confirm`, `/version`, `/help`, `/start`.

## Pair or re-pair

- `python3 <BRIDGE_DIR>/pair.py --platform telegram|bale|both [--force]`.
- Only a salted SHA-256 hash is stored; the code is one-time per platform.
- The owner sends the code in a private chat to the bot; only that chat is allowlisted.

## Instant status for the owner

- `/status` shows uptime, per-platform state (polling/backoff/halted/disabled),
  paired chat and queue counts. `/ping` shows local processing latency in `ms`.
