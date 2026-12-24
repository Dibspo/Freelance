"""Authorized, persistent advertisement review callbacks."""

from uuid import UUID

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from ...database.review import ReviewRepository
from ...models import ReviewStatus
from ..formatter import format_advertisement
from ..keyboards import batch_keyboard, confirm_keyboard, review_keyboard


def create_review_router(repository: ReviewRepository, authorized_user_ids: tuple[int, ...]) -> Router:
    router = Router(name="advertisement-review")

    @router.message(CommandStart())
    async def start(message: Message) -> None:
        if message.from_user.id not in authorized_user_ids:
            await message.answer("У вас нет доступа к этому боту.")
            return
        await message.answer(
            "Привет! Я буду присылать объявления для просмотра. "
            "Выберите «Посмотреть» в уведомлении, чтобы начать."
        )

    async def allowed(query: CallbackQuery) -> bool:
        if query.from_user.id in authorized_user_ids:
            return True
        await query.answer("Нет доступа", show_alert=True)
        return False

    async def show_next(query: CallbackQuery, batch_id: str, ad_id: str) -> None:
        next_item = await repository.advance(query.from_user.id, batch_id, ad_id)
        if next_item is None:
            await query.message.answer("Все объявления в этой подборке обработаны.")
            return
        position, ad = next_item
        total = len(await repository.get_batch(batch_id))
        await query.message.answer(format_advertisement(ad, position, total),
                                   reply_markup=review_keyboard(str(ad.id)), parse_mode="HTML")

    @router.callback_query(lambda q: q.data and q.data.startswith("batch:"))
    async def batch_action(query: CallbackQuery) -> None:
        if not await allowed(query):
            return
        try:
            action, batch_id = query.data.split(":")[1:]
            UUID(batch_id)
        except (ValueError, AttributeError):
            await query.answer("Некорректная кнопка", show_alert=True)
            return
        if action == "hide":
            await query.message.edit_reply_markup(reply_markup=None)
            await query.answer("Подборка скрыта")
            return
        if action != "view":
            await query.answer("Неизвестное действие", show_alert=True)
            return
        item = await repository.start_or_resume(query.from_user.id, batch_id)
        await query.answer()
        if item is None:
            active = await repository.get_session(query.from_user.id)
            text = ("Сначала завершите текущий просмотр объявлений." if active
                    else "В этой подборке нет объявлений, ожидающих просмотра.")
            await query.message.answer(text)
            return
        position, ad = item
        items = await repository.get_batch(batch_id)
        await query.message.answer(format_advertisement(ad, position, len(items)),
                                   reply_markup=review_keyboard(str(ad.id)), parse_mode="HTML")

    @router.callback_query(lambda q: q.data and q.data.startswith("review:"))
    async def review_action(query: CallbackQuery) -> None:
        if not await allowed(query):
            return
        try:
            _, action, raw_id = query.data.split(":")
            ad_id = str(UUID(raw_id))
        except (ValueError, AttributeError):
            await query.answer("Некорректная кнопка", show_alert=True)
            return
        if action == "no":
            await query.message.edit_reply_markup(reply_markup=confirm_keyboard(ad_id))
            await query.answer()
            return
        if action == "cancel":
            await query.message.edit_reply_markup(reply_markup=review_keyboard(ad_id))
            await query.answer("Действие отменено")
            return
        status = ReviewStatus.INTERESTED if action in {"yes", "confirm"} else None
        if action == "confirm":
            status = ReviewStatus.NOT_INTERESTED
        if status is None:
            await query.answer("Неизвестное действие", show_alert=True)
            return
        session = await repository.get_session(query.from_user.id)
        if not session or session["advertisement_id"] != ad_id:
            await query.answer("Эта кнопка уже неактуальна", show_alert=True)
            return
        changed = await repository.update_review(query.from_user.id, ad_id, status)
        batch_id = session["batch_id"]
        if not changed:
            await query.answer("Объявление уже обработано", show_alert=True)
            current = await repository.get_session(query.from_user.id)
            if current and current["advertisement_id"] == ad_id and current["batch_id"] == batch_id:
                try:
                    await query.message.edit_reply_markup(reply_markup=None)
                except Exception:
                    pass
                await show_next(query, batch_id, ad_id)
            return
        try:
            if status == ReviewStatus.INTERESTED:
                await query.message.edit_reply_markup(reply_markup=None)
            else:
                await query.message.delete()
        except Exception:
            # DB state is authoritative; still advance the persistent session.
            pass
        await show_next(query, batch_id, ad_id)
        await query.answer("Сохранено")

    return router
