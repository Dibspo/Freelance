# Freelance Monitor progress

## Current objective
Integrated asynchronous application lifecycle for collectors, bounded advertisement processing, SQLite, notifications, browser resources, and Aiogram bot.

## Latest checkpoint
- Updated Telethon settings to accept `TG_API_ID` and `TG_API_HASH`; the existing `FM_` spellings remain accepted.
- Set the default Telethon session path to the project-root `telegram_session.session`. The provided file exists and session extensions are ignored by Git.
- Verified the local `.env` loads both Telethon credentials and the bot token without printing their values.
- Telegram collection is currently disabled in local settings and no `FM_TELEGRAM_SOURCES` list is configured. Live collection is pending source names and explicit enablement.

## Completed tasks
- Added schema migration 4 for notification batches, unique batch membership, per-user delivery state, and persistent review sessions.
- Added Russian batch/ad formatting and inline keyboards for Посмотреть/Скрыть, Интересно/Не интересно, and confirmation/cancel.
- Added authorized-user checks, callback UUID validation, idempotent status transitions, one active review per user, and recovery from persisted sessions.
- Added periodic batch delivery with configurable interval and batch size. Delivery is tracked per authorized user and pending deliveries are retried.
- Connected bot polling and notification loop to the application entry point when a bot token is configured.
- Added an authorized `/start` handler with a Russian welcome message.
- Documented `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS`.
- Added `requirements.txt` with runtime, build, and test dependencies matching `pyproject.toml`; documented pip installation.
- Added `start.bat` for one-click Windows environment setup and startup, and documented first-run Telegram configuration.
- Made authorized Telegram IDs accept a single value, comma-separated values, or a JSON list; made dependency installation quiet in `start.bat`.
- Added optional `FM_TELEGRAM_BOT_PROXY` for SOCKS5 only. One Aiogram session handles initial connection, polling and notifications. Startup retries temporary network errors and reports an actionable message after three attempts.
- Added `HOST:PORT:LOGIN:PASSWORD` SOCKS5 proxy addresses. SOCKS5 URLs remain supported.
- Added enabled-source, browser, keyword, age, minimum-budget, and processing-worker configuration.
- Added independent collector cycles, bounded queue processing, notification recovery, and coordinated shutdown.

## Tasks in progress
None.

## Pending tasks
1. Configure Telegram bot and account credentials plus any proxy on a network that can reach Telegram.
2. Configure authorized reviewer IDs and source selection before live operation.

## Architectural decisions
- Batch memberships are immutable and each advertisement can appear in at most one notification batch.
- Review state and the current user's position are persisted in SQLite; database state is authoritative if Telegram edits/deletes fail.
- A user can have one active review session. Opening another batch does not replace an unfinished session.
- Source failures are caught inside independent collector loops. Each source completes a pass before its next interval begins.
- Browser startup is opt-in because the currently enabled FL RSS collector uses no browser. Browser contexts honor the configured concurrency cap.

## Verification and known issues
- Full suite: 74 passed in 2.69 seconds.
- After startup configuration fixes: full suite 77 passed in 2.43 seconds; config tests 17 passed.
- After startup retry and proxy changes: 83 tests passed in 2.71 seconds; `uv lock --check` passed. SOCKS5 configuration was verified with mocks.
- After making SOCKS5 the only supported proxy: 86 tests passed in 2.63 seconds.
- After adding `/start`: 88 tests passed in 2.60 seconds.
- After lifecycle integration, source scheduling, bounded processing and minimum-budget filtering: 89 tests passed in 2.52 seconds.
- After adding `TG_API_ID`/`TG_API_HASH` aliases and matching the existing session filename: 25 focused configuration and Telegram collector tests passed. The actual `.env` loaded both account credentials and the bot token, and the session file was found. Tests requiring pytest temporary directories are blocked by Windows `PermissionError` under the current sandbox, so the complete suite could not be rerun.
- A direct HTTPS probe to `api.telegram.org:443` from Windows timed out. Live bot polling and Telethon collection remain unverified. The current `.env` has credentials and the session file, but Telegram collection is disabled and no source list is configured.
- Tests cover batch creation/no-empty batches, restart recovery, duplicate status update prevention, authorization rejection, Russian formatting, confirmation and cancellation keyboards, and interested status persistence/button removal.
- No real Bot API delivery or authenticated Telethon connection was attempted during the latest configuration check.
- Telegram cannot provide exactly-once guarantees for a send whose response is lost after the message was accepted. Pending deliveries are retried, so this rare ambiguous failure can produce a duplicate notification.

## Exact next step
Add accessible channel/chat usernames or IDs to `FM_TELEGRAM_SOURCES`, set `FM_SOURCES__TELEGRAM=true`, then run on a network that can reach Telegram. Kwork and YouDo currently return unavailable due documented access restrictions.
