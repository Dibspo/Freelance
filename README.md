# Freelance Monitor

Freelance Monitor collects projects from Kwork, FL.ru and Telegram and sends batched Telegram bot notifications.

## Development on Windows

### Quick start

1. Install Python 3.12.
2. Double-click `start.bat` in the project folder.
3. On the first run, the script creates the environment, installs dependencies, and creates `.env` from the template.
4. To run the Telegram bot, set `FM_TELEGRAM_BOT_TOKEN` and `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS` in `.env`, then run `start.bat` again.

Without a bot token, the app only initializes the local database and exits. With a token and authorized IDs, it starts enabled collectors, processing, notifications, and bot polling.

If startup reports a timeout connecting to Telegram, check direct access from PowerShell with `Test-NetConnection api.telegram.org -Port 443`. For a connection through a proxy, set `FM_TELEGRAM_BOT_PROXY` in `.env` and reopen `start.bat`.

```dotenv
FM_TELEGRAM_BOT_PROXY=HOST:PORT:LOGIN:PASSWORD
```

The four-field format always uses SOCKS5. SOCKS5 URLs can also be used. The same proxy handles startup, polling and bot messages. An empty proxy setting uses a direct connection.

Install Python 3.12 and uv. From the repository root in PowerShell:

```powershell
uv sync --locked --python 3.12
uv run --locked python --version
uv run --locked python -m app.main
uv run --locked pytest
```

If an existing `.venv` uses another Python version, select a separate environment before syncing:

```powershell
$env:UV_PROJECT_ENVIRONMENT = "$PWD/.venv312"
```

The project uses `pyproject.toml` and `uv.lock` for dependencies. Install Chromium for Playwright with:

```powershell
uv run --locked playwright install chromium
```

For pip-based setup, install the dependencies from `requirements.txt` with `python -m pip install -r requirements.txt`.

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
2. Send `/admin`. The control panel shows the enabled platforms and counts from SQLite.
3. Use **Источники** to change the FL.ru polling interval or manage Telegram chats. For Telegram, enter a username such as `@jobs_channel` or a signed peer ID known to the authenticated Telethon session. The account must be able to read the chat. The Telegram interval controls retries after a failed stream, while messages are received continuously. FL.ru uses its fixed public RSS feed. Use **Kwork** to enable the general results page and set its polling interval.
4. Use **Ключевые слова** and **Стоп-слова** to add one entry per line and remove individual entries. Stop words take precedence. Changes affect subsequent processing.
5. Use **Объявления** to browse the three review statuses and change an advertisement's status. Restoring a rejected advertisement requires confirmation. Previously batched advertisements keep their original batch and can be reopened in that batch or accessed in the panel.
6. Use **Настройки** for notification and collection intervals, maximum advertisement age, and the optional budget filter. **Статистика** counts saved advertisements by collection time and source. Duplicate and filtered attempts are not tracked.

The first application run with a bot seeds the editable values from the configuration into SQLite. After seeding, the panel's saved values take precedence for those settings. Bot credentials, Telethon credentials, account session path, authorized users and timezone still come from application configuration. The panel and unfinished input can be reopened with `/admin` after a bot restart.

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

**/admin → Объявления → 🗑 Очистить всё** shows counts across all statuses. Confirming permanently clears ads for everyone, including their batches, deliveries and active sessions. A changed list requires fresh confirmation. The action is disabled when empty. SQLite schema 6 retains IDs and content hashes to prevent reimport, along with settings, keywords, sources and Telegram checkpoints. Statistics use the remaining ads. New ads written after cleanup appear normally.

The bot attempts to delete tracked pending review cards and obsolete notifications, leaving saved messages in place. If Telegram refuses deletion, the bot tries to remove the keyboard. An old message may remain visible, but its expired buttons cannot change a new review.

## Architecture

Application code is grouped under `app/`:

- `app/main.py` coordinates logging, schema initialization, collectors, bounded processing, notifications, bot polling, and resource shutdown.
- `app/collectors/` contains the shared collector contract and source adapters for FL.ru, Kwork, YouDo and Telegram.
- `app/browser/manager.py` owns shared headless-configurable Chromium lifecycle and isolated contexts.
- `app/processing/` separates normalization, relevance filtering and content deduplication APIs.
- `app/database/` contains SQLite lifecycle, repository exports and the migration package. Schema migrations are currently applied by `connection.py`.
- `app/models/` defines immutable source, advertisement and notification batch records. Timestamps normalize to UTC; unknown dates and budgets are `None`.
- `app/config.py` loads typed settings. `app/logging_config.py` configures console logging.
- `app/bot/` contains Russian advertisement review handlers and keyboards. `app/services/notifications.py` persists batches and retries pending per-user deliveries. `app/services/scheduler.py` runs isolated collection cycles and bounded queue workers.
- `tests/` contains isolated pytest tests using temporary databases and configuration fixtures.

Collectors implement the shared `Collector` protocol and perform one collection pass. The application coordinates writes and owns collection scheduling and buffering.

The FL.ru collector reads the public RSS feed at `https://www.fl.ru/rss/all.xml`. YouDo reports an unavailable source. Telegram uses Telethon for explicitly configured peers already accessible to the authorized account, with persistent per-chat checkpoints. Live authentication requires a local authorized session.

The application targets Python 3.12 on Windows and future Ubuntu ARM64. Startup with a configured bot token checks Telegram connectivity. See `PLAN.md` for subsequent phases.
