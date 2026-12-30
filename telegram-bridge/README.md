# Koda Telegram Bridge

پل اختصاصی Koda برای وصل‌کردن Muse به یک ربات تلگرام شخصی؛ بدون نیاز
به بازکردن اپ Muse برای پیام‌دادن به دستیار.

> A dedicated Telegram bridge for Koda on Muse: instant commands are
> answered locally, normal messages wake the model only when they arrive,
> and only the paired owner chat is accepted.

## چرا این نسخه؟

این ریپو مسیر ساخت نسخه‌ای است که واقعاً راه‌اندازی و تست شده، با سه
تفاوت مهم نسبت به آموزش‌های رایج:

1. **توکن در Secure Vault می‌ماند.** نه در کد، نه در فایل `.env`، نه در
   متغیر محیطی و نه در لاگ. کد فقط یک surrogate می‌گیرد که روی درخواست
   HTTPS به `api.telegram.org` با توکن واقعی جایگزین می‌شود.
2. **فقط چت مالک پذیرفته می‌شود.** جفت‌سازی با کد یک‌بارمصرف انجام
   می‌شود، فقط هش کد ذخیره می‌شود و پیام هر چت دیگری نادیده گرفته
   می‌شود.
3. **مدل هر دو دقیقه بیدار نمی‌شود.** یک hook هر ۱۰ ثانیه صف ورودی را
   بررسی می‌کند و فقط با پیام تازه Koda را بیدار می‌کند. دستورهای فوری
   اصلاً مدل را بیدار نمی‌کنند.

## معماری

```text
Telegram Bot API
      │  long polling (getUpdates, timeout=25)
      ▼
  bridge.py ──── دستور فوری ───► پاسخ مستقیم در تلگرام
      │
      │  پیام معمولی
      ▼
  inbox.jsonl ──► hook (هر ۱۰ ثانیه) ──► بیدارکردن Koda
                                              │
  outbox.jsonl ◄──────────────────────────────┘
      │
      ▼
  bridge.py ──── sendMessage ───► تلگرام
```

- `bridge.py` — پل اصلی: long polling، دستورهای فوری، صف ورودی/خروجی،
  offset ماندگار، تلاش دوباره با backoff
- `telegram_api.py` — کلاینت حداقلی Bot API با surrogate امن
- `send.py` — گذاشتن جواب در صف خروجی، یا `--direct` برای ارسال فوری
- `inbox.py` — دیدن پیام‌های پردازش‌نشده و علامت‌گذاری آن‌ها
- `pair.py` — ساخت کد جفت‌سازی یک‌بارمصرف
- `start.sh` / `stop.sh` / `run.sh` — اجرا، توقف و نظارت بر پل
- `hooks/telegram-bridge-inbox.sh` — اسکریپت hook بررسی صف ورودی
- `hooks/HOOK_PROMPT.fa.md` — متن دستور hook برای Koda
- `docs/CUSTOM_CONNECTOR.md` — سند اتصال امن توکن در Muse
- `docs/SKILL.md` — مهارت کار با پل برای Koda
- `test_bridge.py` — تست آفلاین با API ساختگی

## راه‌اندازی

1. در تلگرام به [@BotFather](https://t.me/BotFather) پیام بده:
   `/newbot`، یک اسم انتخاب کن و یک یوزرنیم که به `bot` ختم شود.
2. توکن ربات را فقط از مسیر اتصال امن Muse ثبت کن
   (`custom.telegram-bot`، میزبان `api.telegram.org`،
   placement برابر `url_path_segment:/bot{}`).
   جزئیات در [docs/CUSTOM_CONNECTOR.md](docs/CUSTOM_CONNECTOR.md) است.
   توکن را هرگز در چت، کد یا فایل نگذار.
3. کد جفت‌سازی بساز:

   ```bash
   python3 pair.py
   ```

4. پل را روشن کن:

   ```bash
   ./start.sh
   ```

5. کد جفت‌سازی را در چت خصوصی برای ربات بفرست. ربات جواب می‌دهد که
   جفت شده است.
6. hook را با اسکریپت و متن داخل پوشهٔ `hooks/` بساز و فعال کن تا
   پیام‌های معمولی Koda را بیدار کنند.
7. تست کن: `/ping` باید فوری جواب بدهد و یک پیام معمولی باید از مسیر
   صف ورودی پردازش شود.

## دستورهای فوری

| دستور | کار |
| --- | --- |
| `/start` و `/help` | راهنما |
| `/ping` | تست زنده‌بودن |
| `/status` | وضعیت پل و صف |
| `/time` | ساعت تهران |
| `/id` | شناسهٔ چت |
| `/clear` | پاک‌کردن صف پردازش‌نشده |
| `/restart` | راه‌اندازی دوبارهٔ پل |
| `/stop confirm` | خاموش‌کردن پل |
| `/version` | نسخهٔ پل |

## نکته‌های مهم

- برای هر توکن فقط یک مصرف‌کنندهٔ `getUpdates` باید فعال باشد؛ اجرای
  هم‌زمان دو پل خطای 409 می‌گیرد.
- surrogate باید بدون percent-encoding در مسیر URL قرار بگیرد؛ فرم
  کدگذاری‌شده جایگزین نمی‌شود و تلگرام 404 می‌دهد.
- فایل‌های اجرایی (`config.json`، `state.json`، `inbox.jsonl`،
  `outbox.jsonl`، لاگ و pid) در `.gitignore` هستند و نباید commit شوند.
- پل یک پردازش پس‌زمینه است. hook، اگر پل خوابیده باشد و مالک آن را
  عمداً خاموش نکرده باشد، دوباره روشنش می‌کند؛ با این حال بعد از
  جابه‌جایی ماشین ممکن است چند ثانیه وقفه باشد.

## تست

```bash
python3 test_bridge.py
```

راهنمای فارسی کامل‌تر: [README.fa.md](README.fa.md)
