from datetime import UTC, datetime
from types import SimpleNamespace

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import EditMessageText
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.bot.formatter import format_advertisement, format_batch
from app.bot.handlers.review import create_review_router
from app.database.admin import AdminRepository
from app.database.connection import initialize_database, open_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.models import Advertisement, ReviewStatus
from app.services.notifications import send_pending_batches


def ad(n: int) -> Advertisement:
    return Advertisement(external_id=f"{n}", source_platform="fl", source_name="FL.ru",
                         title=f"Задача {n}", description="Описание", original_url=f"https://x.test/{n}",
                         published_at=datetime(2026, 1, 1, tzinfo=UTC), content_hash=f"hash-{n}")


@pytest.mark.asyncio
async def test_batch_membership_and_review_progress_survive_restart(tmp_path):
    path = tmp_path / "db.sqlite3"
    await initialize_database(path)
    ads = SQLiteAdvertisementRepository(path)
    review = ReviewRepository(path)
    first, second = ad(1), ad(2)
    assert await ads.add(first)
    assert await ads.add(second)
    batch_id, members = await review.create_batch(10, (77,))
    assert {item.id for item in members} == {first.id, second.id}
    assert await review.create_batch(10, (77,)) is None
    current = (await review.start_or_resume(77, batch_id))[1]
    other = second if current.id == first.id else first
    assert await review.update_review(77, str(current.id), ReviewStatus.INTERESTED)
    next_item = await review.advance(77, batch_id, str(current.id))
    assert next_item[1] == other
    restarted = ReviewRepository(path)
    assert (await restarted.start_or_resume(77, batch_id))[1] == other
    assert not await restarted.update_review(77, str(current.id), ReviewStatus.INTERESTED)


def test_russian_formatters_include_required_fields():
    message = format_advertisement(ad(1), 2, 5)
    assert all(text in message for text in ("Задача 1", "Описание", "FL.ru", "01.01.2026", "https://x.test/1", "2 из 5"))
    assert format_batch(4, 2, 900) == "🔔 За 15 минут было собрано 4 объявления из 2 источника."


@pytest.mark.asyncio
async def test_unauthorized_callback_is_rejected():
    router = create_review_router(MagicMock(), (77,))
    handler = router.callback_query.handlers[0].callback
    query = MagicMock(from_user=MagicMock(id=99))
    query.answer = AsyncMock()
    await handler(query)
    query.answer.assert_awaited_once_with("Нет доступа", show_alert=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("user_id", "expected"),
    [
        (77, "Привет! Я буду присылать объявления для просмотра. Выберите «Посмотреть» в уведомлении, чтобы начать."),
        (99, "У вас нет доступа к этому боту."),
    ],
)
async def test_start_command_answers_authorized_and_unauthorized_users(user_id, expected):
    router = create_review_router(MagicMock(), (77,))
    handler = router.message.handlers[0].callback
    message = MagicMock(from_user=MagicMock(id=user_id), chat=SimpleNamespace(type="private"))
    message.answer = AsyncMock()

    await handler(message)

    if user_id == 99:
        message.answer.assert_awaited_once_with(expected)
        return
    message.answer.assert_awaited_once()
    assert message.answer.await_args.args == (expected,)
    markup = message.answer.await_args.kwargs["reply_markup"]
    assert isinstance(markup, ReplyKeyboardMarkup)
    assert markup.keyboard == [[KeyboardButton(text="Меню")]]
    assert markup.resize_keyboard is True
    assert markup.is_persistent is True
    assert markup.one_time_keyboard is False



async def review_fixture(tmp_path):
    path = tmp_path / "reviews.sqlite3"
    await initialize_database(path)
    ads = SQLiteAdvertisementRepository(path)
    review = ReviewRepository(path)
    for n in range(3):
        assert await ads.add(ad(n))
    batch, items = await review.create_batch(3, (77,))
    await review.finish_delivery(batch, 77, 77, 10)
    bot = AsyncMock()
    message = MagicMock(spec=Message, chat=SimpleNamespace(id=77))
    message.answer = AsyncMock(side_effect=[SimpleNamespace(message_id=i) for i in range(11, 20)])

    async def click(data, mid):
        message.message_id = mid
        query = SimpleNamespace(
            bot=bot, from_user=SimpleNamespace(id=77), message=message, data=data, answer=AsyncMock(),
        )
        # Recreate the router and repository to exercise restart recovery.
        router = create_review_router(ReviewRepository(path), (77,))
        await router.callback_query.handlers[0].callback(query)

    return ads, review, batch, items, bot, message, click


@pytest.mark.asyncio
async def test_deleted_card_is_replaced_without_advancing_review(tmp_path):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    await click(f"batch:view:{batch}", 10)
    bot.edit_message_text.side_effect = TelegramBadRequest(
        EditMessageText(text="fixture"), "Bad Request: message to edit not found",
    )
    await click(f"batch:view:{batch}", 10)
    assert message.answer.await_count == 2
    assert (await review.get_session(77))["message_id"] == 12
    await click(f"review:yes:{items[0].id}", 11)
    assert (await ads.get(items[0].id)).review_status == ReviewStatus.PENDING


