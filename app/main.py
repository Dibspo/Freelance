"""Local initialization entry point."""

import asyncio
import contextlib
import logging
import re
from urllib.parse import quote

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError

from app.bot.handlers.review import create_review_router
from app.config import Settings
from app.database.connection import initialize_database
from app.database.review import ReviewRepository
from app.logging_config import configure_logging
from app.services.notifications import notification_loop

logger = logging.getLogger(__name__)


class BotStartupError(RuntimeError):
    """A startup failure that can be reported without a traceback."""


async def initialize(settings: Settings) -> None:
    await initialize_database(settings.database_path)
    logger.info("Local database initialized")


def create_proxy_session(proxy_address: str) -> AiohttpSession:
    try:
        from aiohttp_socks import ProxyConnectionError, ProxyError, ProxyTimeoutError

        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", proxy_address):
            if not proxy_address.lower().startswith("socks5://"):
                raise ValueError("Only SOCKS5 proxy URLs are supported")
            session = AiohttpSession(proxy=proxy_address)
        else:
            fields = re.fullmatch(
                r"(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9._-]+):([0-9]{1,5}):([^:]+):(.+)",
                proxy_address,
            )
            if fields is None or not 1 <= int(fields[2]) <= 65535:
                raise ValueError("Invalid proxy address")
            host, port, login, password = fields.groups()
            credentials = f"{quote(login, safe='')}:{quote(password, safe='')}"
            session = AiohttpSession(proxy=f"socks5://{credentials}@{host}:{port}")
    except ValueError:
        raise BotStartupError(
            "Invalid FM_TELEGRAM_BOT_PROXY. Use HOST:PORT:LOGIN:PASSWORD or a proxy URL."
        ) from None
    except (ImportError, RuntimeError):
        raise BotStartupError(
            "Proxy support is unavailable. Run start.bat to install the dependencies."
        ) from None

    @session.middleware()
    async def handle_proxy_error(make_request, bot, method):
        try:
            return await make_request(bot, method)
        except (ProxyConnectionError, ProxyError, ProxyTimeoutError, TelegramNetworkError):
            raise TelegramNetworkError(method, "Telegram proxy request failed.") from None

    return session


async def connect_bot(bot: Bot, *, via_proxy: bool = False) -> None:
    retry_delays = (2, 5)
    attempts = len(retry_delays) + 1
    destination = "api.telegram.org:443"
    if via_proxy:
        destination += " through the configured proxy"
    for attempt in range(1, attempts + 1):
        try:
            async with asyncio.timeout(10):
                await bot.me()
            return
        except TelegramUnauthorizedError:
            raise BotStartupError(
                "Telegram rejected the bot token. Check FM_TELEGRAM_BOT_TOKEN in .env."
            ) from None
        except (TelegramNetworkError, TimeoutError):
            if attempt == attempts:
                hint = (
                    "Check FM_TELEGRAM_BOT_PROXY and the proxy's access to Telegram."
                    if via_proxy else "Check network access to the Telegram Bot API."
                )
                raise BotStartupError(
                    f"Cannot reach {destination} after {attempts} attempts. {hint}"
                ) from None
            delay = retry_delays[attempt - 1]
            logger.warning(
                "Cannot connect to %s (attempt %d/%d). "
                "Retrying in %d seconds.",
                destination, attempt, attempts, delay,
            )
            await asyncio.sleep(delay)


async def run_bot(settings: Settings) -> None:
    if settings.telegram_bot_token is None:
        raise RuntimeError("FM_TELEGRAM_BOT_TOKEN is required to run the bot")
    if not settings.notifications.authorized_user_ids:
        raise RuntimeError("FM_NOTIFICATIONS__AUTHORIZED_USER_IDS must contain at least one Telegram user ID")
    await initialize_database(settings.database_path)
    session = None
    if settings.telegram_bot_proxy is not None:
        session = create_proxy_session(
            settings.telegram_bot_proxy.get_secret_value(),
        )
        logger.info("Telegram Bot API will use the configured proxy.")
    bot = Bot(settings.telegram_bot_token.get_secret_value(), session=session)
    try:
        await connect_bot(bot, via_proxy=session is not None)
        dispatcher = Dispatcher()
        repository = ReviewRepository(settings.database_path)
        dispatcher.include_router(
            create_review_router(repository, settings.notifications.authorized_user_ids)
        )
        notifier = asyncio.create_task(notification_loop(repository, bot, settings.notifications))
        try:
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            notifier.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await notifier
    finally:
        await bot.session.close()


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    if settings.telegram_bot_token is None:
        asyncio.run(initialize(settings))
    else:
        try:
            asyncio.run(run_bot(settings))
        except BotStartupError as error:
            logger.error("%s", error)
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
