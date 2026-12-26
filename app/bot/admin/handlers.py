"""Authorized administration navigation and Aiogram FSM entry points."""

import logging
import re
from html import escape
from secrets import token_hex

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LinkPreviewOptions, Message

from ...models import ReviewStatus
from ...services.admin import AdminService, AdminValidationError
from ..cleanup import retire_message
from ..handlers.review import open_review
from ..keyboards import MENU_TEXT
from .keyboards import Route, keyboard
from .screens import Screen, input_screen, render
from .states import AdminForm, input_description, parse_setting

logger = logging.getLogger(__name__)
_CALLBACK = re.compile(r"adm:([0-9a-f]{12}):([0-9]{1,2})\Z")
_FAILURE = "Не удалось выполнить действие. Попробуйте ещё раз."
_STALE = "Кнопка устарела. Откройте актуальную панель через /admin."


async def present(
    bot: Bot,
    chat_id: int,
    state: FSMContext,
    screen: Screen,
    *,
    form: tuple[str, ...] | None = None,
) -> None:
    data = await state.get_data()
    message_id = data.get("message_id")
    nonce = token_hex(6)
    markup, actions = keyboard(screen.rows, nonce)
    options = {
        "chat_id": chat_id,
        "text": screen.text,
        "parse_mode": "HTML",
        "reply_markup": markup,
        "link_preview_options": LinkPreviewOptions(is_disabled=True),
    }
    if message_id is not None:
        try:
            await bot.edit_message_text(message_id=message_id, **options)
        except TelegramBadRequest as exc:
            if not any(fragment in exc.message.lower() for fragment in (
                "message to edit not found", "message can't be edited", "message cannot be edited",
                "message identifier is not specified", "message_id_invalid",
            )):
                raise
            message_id = None
    if message_id is None:
        message = await bot.send_message(**options)
        message_id = message.message_id
    await state.set_data(
        {"message_id": message_id, "nonce": nonce, "actions": actions, "form": form},
    )
    await state.set_state(AdminForm.value if form else None)


async def acknowledge(query: CallbackQuery, text: str | None = None, *, alert: bool = False) -> None:
    try:
        await query.answer(text, show_alert=alert)
    except TelegramBadRequest as exc:
        description = exc.message.lower()
        if not any(fragment in description for fragment in (
            "query is too old", "query id is invalid", "response timeout expired",
        )):
            raise


async def apply_callback(service: AdminService, action: Route) -> tuple[Route, str | None]:
    name, *args = action
    if name == "set_platform":
        platform, enabled = args
        await service.set_platform(platform, enabled)
        return ("platform", platform), "Состояние коллектора сохранено."
    if name == "set_peer":
        peer_id, enabled, offset = args
        await service.set_telegram_peer_enabled(peer_id, enabled)
        return ("peer", peer_id, offset), "Состояние источника сохранено."
    if name == "remove_peer":
        peer_id, offset = args
        removed = await service.remove_telegram_peer(peer_id)
        return ("peers", offset), "Источник удалён." if removed else "Источник уже удалён."
    if name == "remove_keyword":
        kind, word, offset = args
        removed = await service.remove_keyword(kind, word)
        toast = "Слово удалено." if removed else "Слово уже удалено."
        return ("word_list", kind, "remove", offset), toast
    if name == "change_status":
        ad_id, expected, target, offset = args
        changed = await service.change_status(ad_id, ReviewStatus(expected), ReviewStatus(target))
        toast = "Статус изменён." if changed else "Статус уже изменился."
        return ("ads_page", expected, offset), toast
    if name == "clear_setting":
        key = args[0]
        await service.set_setting(key, None)
        return ("settings",), "Фильтр отключён."
    if name == "set_value":
        kind, key, value, origin = args
        if kind == "interval":
            await service.set_interval(key, value)
            return ("interval_edit", key, origin), "Интервал сохранён."
        await service.set_setting(key, value)
        return ("setting_edit", key), "Настройка сохранена."
    return action, None


async def apply_input(service: AdminService, kind: str, key: str, raw: str | None) -> str:
    if raw is None or not raw.strip():
        raise AdminValidationError("Отправьте значение обычным текстом.")
    if kind == "telegram":
        await service.add_telegram_peer(raw.strip())
        return "Источник добавлен."
    if kind == "keyword":
        count = await service.add_keywords(key, raw.splitlines())
        return f"Добавлено слов: {count}." if count else "Эти слова уже есть в списке."
    try:
        value = parse_setting(key, raw)
    except ValueError as exc:
        raise AdminValidationError(str(exc)) from None
    if kind == "interval":
        await service.set_interval(key, value)
    else:
        await service.set_setting(key, value)
    return "Изменения сохранены."


