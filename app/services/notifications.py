"""Persistent periodic notification batches sent to authorized reviewers."""

import asyncio

from aiogram import Bot

from ..bot.formatter import format_batch
from ..bot.keyboards import batch_keyboard
from ..config import NotificationConfig
from ..database.review import ReviewRepository


async def send_pending_batches(repository: ReviewRepository, bot: Bot, user_ids: tuple[int, ...],
                               interval_seconds: int, batch_size: int = 100) -> None:
    if not user_ids:
        return
    async with repository.interactions:
        await _deliver(repository, bot, user_ids, interval_seconds, batch_size)


async def _deliver(repository, bot, user_ids, interval_seconds, batch_size):
    if not await repository.pending_deliveries():
        batch = await repository.create_batch(batch_size, user_ids)
        if batch is None:
            return
    for batch_id, user_id, count, sources in await repository.pending_deliveries():
        try:
            message = await bot.send_message(
                user_id, format_batch(count, sources, interval_seconds),
                reply_markup=batch_keyboard(batch_id),
            )
        except Exception:
            continue
        await repository.finish_delivery(batch_id, user_id, message.chat.id, message.message_id)


async def notification_loop(repository: ReviewRepository, bot: Bot, config: NotificationConfig) -> None:
    while True:
        await send_pending_batches(repository, bot, config.authorized_user_ids,
                                   config.interval_seconds, config.batch_size)
        await asyncio.sleep(config.interval_seconds)
