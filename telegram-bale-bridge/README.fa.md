# پل یکپارچهٔ تلگرام + بله

پل ربات دوکاره برای **تلگرام** و **بله**: هر دو پلتفرم هم‌زمان و مستقل (هر کدام یک
thread جداگانه) با long polling کار می‌کنند، دستورهای فوری را زیر چند میلی‌ثانیه
و بدون بیدارکردن مدل جواب می‌دهند و پیام‌های معمولی را در صف `inbox.jsonl` برای
دستیار می‌گذارند. معماری و قواعد امنیتی از نسخهٔ اثبات‌شدهٔ `kamangar-muse-skills/telegram-bridge`
گرفته شده و برای دو پلتفرم یکپارچه شده است.

## معماری

```text
   API تلگرام (api.telegram.org)          API بله (tapi.bale.ai)
              │ long polling (۲۵ ثانیه)             │ long polling (۲۵ ثانیه)
              ▼                                     ▼
      worker تلگرام (thread ۱)  ──┐   ┌──  worker بله (thread ۲)
                                  ▼   ▼
                        bridge.py  (پل واحد)
              ┌─────────────┴──────────────┐
              │ دستور فوری ──► پاسخ مستقیم (بدون بیدارکردن مدل)
              │ پیام معمولی ──► inbox.jsonl (با برچسب platform)
              │ outbox.jsonl ──► sendMessage به چت جفت‌شدهٔ همان پلتفرم
              └────────────────────────────┘
```

- **`bot_api.py`** — کلاینت واحد Bot API برای هر دو پلتفرم (فقط کتابخانهٔ استاندارد
  پایتون): اتصال keep-alive پایدار برای پاسخ‌های میلی‌ثانیه‌ای، پروکسی اختیاری
  (`http://`، `socks5://`، `socks5h://`)، پوشاندن توکن در همهٔ خطاها/لاگ‌ها (`***`)،
  تکه‌کردن پیام‌های بلندتر از ۴۰۹۶ کاراکتر.
- **`bridge.py`** — پل اصلی: یک worker جدا برای هر پلتفرم، دستورهای فوری، صف ورودی و
  خروجی، ذخیرهٔ اتمیک offset در `state.json`، محافظت ۴۰۱/۴۰۳/۴۰۴، backoff نمایی.
- **`pair.py`** — ساخت کد جفت‌سازی یک‌بارمصرف برای `telegram`، `bale` یا `both` (فقط
  هش نمک‌دار SHA-256 ذخیره می‌شود).
- **`send.py`** — گذاشتن جواب در صف خروجی، یا ارسال فوری با `--direct` به همان پلتفرم.
- **`inbox.py`** — دیدن پیام‌های پردازش‌نشده (`--platform`، `--json`، `--count`) و
  علامت‌گذاری `--ack`.
- **`start.sh` / `stop.sh` / `run.sh`** — اجرا، توقف و نظارت (راه‌اندازی دوباره فقط
  وقتی پل `/restart` بخواهد؛ کد خروج ۷۵).
- **`hooks/bridge-inbox.sh`** — hook سبک بیدارکردن دستیار؛ فقط وقتی پیام پردازش‌نشده
  هست بیدار می‌کند (`unread > 0`). متن دستور hook در `hooks/HOOK_PROMPT.fa.md`.
- **`systemd/telegram-bale-bridge.service`** — قالب سرویس systemd برای VPS.
- **`config.example.json`** — نمونهٔ بدون راز؛ آن را به `config.json` کپی کن.
- **`SECURITY.md`** — جزئیات امنیت توکن، جفت‌سازی و جداسازی مالک.
- **`test_bridge.py`** — تست آفلاین کامل با سرور ساختگی Bot API برای هر دو پلتفرم
  به‌صورت هم‌زمان.

## ۱) گرفتن توکن ربات

### تلگرام

