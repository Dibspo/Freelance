"""Russian inline keyboards for advertisement review."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def batch_keyboard(batch_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Посмотреть", callback_data=f"batch:view:{batch_id}"),
        InlineKeyboardButton(text="Скрыть", callback_data=f"batch:hide:{batch_id}"),
    ]])


def review_keyboard(ad_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Интересно", callback_data=f"review:yes:{ad_id}"),
        InlineKeyboardButton(text="Не интересно", callback_data=f"review:no:{ad_id}"),
    ]])


def confirm_keyboard(ad_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Подтвердить", callback_data=f"review:confirm:{ad_id}"),
        InlineKeyboardButton(text="Отмена", callback_data=f"review:cancel:{ad_id}"),
    ]])
