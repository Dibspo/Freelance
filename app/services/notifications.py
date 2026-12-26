"""Persistent periodic notification batches sent to authorized reviewers."""

import logging

from aiogram import Bot

from ..bot.formatter import format_batch
from ..bot.keyboards import batch_keyboard
from ..database.review import ReviewRepository

logger = logging.getLogger(__name__)


async def send_pending_batches(repository: ReviewRepository, bot: Bot, user_ids: tuple[int, ...],
                               interval_seconds: int, batch_size: int = 100) -> None:
    if not user_ids:
        return
    async with repository.interactions:
        await _deliver(repository, bot, user_ids, interval_seconds, batch_size)


async def _deliver(repository, bot, user_ids, interval_seconds, batch_size):
    await repository.create_batch(batch_size, user_ids)
    available = set(user_ids)
    for batch_id, user_id, count, sources in await repository.pending_deliveries():
        if user_id not in available:
            continue
        try:
            message = await bot.send_message(
                user_id, format_batch(count, sources, interval_seconds),
                reply_markup=batch_keyboard(batch_id),
            )
        except Exception as exc:
            logger.warning("Batch delivery deferred (%s)", type(exc).__name__)
            # Defer this recipient's remaining batches until the next pass.
            available.discard(user_id)
            continue
        await repository.finish_delivery(batch_id, user_id, message.chat.id, message.message_id)