def create_admin_router(service: AdminService, authorized_user_ids: tuple[int, ...]) -> Router:
    router = Router(name="administration")
    authorized = frozenset(authorized_user_ids)

    def private_admin(message: Message) -> bool:
        return (
            message.chat.type == ChatType.PRIVATE
            and message.from_user is not None
            and message.from_user.id in authorized
        )

    async def show_route(bot: Bot, chat_id: int, state: FSMContext, route: Route) -> None:
        await present(bot, chat_id, state, await render(service, route))

    async def show_note(
        message: Message, bot: Bot, state: FSMContext, route: Route, note: str,
    ) -> None:
        screen = await render(service, route)
        await present(
            bot, message.chat.id, state,
            Screen(f"{screen.text}\n\n{escape(note)}", screen.rows),
        )

    @router.message(Command("admin"))
    @router.message(F.text == MENU_TEXT)
    async def admin_command(message: Message, state: FSMContext, bot: Bot) -> None:
        if not private_admin(message):
            await message.answer("Панель доступна авторизованным пользователям в личном чате.")
            return
        try:
            await show_route(bot, message.chat.id, state, ("main",))
        except Exception as exc:
            logger.warning("Admin screen failed (%s)", type(exc).__name__)
            await message.answer(_FAILURE)

    @router.callback_query(F.data.startswith("adm:"))
    async def admin_callback(query: CallbackQuery, state: FSMContext, bot: Bot) -> None:
        if query.from_user.id not in authorized:
            await acknowledge(query, "Нет доступа.", alert=True)
            return
        message = query.message
        if not isinstance(message, Message) or message.chat.type != ChatType.PRIVATE:
            await acknowledge(query, _STALE, alert=True)
            return
        data = await state.get_data()
        match = _CALLBACK.fullmatch(query.data or "")
        if not match or data.get("message_id") != message.message_id or data.get("nonce") != match[1]:
            await acknowledge(query, _STALE, alert=True)
            return
        actions = data["actions"]
        index = int(match[2])
        if index >= len(actions):
            await acknowledge(query, _STALE, alert=True)
            return
        action = actions[index]
        slow_validation = (
            (action[0] == "set_platform" and action[1] == "telegram" and action[2])
            or (action[0] == "set_peer" and action[2])
        )
        if slow_validation:
            await acknowledge(query, "Проверяю доступ к источникам…")
        try:
            if action[0] == "review_pending":
                async with service.reviews.interactions:
                    toast = await open_review(service.reviews, query, None)
                await acknowledge(query, toast)
                return
            if action[0] == "clear_ads":
                await state.update_data(nonce=None)
                messages = await service.clear_ads(action[1])
                if messages is None:
                    await show_route(bot, message.chat.id, state, ("clear_prompt",))
                    await acknowledge(query, "Список изменился. Проверьте количество ещё раз.")
                    return
                try:
                    await acknowledge(query, "Объявления очищены.")
                    await show_route(bot, message.chat.id, state, ("ads",))
                finally:
                    for chat, mid in messages:
                        await retire_message(bot, chat, mid)
                return
            if action[0] == "input":
                _, *form = action
                await present(
                    bot, message.chat.id, state, input_screen(*form), form=tuple(form),
                )
                await acknowledge(query)
                return
            try:
                route, toast = await apply_callback(service, action)
            except AdminValidationError as exc:
                if slow_validation:
                    if action[0] == "set_peer":
                        route = ("peer", action[1], action[3])
                    else:
                        route = ("platform", "telegram")
                    await show_note(message, bot, state, route, str(exc))
                else:
                    await acknowledge(query, str(exc), alert=True)
                return
            await state.update_data(nonce=None)
            if slow_validation:
                await show_note(message, bot, state, route, f"✅ {toast}")
            else:
                await show_route(bot, message.chat.id, state, route)
        except Exception as exc:
            logger.warning("Admin callback failed (%s)", type(exc).__name__)
            if slow_validation:
                await message.answer(_FAILURE)
            else:
                await acknowledge(query, _FAILURE, alert=True)
            return
        if not slow_validation:
            await acknowledge(query, toast)

    @router.message(AdminForm.value, Command("cancel"))
    async def cancel_input(message: Message, state: FSMContext, bot: Bot) -> None:
        if not private_admin(message):
            return
        form = (await state.get_data()).get("form")
        if form:
            try:
                _, _, route = input_description(*form)
                await show_route(bot, message.chat.id, state, route)
            except Exception as exc:
                logger.warning("Admin input cancellation failed (%s)", type(exc).__name__)
                await message.answer(_FAILURE)

    @router.message(AdminForm.value, lambda msg: not (msg.text or "").startswith("/"))
    async def enter_input(message: Message, state: FSMContext, bot: Bot) -> None:
        if not private_admin(message):
            return
        form = (await state.get_data()).get("form")
        if not form:
            return
        kind, key, *_ = form
        try:
            try:
                toast = await apply_input(service, kind, key, message.text)
            except AdminValidationError as exc:
                await present(
                    bot, message.chat.id, state, input_screen(*form, error=str(exc)), form=form,
                )
                return
            _, _, route = input_description(*form)
            await state.update_data(form=None, nonce=None)
            await state.set_state(None)
            await show_note(message, bot, state, route, f"✅ {toast}")
        except Exception as exc:
            logger.warning("Admin input failed (%s)", type(exc).__name__)
            await message.answer(_FAILURE)

    return router
