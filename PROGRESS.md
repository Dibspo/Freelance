# Freelance Monitor progress

## Current objective
Aiogram 3 review bot and persistent notification batches implemented and fixture-verified.

## Completed tasks
- Added schema migration 4 for notification batches, unique batch membership, per-user delivery state, and persistent review sessions.
- Added Russian batch/ad formatting and inline keyboards for Посмотреть/Скрыть, Интересно/Не интересно, and confirmation/cancel.
- Added authorized-user checks, callback UUID validation, idempotent status transitions, one active review per user, and recovery from persisted sessions.
- Added periodic batch delivery with configurable interval and batch size. Delivery is tracked per authorized user and pending deliveries are retried.
- Connected bot polling and notification loop to the application entry point when a bot token is configured.
- Documented `FM_NOTIFICATIONS__AUTHORIZED_USER_IDS`.
- Added `requirements.txt` with runtime, build, and test dependencies matching `pyproject.toml`; documented pip installation.
- Added `start.bat` for one-click Windows environment setup and startup, and documented first-run Telegram configuration.
- Made authorized Telegram IDs accept a single value, comma-separated values, or a JSON list; made dependency installation quiet in `start.bat`.
- Added optional `FM_TELEGRAM_BOT_PROXY` for HTTP CONNECT or SOCKS5. One Aiogram session handles initial connection, polling and notifications. Startup retries temporary network errors and reports an actionable message after three attempts.
- Added `HOST:PORT:LOGIN:PASSWORD` proxy addresses. `FM_TELEGRAM_BOT_PROXY_TYPE` defaults to HTTP and can select SOCKS5. Existing proxy URLs remain supported.

## Tasks in progress
None.

## Pending tasks
1. Integrate the collector scheduler and shared processing queue into the application lifecycle.
2. Configure authorized reviewer IDs and a Telegram bot token in the deployment environment before live use.

## Architectural decisions
- Batch memberships are immutable and each advertisement can appear in at most one notification batch.
- Review state and the current user's position are persisted in SQLite; database state is authoritative if Telegram edits/deletes fail.
- A user can have one active review session. Opening another batch does not replace an unfinished session.

## Verification and known issues
- Full suite: 74 passed in 2.69 seconds.
- After startup configuration fixes: full suite 77 passed in 2.43 seconds; config tests 17 passed.
- After startup retry and proxy changes: 83 tests passed in 2.71 seconds; `uv lock --check` passed. The local HTTP test proxy received `CONNECT api.telegram.org:443` and its rejection was reported as a sanitized network error. SOCKS5 configuration was verified with mocks.
- After adding the credential format: 87 tests passed in 3.09 seconds. The local proxy received the expected authorization header for a password containing reserved URL characters.
- A direct HTTPS probe to `api.telegram.org:443` from Windows timed out. Live bot operation through an external proxy remains unverified until a proxy is configured.
- Tests cover batch creation/no-empty batches, restart recovery, duplicate status update prevention, authorization rejection, Russian formatting, confirmation and cancellation keyboards, and interested status persistence/button removal.
- No live Telegram token or authorized user configuration was supplied, so real Bot API delivery was not attempted.
- Telegram cannot provide exactly-once guarantees for a send whose response is lost after the message was accepted. Pending deliveries are retried, so this rare ambiguous failure can produce a duplicate notification.

## Exact next step
Wire collector scheduling and advertisement processing into `app/main.py`; then verify a configured end-to-end local run with authorized Telegram settings.