۱. در تلگرام به [@BotFather](https://t.me/BotFather) پیام بده و `/newbot` بفرست.
۲. یک نام و یک یوزرنیم (که به `bot` ختم شود) انتخاب کن.
۳. توکنی که می‌دهد (شبیه `123456789:AAH...`) را فقط در متغیر محیطی یا فایل توکن
   بگذار؛ هرگز در چت، کد یا `config.json` ننویس.

### بله

۱. در بله به `@BotFather` پیام بده و `/newbot` بفرست.
۲. توکن ربات بله را هم فقط در متغیر محیطی یا فایل توکن نگه دار.

### تنظیم توکن (روی VPS)

```bash
export TELEGRAM_BOT_TOKEN='...'   # یا در /etc/telegram-bale-bridge.env با chmod 600
export BALE_BOT_TOKEN='...'
```

یا در `config.json` یکی از این‌ها را بده (بدون خود توکن):
`"token_file": "/etc/telegram-bale-bridge/telegram.token"` یا
`"vault_credential": "custom.telegram-bot"` (روی Muse، با surrogate مخزن امن).

### پروکسی تلگرام (برای ایران)

اگر تلگرام فیلتر است، `TELEGRAM_PROXY_URL` را تنظیم کن؛ هم `socks5h://` و هم
`http://` پشتیبانی می‌شود (یا در `config.json` فیلد `proxy_url` پلتفرم تلگرام را
پر کن):

```bash
export TELEGRAM_PROXY_URL='socks5h://127.0.0.1:1080'
```

بله به پروکسی نیاز ندارد و پروکسی تلگرام روی آن اعمال نمی‌شود (برای بله جداگانه
`BALE_PROXY_URL` یا `proxy_url` داری).

## ۲) تنظیم و راه‌اندازی (۳ فرمان روی VPS)

```bash
cp config.example.json config.json && chmod 600 config.json   # ۱
python3 pair.py --platform both                                 # ۲
./start.sh                                                      # ۳
```

سپس کد چاپ‌شده (مثل `BRG-1A2B3C4D`) را در **چت خصوصی** ربات تلگرام بفرست تا همان چت
جفت شود؛ در بله هم همان کد را برای ربات بله بفرست تا `bale_chat_id` ثبت شود. اگر
جفت‌سازی جدا می‌خواهی، `pair.py --platform telegram` و `pair.py --platform bale` را
جدا اجرا کن.

برای تست فوری `/ping` بفرست؛ باید فوری جواب بگیرد. بعد یک پیام معمولی بفرست تا در
`inbox.jsonl` قرار بگیرد.

### اجرا با systemd

```bash
sudo cp systemd/telegram-bale-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now telegram-bale-bridge
sudo journalctl -u telegram-bale-bridge -f
```

## ۳) دستورهای فوری (بدون بیدارکردن مدل)

| دستور | کار |
| --- | --- |
| `/start` و `/help` | راهنما |
| `/ping` | پاسخ `pong` با تأخیر پردازش محلی به `ms` |
| `/status` | مدت روشن بودن، وضعیت و جفت‌بودن هر پلتفرم، شمار صف ورودی و خروجی |
| `/time` | ساعت تهران و UTC |
| `/id` | شناسهٔ چت تو در همان پلتفرم |
| `/clear` | علامت‌زدن همهٔ پیام‌های پردازش‌نشده به‌عنوان پردازش‌شده |
| `/restart` | راه‌اندازی دوبارهٔ پل (کد خروج ۷۵، `run.sh`/systemd دوباره بالا می‌آورد) |
| `/stop confirm` | خاموش‌کردن عمدی پل (بدون `confirm` فقط راهنما می‌دهد) |
| `/version` | نسخهٔ پل |
| `/help` | همین راهنما |

## ۴) صف‌ها و ابزارها

- `inbox.jsonl` — هر پیام معمولی مالک: `id`، `platform` (`telegram` یا `bale`)،
  `chat_id`، `message_id`، `text`، `ts`، `seq`، `update_id`، `from_id`، `username`.
- `outbox.jsonl` — هر جواب: `id`، `platform`، `chat_id`، `text`، `queued_at`.
- `state.json` — offset هر پلتفرم، زمان آخرین poll و شناسهٔ ارسال‌های خروجی (نوشتن
  اتمیک با `tmp` + `os.replace`).
- `agent_state.json` — شناسهٔ پیام‌های ack‌شده.

```bash
python3 inbox.py --json                 # دیدن پیام‌های پردازش‌نشده
python3 inbox.py --platform bale        # فقط پیام‌های بله
python3 inbox.py --ack <id>             # علامت‌زدن پردازش‌شده
python3 inbox.py --ack all              # علامت‌زدن همه
python3 send.py --platform telegram "متن پاسخ"
python3 send.py --platform bale --direct "ارسال فوری"
python3 bridge.py --check-config        # خلاصهٔ وضعیت (بدون راز)
python3 bridge.py --once                # یک دور poll و flush و خروج
```

## ۵) چک‌لیست امنیتی

- [ ] توکن فقط در متغیر محیطی / فایل توکن ۰۶۰۰ / مخزن امن Muse است؛ در `config.json`
      و ریپو نیست.
- [ ] `config.json`، `state.json`، `inbox.jsonl`، `outbox.jsonl`، لاگ و pid در
      `.gitignore` هستند و commit نشده‌اند.
- [ ] فقط چت جفت‌شدهٔ خصوصی پذیرفته می‌شود؛ پیام غریبه‌ها بی‌صدا نادیده گرفته می‌شود.
- [ ] کد جفت‌سازی فقط یک‌بار مصرف می‌شود و فقط هش نمک‌دار آن ذخیره می‌شود.
- [ ] `stopped.flag` بعد از خاموشی عمدی سر جایش است تا hook پل را خودکار روشن نکند.
- [ ] `python3 test_bridge.py` را دیده‌ای که کامل سبز است.

## ۶) تست آفلاین

```bash
python3 test_bridge.py
```

تست‌ها یک سرور ساختگی Bot API برای هر دو پلتفرم به‌صورت هم‌زمان روی `127.0.0.1` بالا
می‌آورند و جفت‌سازی، دستورهای فوری، صف‌ها، امنیت توکن، chunk کردن پیام بلند، تداوم
offset بعد از restart و کار هم‌زمان دو پلتفرم را می‌سنجند.

## نکته‌های عملیاتی

- برای هر توکن فقط **یک** مصرف‌کنندهٔ `getUpdates` باید فعال باشد؛ دو پل هم‌زمان روی
  یک توکن خطای ۴۰۹ می‌گیرد.
- 🔢 در متن‌های فارسی خروجی ربات، عددها با رقم فارسی نوشته می‌شوند (طبق سلیقهٔ کاربر).
- پیام‌های تأییدنشدهٔ تلگرام تا ۲۴ ساعت روی سرور تلگرام می‌مانند؛ offset ذخیره‌شده
  جلوی تکرار را می‌گیرد.
- پل یک پردازش پس‌زمینه است؛ hook اگر پل خوابیده باشد و مالک عمداً خاموشش نکرده
  باشد، دوباره روشنش می‌کند.
