"""Compact, session-scoped callback keyboards."""

from aiogram.types import DisabledButton, InlineKeyboardButton, InlineKeyboardMarkup

Route = tuple[str | int | bool, ...]
Button = tuple[str, Route]
Rows = list[list[Button]]


def button(label: str, *route: str | int | bool) -> Button:
    return label, route


def back(*route: str | int | bool) -> list[Button]:
    return [button("◀ Назад", *route)]


def pager(previous: Route | None, following: Route | None) -> list[Button]:
    row = []
    if previous:
        row.append(button("◀ Предыдущее", *previous))
    if following:
        row.append(button("Следующее ▶", *following))
    return row


def keyboard(rows: Rows, nonce: str) -> tuple[InlineKeyboardMarkup, list[Route]]:
    actions: list[Route] = []
    buttons: list[list[InlineKeyboardButton]] = []
    for row in rows:
        if not row:
            continue
        current_row = []
        for label, route in row:
            if route[0] == "empty_ads":
                current_row.append(
                    InlineKeyboardButton(text=label, style="danger", disabled=DisabledButton())
                )
                continue
            style = {
                "review_pending": "success",
                "clear_prompt": "danger",
                "clear_ads": "danger",
            }.get(route[0])
            current_row.append(
                InlineKeyboardButton(
                    text=label, callback_data=f"adm:{nonce}:{len(actions)}",
                    style=style,
                )
            )
            actions.append(route)
        buttons.append(current_row)
    return InlineKeyboardMarkup(inline_keyboard=buttons), actions
