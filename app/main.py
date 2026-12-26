"""Local initialization and bot lifecycle."""

import asyncio
import contextlib
import logging
import re
from urllib.parse import quote

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.utils.token import TokenValidationError
from pydantic import ValidationError
from pydantic_settings import SettingsError

from app.bot.admin import create_admin_router
from app.bot.handlers.review import create_review_router
from app.config import Settings, application_timezone
from app.database.connection import initialize_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.collectors.fl import FlCollector
from app.collectors.kwork import KworkCollector
from app.collectors.youdo import YouDoCollector
from app.browser.manager import BrowserConfig, BrowserManager
from app.models import Advertisement, Source
from app.processing.filter import ProcessingConfig, process_advertisements
from app.logging_config import configure_logging
from app.services.admin import AdminService
from app.services.runtime import TelegramRuntime, run_notifications, run_platform
from app.services.scheduler import ProcessingQueue, process_queue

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
        raise BotStartupError("FM_TELEGRAM_BOT_TOKEN is required to run the bot")
    if not settings.notifications.authorized_user_ids:
        raise BotStartupError("FM_NOTIFICATIONS__AUTHORIZED_USER_IDS must contain at least one Telegram user ID")
    await run_application(settings)


def make_processor(admin: AdminService, repository: SQLiteAdvertisementRepository):
    """Read the current SQLite-backed settings for each queued advertisement."""
    async def process_one(advertisement: Advertisement):
        current = admin.snapshot
        source = Source(platform=advertisement.source_platform, name=advertisement.source_name)
        processing_config = ProcessingConfig(
            include_keywords=current.include_keywords,
            exclude_keywords=current.exclude_keywords,
            max_age_days=current.max_age_days,
            minimum_budget=current.minimum_budget,
        )

        async def one_record():
            yield {
                "external_id": advertisement.external_id,
                "title": advertisement.title,
                "description": advertisement.description,
                "original_url": advertisement.original_url,
                "budget": advertisement.budget,
                "currency": advertisement.currency,
                "published_at": advertisement.published_at,
            }

        async for accepted in process_advertisements(
            one_record(), source, processing_config, repository=repository,
            collected_at=advertisement.collected_at,
        ):
            yield accepted

    return process_one


async def run_application(settings: Settings) -> None:
    await initialize_database(settings.database_path)
    telegram = TelegramRuntime(settings)
    admin = AdminService(settings, telegram.validate, timezone=application_timezone(settings.timezone))
    await admin.load()
    queue: ProcessingQueue = asyncio.Queue(
        maxsize=settings.collection.queue_capacity
    )
    repository = SQLiteAdvertisementRepository(settings.database_path)
    browser = None
    if settings.browser.enabled:
        browser = BrowserManager(
            BrowserConfig(
                headless=settings.browser.headless,
                max_contexts=settings.browser.concurrency,
            )
        )
        try:
            await browser.start()
        except Exception:
            logger.exception("Browser initialization failed")
            raise

    session = None
    async with contextlib.AsyncExitStack() as resources:
        if browser is not None:
            resources.push_async_callback(browser.close)
        if settings.telegram_bot_proxy is not None:
            session = create_proxy_session(settings.telegram_bot_proxy.get_secret_value())
            resources.push_async_callback(session.close)
            logger.info("Telegram Bot API will use the configured SOCKS5 proxy.")
        try:
            bot = Bot(settings.telegram_bot_token.get_secret_value(), session=session)
        except TokenValidationError:
            raise BotStartupError("Invalid FM_TELEGRAM_BOT_TOKEN format.") from None
        if session is None:
            resources.push_async_callback(bot.session.close)
        await connect_bot(bot, via_proxy=session is not None)
        dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
        review_repository = ReviewRepository(settings.database_path)
        authorized_users = settings.notifications.authorized_user_ids
        dispatcher.include_router(create_admin_router(admin, authorized_users))
        dispatcher.include_router(
            create_review_router(review_repository, authorized_users)
        )

        kwork = KworkCollector(cookie=settings.kwork_cookie)
        resources.push_async_callback(kwork.aclose)
        processor_task = asyncio.create_task(
            process_queue(
                queue, repository, make_processor(admin, repository),
                settings.collection.processing_workers,
            )
        )
        collector_tasks = [
            asyncio.create_task(
                run_platform(admin, platform, collector, queue),
                name=f"collector:{platform}",
            )
            for platform, collector in (
                ("fl_ru", FlCollector()), ("kwork", kwork), ("youdo", YouDoCollector())
            )
        ]
        collector_tasks.append(asyncio.create_task(telegram.run(admin, queue), name="collector:telegram"))
        notifier = asyncio.create_task(
            run_notifications(admin, review_repository, bot, settings), name="notifications"
        )
        try:
            await dispatcher.start_polling(bot, close_bot_session=False)
        finally:
            notifier.cancel()
            for task in collector_tasks:
                task.cancel()
            await asyncio.gather(*collector_tasks, return_exceptions=True)
            processor_stopped = False
            try:
                await asyncio.wait_for(queue.join(), timeout=30)
            except TimeoutError:
                logger.error("Processing queue did not drain within 30 seconds")
                processor_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await processor_task
                processor_stopped = True
            if not processor_stopped:
                for _ in range(settings.collection.processing_workers):
                    await queue.put(None)
                await processor_task
            with contextlib.suppress(asyncio.CancelledError):
                await notifier


def main() -> None:
    try:
        settings = Settings()
    except ValidationError as exc:
        fields = (".".join(map(str, error["loc"])) for error in exc.errors(include_input=False))
        logger.error("Invalid configuration fields: %s", ", ".join(fields))
        raise SystemExit(1) from None
    except SettingsError:
        logger.error("Cannot parse configuration. Check JSON lists in .env and environment variables.")
        raise SystemExit(1) from None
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
