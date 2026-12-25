"""Best-effort cleanup of known bot messages."""

import logging

from aiogram import Bot

logger = logging.getLogger(__name__)


async def retire_message(bot: Bot, chat: int, mid: int, *, delete: bool = True) -> None:
    if delete:
        try:
            if await bot.delete_message(chat_id=chat, message_id=mid):
                return
        except Exception as exc:
            logger.warning("Message deletion failed (%s)", type(exc).__name__)
    try:
        await bot.edit_message_reply_markup(chat_id=chat, message_id=mid, reply_markup=None)
    except Exception as exc:
        logger.warning("Keyboard removal failed (%s)", type(exc).__name__)
