# Freelance Monitor

Local asynchronous foundation for a freelance advertisement monitor. The planned sources are Kwork, FL.ru, YouDo and Telegram channels, with batched Telegram bot notifications.

## Development on Windows

Install Python 3.12 and uv. From the repository root in PowerShell:

```powershell
uv sync --locked --python 3.12
uv run --locked python --version
uv run --locked python -m freelance_monitor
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

## Configuration

Copy `.env.example` to `.env` if no local configuration exists. The application works with defaults. Existing unrelated dotenv entries are ignored. Environment variables override dotenv values.

- `FM_DATABASE_PATH` defaults to `data/freelance_monitor.sqlite3`.
- `FM_LOG_LEVEL` defaults to `INFO`.
- `FM_TELEGRAM_API_ID`, `FM_TELEGRAM_API_HASH`, and `FM_TELEGRAM_BOT_TOKEN` are optional during foundation initialization.
- `FM_TELEGRAM_SESSION_PATH` defaults to `data/telegram.session`.
- `FM_TELEGRAM_SOURCES` is a JSON list of Telegram usernames or peer IDs to monitor, for example `["@jobs_channel", "-1001234567890"]`. The authenticated account must already have access; the collector does not join chats.
- `FM_COLLECTION__INTERVAL_SECONDS` defaults to 300.
- `FM_COLLECTION__QUEUE_CAPACITY` defaults to 100.
- `FM_NOTIFICATIONS__INTERVAL_SECONDS` defaults to 900.
- `FM_NOTIFICATIONS__BATCH_SIZE` defaults to 20.

Paths are relative to the working directory. Keep credentials, runtime databases, logs and Telegram session files local.

## Architecture

- `src/freelance_monitor/config.py` loads typed settings.
- `browser_manager.py` owns a shared headless-configurable Chromium process, isolated contexts, navigation timeouts/retries and graceful asynchronous shutdown.
- `models.py` defines immutable source, advertisement and notification batch records. All supplied timestamps must include a timezone and are normalized to UTC. Unknown publication times and budgets are represented by `None`.
- `interfaces.py` defines the asynchronous collector and advertisement repository protocols. Collectors yield normalized advertisements incrementally. Repository identity is the combination of source platform, source name and external ID, with a global content hash preventing equivalent listings across sources. The application coordinates writes and owns collection scheduling and buffering.
- `telegram_collector.py` uses Telethon's async client for configured peers, catches up from per-peer message checkpoints, handles new-message events, and can submit normalized messages to a caller-provided bounded `asyncio.Queue`. Session files default to the ignored `data/` directory. Live authentication requires an already-authorized local Telethon session.
- `fl_collector.py` reads the public RSS listing feed shown by FL.ru's projects page at `https://www.fl.ru/rss/all.xml`. It bypasses proxy settings, verifies TLS against certifi's CA bundle, and uses local fixture tests plus a direct live feed check.
- `kwork_collector.py` and `youdo_collector.py` report the source as unavailable. Kwork's terms prohibit automated collection. YouDo has no identified public task feed/API and its robots.txt excludes `/jobs`.
- `logging_config.py` configures standard-library console logging.
- `database.py` manages asynchronous SQLite connections, WAL initialization and foreign key enforcement. Callers control transaction commits.
- `__main__.py` provides a synchronous CLI around an asynchronous initialization routine. Initialization creates the local database and exits.
- `tests/` contains isolated pytest tests using temporary databases and configuration files.

Use the browser manager as an async context manager; contexts remain independent and can host pages concurrently:

```python
from freelance_monitor.browser_manager import BrowserConfig, BrowserManager

async with BrowserManager(BrowserConfig(headless=True)) as browser:
    async with browser.context() as context:
        page = await context.new_page()
        await browser.goto(page, "https://example.com")
```

The application targets Python 3.12 on Windows and future Ubuntu ARM64. The foundation makes no network requests during startup. See `PLAN.md` for subsequent phases.
