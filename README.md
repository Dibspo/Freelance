# Freelance Monitor

Freelance Monitor collects projects from Kwork, FL.ru and Telegram and sends batched Telegram bot notifications.

## Local installation and startup

Use Python 3.12 and run commands from the project root. The working directory determines the location of `.env`, the database and the Telegram session. Keep a single running instance per bot and database.

### Windows

Run `.\start.bat` in PowerShell or double-click it. The launcher uses uv on PATH to install the locked project into `.venv312`. Without uv, it uses the Windows Python launcher (`py -3.12`) and pip with `requirements.txt`. The first installation needs package downloads. An existing `.env` is preserved.

For a reproducible manual setup with uv, run the following in PowerShell. Selecting the environment first leaves any unrelated `.venv` untouched.

```powershell
$env:UV_PROJECT_ENVIRONMENT = ".venv312"
uv sync --locked --python 3.12
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
.\.venv312\Scripts\python.exe -m app.main
```

With the unmodified template and no bot token in the process environment, expect `Local database initialized` and a successful exit. This creates or migrates the SQLite database without polling Telegram. Back up an existing database before upgrading. After configuring the bot below, run the same module again. It starts collectors, processing, notifications and polling. Stop it with Ctrl+C.

### Linux

Run `bash start.sh` from the root. It uses uv when available, or Python 3.12 with venv and pip. See [LINUX.md](LINUX.md). For the manual uv commands above, use `export UV_PROJECT_ENVIRONMENT=.venv312`, `cp -n .env.example .env` and `.venv312/bin/python` in place of the PowerShell equivalents.

### Tests and optional browser

```powershell
uv lock --check
uv pip check --python .venv312\Scripts\python.exe
.\.venv312\Scripts\python.exe -m pytest -q
```

The pytest suite uses temporary SQLite databases and controlled network fixtures. Run it in a shell without exported `FM_*` or `TG_API_*` overrides. No real tokens, authenticated sessions or running bot are required. The uv checks apply to the locked installation. For pip installations use `.\.venv312\Scripts\python.exe -m pip check`.

Only if you enable browser startup, install Chromium first with `.\.venv312\Scripts\python.exe -m playwright install chromium`. Current collectors run without Chromium.

## Authentication

### Review bot

1. Create a bot using Telegram's @BotFather and put its token in `FM_TELEGRAM_BOT_TOKEN` in the local `.env`.
2. Set `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS` to your positive numeric Telegram user ID. Every listed account has full administration rights, including clearing all advertisements. Group IDs are invalid. Repeated IDs count once.
3. Restart the application and send `/start` from each authorized account in a private chat with the bot. Verify that the menu opens the administration panel. Each user must initiate a conversation before receiving notifications.

If startup times out, check access using `Test-NetConnection api.telegram.org -Port 443`. The optional `FM_TELEGRAM_BOT_PROXY` accepts `HOST:PORT:LOGIN:PASSWORD` or a SOCKS5 URL. This proxy covers the bot connection, polling and delivery only.

### Optional Telegram collection

