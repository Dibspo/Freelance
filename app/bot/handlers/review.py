"""Authorized, persistent advertisement review callbacks."""

from uuid import UUID

from aiogram import Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from ...database.review import ReviewRepository
from ...models import ReviewStatus
from ..formatter import format_advertisement
from ..cleanup import retire_message
from ..keyboards import menu_keyboard, review_keyboard


async def display(repository: ReviewRepository, query: CallbackQuery, batch_id: str | None, item) -> None:
    position, ad = item
    total = await repository.review_size(query.from_user.id, batch_id)
    sent = await query.message.answer(
        format_advertisement(ad, position, total),
        reply_markup=review_keyboard(str(ad.id)), parse_mode="HTML",
    )
    await repository.bind_message(
        query.from_user.id, str(ad.id), query.message.chat.id, sent.message_id,
    )


async def open_review(
    repository: ReviewRepository, query: CallbackQuery, batch_id: str | None,
) -> str | None:
    """Open a review while the caller holds the shared interaction lock."""
    user = query.from_user.id
    item = await repository.start_or_resume(user, batch_id)
    session = await repository.get_session(user)
    if item is None:
        if session:
            return "Сначала завершите текущий просмотр объявлений."
        if batch_id is None:
            return "Нет непросмотренных объявлений"
        return "Нет объявлений, ожидающих просмотра."
    if session["message_id"] is not None:
        # A stored ID can outlive a card deleted by the reviewer.
        position, ad = item
        total = await repository.review_size(user, batch_id)
        try:
            await query.bot.edit_message_text(
                chat_id=user, message_id=session["message_id"],
                text=format_advertisement(ad, position, total),
                reply_markup=review_keyboard(str(ad.id)), parse_mode="HTML",
            )
        except TelegramBadRequest as exc:
            if "message to edit not found" not in exc.message.lower():
                return "Просмотр уже открыт"
        except TelegramNetworkError:
            return "Не удалось проверить карточку. Попробуйте ещё раз."
        else:
            return "Просмотр уже открыт"
    await display(repository, query, batch_id, item)
    return None


def create_review_router(repository: ReviewRepository, authorized_user_ids: tuple[int, ...]) -> Router:
    router = Router(name="advertisement-review")

    @router.message(CommandStart())
    async def start(message: Message) -> None:
        if message.from_user is None or message.from_user.id not in authorized_user_ids:
            await message.answer("У вас нет доступа к этому боту.")
            return
        await message.answer(
            "Привет! Я буду присылать объявления для просмотра. "
            "Выберите «Посмотреть» в уведомлении, чтобы начать.",
            reply_markup=menu_keyboard() if message.chat.type == ChatType.PRIVATE else None,
        )

    async def allowed(query: CallbackQuery) -> bool:
        if query.from_user.id in authorized_user_ids:
            return True
        await query.answer("Нет доступа", show_alert=True)
        return False

    @router.callback_query(lambda q: q.data and q.data.startswith(("batch:", "review:")))
    async def action(query: CallbackQuery) -> None:
        if not await allowed(query):
            return
        try:
            kind, choice, raw_id = query.data.split(":")
            identifier = str(UUID(raw_id))
        except (ValueError, AttributeError):
            await query.answer("Некорректная кнопка", show_alert=True)
            return
        if not isinstance(query.message, Message) or query.message.chat.id != query.from_user.id:
            await query.answer("Кнопка устарела")
            return
        async with repository.interactions:
            if kind == "batch":
                toast = await batch_action(query, choice, identifier)
            else:
                toast = await review_action(query, choice, identifier)
        await query.answer(toast)

    async def batch_action(query: CallbackQuery, choice: str, batch_id: str) -> str | None:
        user = query.from_user.id
        mid = query.message.message_id
        if not await repository.delivery_matches(batch_id, user, user, mid):
            return "Кнопка устарела"
        if choice == "hide":
            await repository.dismiss(batch_id, user)
            await retire_message(query.bot, user, mid)
            return None
        if choice != "view":
            return "Неизвестное действие"
        return await open_review(repository, query, batch_id)

    async def review_action(query: CallbackQuery, choice: str, ad_id: str) -> str | None:
        user = query.from_user.id
        mid = query.message.message_id
        session = await repository.get_session(user)
        if (not session or session["advertisement_id"] != ad_id
                or session["chat_id"] != user or session["message_id"] != mid
                or choice not in {"yes", "no", "finish"}):
            return "Кнопка устарела"
        if choice == "finish":
            if await repository.finish(user, ad_id):
                await retire_message(query.bot, user, mid)
            return None
        status = ReviewStatus.INTERESTED if choice == "yes" else ReviewStatus.NOT_INTERESTED
        changed = await repository.update_review(user, ad_id, status)
        await retire_message(query.bot, user, mid, delete=changed and choice == "no")
        batch_id = session["batch_id"]
        item = await repository.advance(user, batch_id, ad_id)
        if item:
            await display(repository, query, batch_id, item)
        return "Сохранено" if changed else "Объявление уже обработано"

    return router
