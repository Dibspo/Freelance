"""Russian menu and advertisement review keyboards."""

from aiogram.types import (
    InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup,
)


MENU_TEXT = "Меню"


def menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=MENU_TEXT)]],
        resize_keyboard=True,
        is_persistent=True,
        one_time_keyboard=False,
    )


def batch_keyboard(batch_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Посмотреть", callback_data=f"batch:view:{batch_id}"),
        InlineKeyboardButton(text="Скрыть", callback_data=f"batch:hide:{batch_id}"),
    ]])


def review_keyboard(ad_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Интересно", callback_data=f"review:yes:{ad_id}"),
        InlineKeyboardButton(text="Не интересно", callback_data=f"review:no:{ad_id}"),
    ], [
        InlineKeyboardButton(text="Завершить просмотр", callback_data=f"review:finish:{ad_id}"),
    ]])