Receiving notifications requires only the review bot. To read channels and groups, obtain your own Telegram API credentials from [my.telegram.org](https://my.telegram.org), set `TG_API_ID` and `TG_API_HASH`, and set `FM_TELEGRAM_SESSION_PATH` to your local Telethon session. Use a filename ending in `.session`.

If you need to create a session, stop the monitor and run this once in a private local terminal with your configured credentials. Follow the Telethon prompts for your phone number, login code and two-step verification password if requested.

```powershell
.\.venv312\Scripts\python.exe -c "from app.config import Settings; from telethon import TelegramClient; s=Settings(); client=TelegramClient(str(s.telegram_session_path), s.telegram_api_id, s.telegram_api_hash.get_secret_value()); client.start(); client.disconnect()"
```

Restart the monitor, add an accessible channel or group under **/admin → Источники → Telegram**, then enable Telegram collection. The collector reads accessible history on first use. It never joins chats. Keep your session file, login codes, bot token, cookies, proxy credentials and local database private. Never commit them.

## Configuration

Copy `.env.example` to `.env` if no local configuration exists. The application works with defaults. Environment variables override dotenv values.

- `FM_DATABASE_PATH` defaults to `data/freelance_monitor.sqlite3`.
- `FM_LOG_LEVEL` defaults to `INFO`.
- `FM_TIMEZONE` controls administration statistics and publication date display. Use `UTC` (default), a fixed offset such as `+03:00`, or an IANA name such as `Europe/Moscow` if timezone data is installed.
- `TG_API_ID` and `TG_API_HASH` (or `FM_TELEGRAM_API_ID` and `FM_TELEGRAM_API_HASH`) authenticate the Telethon client as your Telegram account. `FM_TELEGRAM_BOT_TOKEN` is for the separate Aiogram review bot.
- `FM_TELEGRAM_BOT_PROXY` is an optional proxy address for Telegram Bot API requests.
- `FM_TELEGRAM_SESSION_PATH` defaults to `telegram_session.session` in the project root. Session files are ignored by Git.
- `FM_TELEGRAM_SOURCES` is a JSON list of Telegram usernames or peer IDs to monitor, for example `["@jobs_channel", "-1001234567890"]`. The authenticated account must already have access; the collector does not join chats.
- `FM_SOURCES__FL_RU`, `FM_SOURCES__KWORK`, `FM_SOURCES__YOUDO`, and `FM_SOURCES__TELEGRAM` enable source collectors. FL.ru is enabled by default. Kwork is off by default. YouDo is unavailable.
- `FM_COLLECTION__INTERVAL_SECONDS` defaults to 300.
- `FM_COLLECTION__QUEUE_CAPACITY` defaults to 100.
- `FM_COLLECTION__PROCESSING_WORKERS` defaults to 2.
- `FM_NOTIFICATIONS__INTERVAL_SECONDS` defaults to 900.
- `FM_NOTIFICATIONS__BATCH_SIZE` defaults to 20.
- `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS` is a Telegram user ID or a comma-separated list of IDs allowed to receive and review advertisements, for example `123456789` or `123456789,987654321`.
- `FM_PROCESSING__INCLUDE_KEYWORDS` and `FM_PROCESSING__EXCLUDE_KEYWORDS` are JSON lists. `FM_PROCESSING__MAX_AGE_DAYS` and `FM_PROCESSING__MINIMUM_BUDGET` are optional filters.
- `FM_BROWSER__ENABLED` controls Chromium startup. `FM_BROWSER__HEADLESS` defaults to true and `FM_BROWSER__CONCURRENCY` limits open browser contexts. No currently enabled source requires a browser.

`config/keywords.yaml` and `config/sources.yaml` are configuration templates. YAML loading is not wired yet. Keep credentials, runtime databases, logs and Telegram session files local.

## Telegram administration

1. Start the application with `start.bat`. Open a private chat with the bot using a Telegram account listed in `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS`.
2. Send `/start` in a private chat to display the persistent **Меню** button. Tap **Меню** or send `/admin` to open the control panel. Reopening it cancels unfinished settings input and preserves your current advertisement review. The panel shows the enabled platforms and counts from SQLite.
3. Use **Источники** to change the FL.ru polling interval or manage Telegram chats. For Telegram, enter a username such as `@jobs_channel` or a signed peer ID known to the authenticated Telethon session. The account must be able to read the chat. The Telegram interval controls retries after a failed stream, while messages are received continuously. FL.ru uses its fixed public RSS feed. Use **Kwork** to enable the general results page and set its polling interval.
4. Use **Ключевые слова** and **Стоп-слова** to add one entry per line and remove individual entries. Stop words take precedence. Changes affect subsequent processing.
5. Use **Объявления** to browse the three review statuses and change an advertisement's status. Restoring a rejected advertisement requires confirmation. Previously batched advertisements keep their original batch and can be reopened in that batch or accessed in the panel.
6. Use **Настройки** for notification and collection intervals, maximum advertisement age, and the optional budget filter. **Статистика** counts saved advertisements by collection time and source. Duplicate and filtered attempts are not tracked.

The first application run with a bot seeds the editable values from the configuration into SQLite. After seeding, the panel's saved values take precedence for those settings. Bot credentials, Telethon credentials, account session path, authorized users and timezone still come from application configuration. After a restart, reopen the panel with `/admin`. Unsubmitted form input and the panel message ID live in memory. Unfinished advertisement reviews persist in SQLite.

## Kwork

Run `start.bat` or `uv sync --locked --python 3.12` from the project root to install the local package in `app/collectors/kwork-parser` and its HTTPX and Selectolax dependencies. For an existing database use **/admin → Источники → Kwork → Включить**. The saved interval controls subsequent passes.

The collector requests the first page of the general project list once per pass. Projects that leave that page between polls may be missed. The shared worker applies the current keyword, stop-word and budget filters. Budget uses the desired amount in RUB, falling back to the maximum when the desired amount is missing. Kwork supplies a retrieval timestamp. Publication time stays unknown, so the age filter allows these projects.

Public results work with an empty `FM_KWORK_COOKIE`. For authenticated access set this optional secret in the Freelance Monitor root `.env` and restart. HTTPX uses environment proxy settings. The client reuses connections and respects retry delays. A failed request or unrecognized page is logged as a source error and retried on a later pass.

## Keyword matching

Enter one word or phrase per line in **Ключевые слова** or **Стоп-слова**. A match in either the title or the description is sufficient. Any stop word takes priority. An empty inclusion list allows all ads that pass the other filters.

Matching ignores case and repeated whitespace. Phrases must appear in order within one field. English terms use whole words, so `java` excludes `JavaScript` from its matches. Punctuation in terms such as `C++` and `Node.js` is literal. Russian words use the first dictionary analysis from local `pymorphy3` for both lists. For example, `бот` matches `бота` and `Telegram-ботов` but skips `заработок`. Ambiguous words can have several readings.

The worker reads the current SQLite-backed settings for each incoming ad. Changes apply to the next ad processed. Previously stored ads keep their review status.

## Reviewing and clearing advertisements

Open a batch with **Посмотреть**. **Интересно** saves the decision and leaves the message without buttons. **Не интересно** immediately rejects the ad and requests deletion of its message. Both move to the next pending ad. **Завершить просмотр** closes the session and requests deletion of the current card without changing its status. Open the notification again to resume. After upgrading, reopen the batch if an older card has no recorded message ID.

**Скрыть** dismisses the notification for that recipient and requests its deletion. Other recipients keep their notifications. Pending ads remain available in **/admin → Объявления → Непросмотренные**.

**/admin → Объявления → 🗑 Очистить всё** shows counts across all statuses. Confirming permanently clears ads for everyone, including their batches, deliveries and active sessions. A changed list requires fresh confirmation. The action is disabled when empty. SQLite retains IDs and content hashes to prevent reimport, along with settings, keywords, sources and Telegram checkpoints. Statistics use the remaining ads. New ads written after cleanup appear normally.

The bot attempts to delete tracked pending review cards and obsolete notifications, leaving saved messages in place. If Telegram refuses deletion, the bot tries to remove the keyboard. An old message may remain visible, but its expired buttons cannot change a new review.

## Architecture

Application code is grouped under `app/`:

- `app/main.py` coordinates logging, schema initialization, collectors, bounded processing, notifications, bot polling, and resource shutdown.
- `app/collectors/` contains the shared collector contract and source adapters for FL.ru, Kwork, YouDo and Telegram.
- `app/browser/manager.py` owns shared headless-configurable Chromium lifecycle and isolated contexts.
- `app/processing/` separates normalization, relevance filtering and content deduplication APIs.
- `app/database/` contains SQLite lifecycle, repository exports and migrations. Schema version 7 is applied by `connection.py`.
- `app/models/` defines immutable source, advertisement and notification batch records. Timestamps normalize to UTC; unknown dates and budgets are `None`.
- `app/config.py` loads typed settings. `app/logging_config.py` configures console logging.
- `app/bot/` contains Russian advertisement review handlers and keyboards. `app/services/notifications.py` persists batches and retries pending per-user deliveries. `app/services/scheduler.py` runs isolated collection cycles and bounded queue workers.
- `tests/` contains isolated pytest tests using temporary databases and configuration fixtures.

Collectors implement the shared `Collector` protocol and perform one collection pass. The application coordinates writes and owns collection scheduling and buffering.

The FL.ru collector reads the public RSS feed at `https://www.fl.ru/rss/all.xml`. YouDo reports an unavailable source. Telegram uses Telethon for explicitly configured peers already accessible to the authorized account, with persistent per-chat checkpoints. The scheduler advances a message checkpoint after processing succeeds, including filtering and duplicate detection. Failed history reads trigger a stream retry after the configured interval. Live authentication requires a local authorized session.

The application targets Python 3.12 on Windows and future Ubuntu ARM64. Startup with a configured bot token checks Telegram connectivity. A failed recipient is retried independently. If Telegram accepts a message but loses the response, a retry may produce a duplicate notification.
