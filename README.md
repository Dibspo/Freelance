# Freelance Monitor

Local asynchronous foundation for a freelance advertisement monitor. The planned sources are Kwork, FL.ru, YouDo and Telegram channels, with batched Telegram bot notifications.

## Development on Windows

### Quick start

1. Install Python 3.12.
2. Double-click `start.bat` in the project folder.
3. On the first run, the script creates the environment, installs dependencies, and creates `.env` from the template.
4. To run the Telegram bot, set `FM_TELEGRAM_BOT_TOKEN` and `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS` in `.env`, then run `start.bat` again.

Without a bot token, the app only initializes the local database and exits. Collector scheduling is not connected yet.

If startup reports a timeout connecting to Telegram, check direct access from PowerShell with `Test-NetConnection api.telegram.org -Port 443`. For a connection through a proxy, set `FM_TELEGRAM_BOT_PROXY` in `.env` and reopen `start.bat`.

```dotenv
FM_TELEGRAM_BOT_PROXY=HOST:PORT:LOGIN:PASSWORD
FM_TELEGRAM_BOT_PROXY_TYPE=http
```

For the four-field format, use `http` for an HTTP proxy with CONNECT or `socks5` for a SOCKS5 proxy. Proxy URLs such as `http://user:password@host:port` use the protocol in the URL. The same proxy handles startup, polling and bot messages. An empty proxy setting uses a direct connection.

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
- `FM_TELEGRAM_API_ID`, `FM_TELEGRAM_API_HASH`, and `FM_TELEGRAM_BOT_TOKEN` are optional during foundation initialization.
- `FM_TELEGRAM_BOT_PROXY` is an optional proxy address for Telegram Bot API requests.
- `FM_TELEGRAM_BOT_PROXY_TYPE` selects `http` (default) or `socks5` for four-field proxy addresses.
- `FM_TELEGRAM_SESSION_PATH` defaults to `data/telegram.session`.
- `FM_TELEGRAM_SOURCES` is a JSON list of Telegram usernames or peer IDs to monitor, for example `["@jobs_channel", "-1001234567890"]`. The authenticated account must already have access; the collector does not join chats.
- `FM_COLLECTION__INTERVAL_SECONDS` defaults to 300.
- `FM_COLLECTION__QUEUE_CAPACITY` defaults to 100.
- `FM_NOTIFICATIONS__INTERVAL_SECONDS` defaults to 900.
- `FM_NOTIFICATIONS__BATCH_SIZE` defaults to 20.
- `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS` is a Telegram user ID or a comma-separated list of IDs allowed to receive and review advertisements, for example `123456789` or `123456789,987654321`.

`config/keywords.yaml` and `config/sources.yaml` are human-editable configuration templates. Runtime settings currently load from environment variables and `.env`; YAML loading is not wired yet. Keep credentials, runtime databases, logs and Telegram session files local.

## Architecture

Application code is grouped under `app/`:

- `app/main.py` initializes the local database and provides the CLI entry point.
- `app/collectors/` contains the shared collector contract and source adapters for FL.ru, Kwork, YouDo and Telegram.
- `app/browser/manager.py` owns shared headless-configurable Chromium lifecycle and isolated contexts.
- `app/processing/` separates normalization, relevance filtering and content deduplication APIs.
- `app/database/` contains SQLite lifecycle, repository exports and the migration package. Schema migrations are currently applied by `connection.py`.
- `app/models/` defines immutable source, advertisement and notification batch records. Timestamps normalize to UTC; unknown dates and budgets are `None`.
- `app/config.py` loads typed settings. `app/logging_config.py` configures console logging.
- `app/bot/` contains Russian advertisement review handlers and keyboards. `app/services/notifications.py` persists batches and retries pending per-user deliveries. Collector scheduling remains a separate pending phase.
- `tests/` contains isolated pytest tests using temporary databases and configuration fixtures.

Collectors implement the shared `Collector` protocol and perform one collection pass. The application coordinates writes and owns collection scheduling and buffering.

The FL.ru collector reads the public RSS feed at `https://www.fl.ru/rss/all.xml`. Kwork and YouDo report unavailable sources due to access restrictions and lack of a documented permitted public feed. Telegram uses Telethon for explicitly configured peers already accessible to the authorized account, with persistent per-chat checkpoints. Live authentication requires a local authorized session.

The application targets Python 3.12 on Windows and future Ubuntu ARM64. The foundation makes no network requests during startup. See `PLAN.md` for subsequent phases.
