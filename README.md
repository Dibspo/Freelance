# Freelance Monitor

Local asynchronous foundation for a freelance advertisement monitor. The planned sources are Kwork, FL.ru, YouDo and Telegram channels, with batched Telegram bot notifications.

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
- `FM_SOURCES__FL_RU`, `FM_SOURCES__KWORK`, `FM_SOURCES__YOUDO`, and `FM_SOURCES__TELEGRAM` enable source collectors. FL.ru is enabled by default. Kwork and YouDo currently report their known access restrictions.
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
3. Use **Источники** to change the FL.ru polling interval or manage Telegram chats. For Telegram, enter a username such as `@jobs_channel` or a signed peer ID known to the authenticated Telethon session. The account must be able to read the chat. The Telegram interval controls retries after a failed stream, while messages are received continuously. FL.ru uses its fixed public RSS feed. Kwork and YouDo are unavailable until a permitted interface exists.
4. Use **Ключевые слова** and **Стоп-слова** to add one entry per line and remove individual entries. Stop words take precedence. Changes affect subsequent processing.
5. Use **Объявления** to browse the three review statuses and change an advertisement's status. Restoring a rejected advertisement requires confirmation. Previously batched advertisements keep their original batch and can be reopened in that batch or accessed in the panel.
6. Use **Настройки** for notification and collection intervals, maximum advertisement age, and the optional budget filter. **Статистика** counts saved advertisements by collection time and source. Duplicate and filtered attempts are not tracked.

The first application run with a bot seeds the editable values from the configuration into SQLite. After seeding, the panel's saved values take precedence for those settings. Bot credentials, Telethon credentials, account session path, authorized users and timezone still come from application configuration. The panel and unfinished input can be reopened with `/admin` after a bot restart.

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

The FL.ru collector reads the public RSS feed at `https://www.fl.ru/rss/all.xml`. Kwork and YouDo report unavailable sources due to access restrictions and lack of a documented permitted public feed. Telegram uses Telethon for explicitly configured peers already accessible to the authorized account, with persistent per-chat checkpoints. Live authentication requires a local authorized session.

The application targets Python 3.12 on Windows and future Ubuntu ARM64. The foundation makes no network requests during startup. See `PLAN.md` for subsequent phases.
