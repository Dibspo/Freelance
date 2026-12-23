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

The project uses `pyproject.toml` and `uv.lock` for dependencies. Playwright browser binaries will be installed when browser collectors are introduced.

## Configuration

Copy `.env.example` to `.env` if no local configuration exists. The application works with defaults. Existing unrelated dotenv entries are ignored. Environment variables override dotenv values.

- `FM_DATABASE_PATH` defaults to `data/freelance_monitor.sqlite3`.
- `FM_LOG_LEVEL` defaults to `INFO`.
- `FM_TELEGRAM_API_ID`, `FM_TELEGRAM_API_HASH`, and `FM_TELEGRAM_BOT_TOKEN` are optional during foundation initialization.
- `FM_TELEGRAM_SESSION_PATH` defaults to `data/telegram.session`.

Paths are relative to the working directory. Keep credentials, runtime databases, logs and Telegram session files local.

## Architecture

- `src/freelance_monitor/config.py` loads typed settings.
- `logging_config.py` configures standard-library console logging.
- `database.py` manages asynchronous SQLite connections, WAL initialization and foreign key enforcement. Callers control transaction commits.
- `__main__.py` provides a synchronous CLI around an asynchronous initialization routine. Initialization creates the local database and exits.
- `tests/` contains isolated pytest tests using temporary databases and configuration files.

The application targets Python 3.12 on Windows and future Ubuntu ARM64. The foundation makes no network requests during startup. See `PLAN.md` for subsequent phases.
