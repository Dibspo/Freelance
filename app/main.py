"""Local initialization entry point."""

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher

from app.config import Settings
from app.database.connection import initialize_database
from app.logging_config import configure_logging
from app.database.review import ReviewRepository
from app.bot.handlers.review import create_review_router
from app.services.notifications import notification_loop

logger = logging.getLogger(__name__)


async def initialize(settings: Settings) -> None:
    await initialize_database(settings.database_path)
    logger.info("Local database initialized")


async def run_bot(settings: Settings) -> None:
    if settings.telegram_bot_token is None:
        raise RuntimeError("FM_TELEGRAM_BOT_TOKEN is required to run the bot")
    if not settings.notifications.authorized_user_ids:
        raise RuntimeError("FM_NOTIFICATIONS__AUTHORIZED_USER_IDS must contain at least one Telegram user ID")
    await initialize_database(settings.database_path)
    bot = Bot(settings.telegram_bot_token.get_secret_value())
    dispatcher = Dispatcher()
    repository = ReviewRepository(settings.database_path)
    dispatcher.include_router(create_review_router(repository, settings.notifications.authorized_user_ids))
    notifier = asyncio.create_task(notification_loop(repository, bot, settings.notifications))
    try:
        await dispatcher.start_polling(bot)
    finally:
        notifier.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await notifier
        await bot.session.close()


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    if settings.telegram_bot_token is None:
        asyncio.run(initialize(settings))
    else:
        asyncio.run(run_bot(settings))


if __name__ == "__main__":
    main()