@pytest.mark.asyncio
@pytest.mark.parametrize("position", [0, 1, 2])
async def test_finish_and_resume_with_expired_buttons(tmp_path, position):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    view = f"batch:view:{batch}"
    await click(view, 10)
    await click(view, 10)
    assert message.answer.await_count == 1
    assert message.answer.await_args.kwargs["reply_markup"].inline_keyboard[1][0].text == "Завершить просмотр"
    for index in range(position):
        choice = "yes" if index == 0 else "no"
        data = f"review:{choice}:{items[index].id}"
        await click(data, 11 + index)
        await click(data, 11 + index)
        if index == 0:
            bot.delete_message.assert_not_called()
            bot.edit_message_reply_markup.assert_awaited_once_with(
                chat_id=77, message_id=11, reply_markup=None,
            )
        else:
            bot.delete_message.assert_awaited_once_with(chat_id=77, message_id=12)
    mid = 11 + position
    finish = f"review:finish:{items[position].id}"
    await click(finish, mid)
    await click(finish, mid)
    assert await review.get_session(77) is None
    assert message.answer.await_count == position + 1
    bot.delete_message.assert_awaited_with(chat_id=77, message_id=mid)
    await click(view, 10)
    await click(finish, mid)
    assert (await review.get_session(77))["message_id"] == mid + 1
    for i, item in enumerate(items):
        expected = ReviewStatus.PENDING
        if i < position:
            expected = ReviewStatus.INTERESTED if i == 0 else ReviewStatus.NOT_INTERESTED
        assert (await ads.get(item.id)).review_status == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("refused", [True, False])
async def test_dismiss_once_and_preserve_pending(tmp_path, refused):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    if refused:
        bot.delete_message.side_effect = RuntimeError()
    for _ in range(2):
        await click(f"batch:hide:{batch}", 10)
    await click(f"batch:view:{batch}", 10)
    bot.delete_message.assert_awaited_once_with(chat_id=77, message_id=10)
    assert bot.edit_message_reply_markup.await_count == int(refused)
    message.answer.assert_not_awaited()
    assert await review.get_batch(batch) == items
    assert not await review.delivery_matches(batch, 77, 77, 10)
    await send_pending_batches(review, bot, (77,), 60)
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_regular_review_advances_when_admin_changed_the_active_ad(tmp_path):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    await click(f"batch:view:{batch}", 10)
    assert await AdminRepository(review.path).change_status(
        items[0].id, ReviewStatus.PENDING, ReviewStatus.NOT_INTERESTED,
    )
    await click(f"review:yes:{items[0].id}", 11)
    assert (await ads.get(items[0].id)).review_status == ReviewStatus.NOT_INTERESTED
    assert (await review.get_session(77))["advertisement_id"] == str(items[1].id)
    bot.edit_message_reply_markup.assert_awaited_once()
    assert message.answer.await_count == 2


@pytest.mark.asyncio
async def test_clear_after_restart_does_not_target_saved_message(tmp_path):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    await click(f"batch:view:{batch}", 10)
    assert await review.update_review(77, str(items[0].id), ReviewStatus.INTERESTED)
    admin = AdminRepository(review.path)
    # Simulate a restart between saving the decision and advancing to the next card.
    assert await admin.change_status(items[0].id, ReviewStatus.INTERESTED, ReviewStatus.PENDING)
    stats = await admin.stats(None, datetime.now(UTC))
    assert await ReviewRepository(review.path).clear_ads(stats.revision) == [(77, 10)]


@pytest.mark.asyncio
async def test_rejection_survives_both_telegram_failures(tmp_path):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    await click(f"batch:view:{batch}", 10)
    bot.delete_message.side_effect = RuntimeError()
    bot.edit_message_reply_markup.side_effect = RuntimeError()
    await click(f"review:no:{items[0].id}", 11)
    assert (await ads.get(items[0].id)).review_status == ReviewStatus.NOT_INTERESTED
    assert (await review.get_session(77))["message_id"] == 12
    bot.edit_message_reply_markup.assert_awaited_once()
    assert message.answer.await_count == 2


@pytest.mark.asyncio
async def test_pending_snapshot_survives_restart_and_cleanup(tmp_path):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    assert await review.start_or_resume(77, None) == (1, items[0])
    assert await review.start_or_resume(88, None) == (1, items[0])
    later = ad(10)
    assert await ads.add(later)
    admin = AdminRepository(review.path)
    assert await admin.change_status(items[1].id, ReviewStatus.PENDING, ReviewStatus.INTERESTED)
    restart = ReviewRepository(review.path)
    assert await restart.review_size(77, None) == 3
    assert await restart.start_or_resume(77, None) == (1, items[0])
    assert await restart.update_review(77, str(items[0].id), ReviewStatus.INTERESTED)
    assert await restart.advance(77, None, str(items[0].id)) == (3, items[2])
    assert await restart.start_or_resume(88, None) == (3, items[2])
    assert await restart.update_review(77, str(items[2].id), ReviewStatus.NOT_INTERESTED)
    assert await restart.advance(77, None, str(items[2].id)) is None
    assert await restart.review_size(77, None) == 0
    assert await restart.start_or_resume(77, None) == (1, later)
    _, members = await restart.create_batch(10, (77,))
    assert members == (later,)
    stats = await admin.stats(None, datetime.now(UTC))
    await restart.clear_ads(stats.revision)
    for user in (77, 88):
        assert await restart.get_session(user) is None
        assert await restart.review_size(user, None) == 0


@pytest.mark.asyncio
async def test_migration_seven_preserves_active_batch(tmp_path):
    ads, review, batch, items, bot, message, click = await review_fixture(tmp_path)
    await click(f"batch:view:{batch}", 10)
    async with open_database(review.path) as db:
        await db.execute("DROP TABLE pending_review_ads")
        await db.execute("DELETE FROM schema_migrations WHERE version=7")
        await db.commit()
    await initialize_database(review.path)
    session = await review.get_session(77)
    assert session["batch_id"] == batch and session["message_id"] == 11
    assert await review.start_or_resume(77, None) is None
    await click(f"review:yes:{items[0].id}", 11)
    assert (await review.get_session(77))["advertisement_id"] == str(items[1].id)
