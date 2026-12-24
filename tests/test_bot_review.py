from datetime import UTC, datetime
from uuid import UUID, uuid4
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.bot.formatter import format_advertisement, format_batch
from app.bot.handlers.review import create_review_router
from app.database.connection import initialize_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.models import Advertisement, ReviewStatus
from app.config import Settings
from app.services.admin import AdminService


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
    message = MagicMock(from_user=MagicMock(id=user_id))
    message.answer = AsyncMock()

    await handler(message)

    message.answer.assert_awaited_once_with(expected)


@pytest.mark.asyncio
async def test_not_interested_confirmation_and_cancel_restore_buttons():
    router = create_review_router(MagicMock(), (77,))
    handler = router.callback_query.handlers[1].callback
    ad_id = str(uuid4())
    message = MagicMock()
    message.edit_reply_markup = AsyncMock()
    query = MagicMock(from_user=MagicMock(id=77), message=message)
    query.data = f"review:no:{ad_id}"
    query.answer = AsyncMock()
    await handler(query)
    assert message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard[0][0].text == "Подтвердить"
    query.data = f"review:cancel:{ad_id}"
    await handler(query)
    assert message.edit_reply_markup.await_args.kwargs["reply_markup"].inline_keyboard[0][0].text == "Интересно"


@pytest.mark.asyncio
async def test_interested_callback_persists_and_removes_buttons():
    ad_id, batch_id = str(uuid4()), str(uuid4())
    item = ad(1).model_copy(update={"id": UUID(ad_id)})
    repository = MagicMock()
    repository.get_session = AsyncMock(return_value={"advertisement_id": ad_id, "batch_id": batch_id})
    repository.update_review = AsyncMock(return_value=True)
    repository.advance = AsyncMock(return_value=None)
    router = create_review_router(repository, (77,))
    handler = router.callback_query.handlers[1].callback
    message = MagicMock()
    message.edit_reply_markup = AsyncMock()
    message.answer = AsyncMock()
    query = MagicMock(from_user=MagicMock(id=77), message=message, data=f"review:yes:{ad_id}")
    query.answer = AsyncMock()
    await handler(query)
    repository.update_review.assert_awaited_once_with(77, ad_id, ReviewStatus.INTERESTED)
    message.edit_reply_markup.assert_awaited_once_with(reply_markup=None)


@pytest.mark.asyncio
async def test_regular_review_advances_when_admin_changed_the_active_ad(tmp_path):
    settings = Settings(_env_file=None, database_path=tmp_path / "reviews.sqlite3")
    await initialize_database(settings.database_path)
    ads = SQLiteAdvertisementRepository(settings.database_path)
    review = ReviewRepository(settings.database_path)
    admin = AdminService(settings, AsyncMock())
    for number in (1, 2):
        assert await ads.add(ad(number))
    batch_id, _ = await review.create_batch(2, (77,))
    _, first = await review.start_or_resume(77, batch_id)
    assert await admin.change_status(first.id, ReviewStatus.PENDING, ReviewStatus.NOT_INTERESTED)

    router = create_review_router(review, (77,))
    message = MagicMock(edit_reply_markup=AsyncMock(), answer=AsyncMock())
    query = MagicMock(
        from_user=MagicMock(id=77), message=message, data=f"review:yes:{first.id}",
        answer=AsyncMock(),
    )
    await router.callback_query.handlers[1].callback(query)

    assert (await ads.get(first.id)).review_status == ReviewStatus.NOT_INTERESTED
    assert (await review.get_session(77))["advertisement_id"] != str(first.id)
    message.edit_reply_markup.assert_awaited_once_with(reply_markup=None)
    message.answer.assert_awaited_once()
