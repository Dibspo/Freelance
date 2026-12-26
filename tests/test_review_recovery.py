"""Offline delivery and callback recovery across process restarts."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiogram.types import Message

from app.bot.handlers.review import create_review_router
from app.database.connection import initialize_database, open_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.models import Advertisement, ReviewStatus
from app.services.notifications import send_pending_batches


async def add_ad(path, key):
    ad = Advertisement(
        external_id=key, source_platform="fl", source_name="FL.ru",
        title=key, original_url=f"https://example.test/{key}", content_hash=key,
    )
    assert await SQLiteAdvertisementRepository(path).add(ad)
    return ad


@pytest.mark.asyncio
@pytest.mark.parametrize("recipients", [(77,), (77, 88)])
async def test_failed_recipient_cannot_block_current_recipients(tmp_path, recipients):
    path = tmp_path / "monitor.sqlite3"
    await initialize_database(path)
    first = await add_ad(path, "first")

    async def send(user_id, text, reply_markup):
        if user_id == 88:
            raise TimeoutError()
        return SimpleNamespace(chat=SimpleNamespace(id=user_id), message_id=11)

    bot = AsyncMock()
    bot.send_message.side_effect = send
    await send_pending_batches(ReviewRepository(path), bot, (77, 88), 60)
    assert {call.args[0] for call in bot.send_message.await_args_list} == {77, 88}
    bot.reset_mock()
    await initialize_database(path)
    second = await add_ad(path, "second")
    review = ReviewRepository(path)
    await send_pending_batches(review, bot, recipients, 60)
    calls = bot.send_message.await_args_list
    assert all(call.args[0] in recipients for call in calls)
    delivered = [call for call in calls if call.args[0] == 77]
    assert len(delivered) == 1
    button = delivered[0].kwargs["reply_markup"].inline_keyboard[0][0]
    assert await review.get_batch(button.callback_data.split(":")[-1]) == (second,)
    if 88 in recipients:
        assert sum(call.args[0] == 88 for call in calls) == 1
        bot.reset_mock()
        bot.send_message.side_effect = None
        bot.send_message.return_value = SimpleNamespace(chat=SimpleNamespace(id=88), message_id=12)
        await send_pending_batches(review, bot, recipients, 60)
        recovered = []
        for call in bot.send_message.await_args_list:
            assert call.args[0] == 88
            button = call.kwargs["reply_markup"].inline_keyboard[0][0]
            recovered.extend(await review.get_batch(button.callback_data.split(":")[-1]))
        assert recovered == [first, second]
        assert not await review.pending_deliveries()


@pytest.mark.asyncio
async def test_retry_then_repeated_buttons_after_restart(tmp_path):
    path = tmp_path / "monitor.sqlite3"
    await initialize_database(path)
    ad = await add_ad(path, "first")
    bot = AsyncMock()
    chat = SimpleNamespace(id=77)
    bot.send_message.side_effect = [TimeoutError(), SimpleNamespace(chat=chat, message_id=10)]
    for _ in range(3):
        await initialize_database(path)
        await send_pending_batches(ReviewRepository(path), bot, (77,), 60)
    first, retry = bot.send_message.await_args_list
    assert first == retry
    message = MagicMock(spec=Message, chat=chat, message_id=10)
    message.answer = AsyncMock(return_value=SimpleNamespace(message_id=11))
    for sender in (bot.send_message, message.answer):
        button = sender.await_args.kwargs["reply_markup"].inline_keyboard[0][0]
        for _ in range(2):
            query = SimpleNamespace(
                bot=bot, from_user=chat, message=message, data=button.callback_data,
                answer=AsyncMock(),
            )
            router = create_review_router(ReviewRepository(path), (77,))
            await router.callback_query.handlers[0].callback(query)
            query.answer.assert_awaited_once()
        message.message_id = 11
    message.answer.assert_awaited_once()
    bot.edit_message_reply_markup.assert_awaited_once()
    saved = await SQLiteAdvertisementRepository(path).get(ad.id)
    assert saved.review_status == ReviewStatus.INTERESTED
    async with open_database(path) as db:
        async with db.execute("PRAGMA integrity_check") as cursor:
            assert (await cursor.fetchone())[0] == "ok"
        async with db.execute("PRAGMA foreign_key_check") as cursor:
            assert await cursor.fetchall() == []
