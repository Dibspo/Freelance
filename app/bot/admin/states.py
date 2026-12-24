"""FSM input descriptions and standalone value validation."""

import re
from dataclasses import dataclass
from decimal import Decimal

from aiogram.fsm.state import State, StatesGroup

from .keyboards import Route


class AdminForm(StatesGroup):
    value = State()


@dataclass(frozen=True)
class SettingField:
    title: str
    examples: str
    presets: tuple[tuple[str, int], ...]
    clearable: bool = False


INTERVAL_FIELD = SettingField(
    "📡 Интервал парсинга",
    "Введите интервал, например 30 с, 5 мин, 2 ч или 1 день.",
    (("30 с", 30), ("1 мин", 60), ("5 мин", 300), ("15 мин", 900), ("1 ч", 3600)),
)
SETTINGS = {
    "notification_interval": SettingField(
        "⏱ Интервал уведомлений",
        "Введите интервал, например 30 с, 15 мин, 2 ч или 1 день.",
        (("5 мин", 300), ("15 мин", 900), ("30 мин", 1800), ("1 ч", 3600), ("1 день", 86400)),
    ),
    "max_age_days": SettingField(
        "📅 Возраст объявлений",
        "Введите максимальный возраст в днях, например 7 дней.",
        (("1 день", 1), ("3 дня", 3), ("7 дней", 7), ("30 дней", 30)),
        True,
    ),
    "minimum_budget": SettingField(
        "💰 Минимальный бюджет",
        "Введите сумму, например 1500 или 1500,50.",
        (("500", 500), ("1 000", 1000), ("5 000", 5000), ("10 000", 10000)),
        True,
    ),
}

_UNITS = {
    **dict.fromkeys(("с", "сек", "секунда", "секунды", "секунд", "s"), 1),
    **dict.fromkeys(("м", "мин", "минута", "минуты", "минут", "m"), 60),
    **dict.fromkeys(("ч", "час", "часа", "часов", "h"), 3600),
    **dict.fromkeys(("д", "день", "дня", "дней", "сутки", "суток", "d"), 86400),
}


def parse_setting(field: str, raw: str) -> int | Decimal:
    value = raw.strip().casefold()
    if field == "minimum_budget":
        if not re.fullmatch(r"[0-9]{1,10}(?:[.,][0-9]{1,2})?", value):
            raise ValueError("Введите сумму с точностью до двух знаков после запятой.")
        return Decimal(value.replace(",", "."))
    match = re.fullmatch(r"([0-9]{1,7})\s*([а-яёa-z]*)", value)
    if match is None:
        raise ValueError("Введите целое положительное число и единицу времени.")
    amount, unit = match.groups()
    if field == "max_age_days":
        if unit and _UNITS.get(unit) != 86400:
            raise ValueError("Укажите возраст в днях.")
        return int(amount)
    factor = _UNITS.get(unit or "с")
    if factor is None:
        raise ValueError("Используйте секунды, минуты, часы или дни.")
    return int(amount) * factor


def input_description(kind: str, key: str, origin: str = "platform") -> tuple[str, str, Route]:
    if kind == "keyword":
        title = "Ключевые слова" if key == "include" else "Стоп-слова"
        return title, "Введите одно или несколько слов. Пишите каждое с новой строки.", ("words", key)
    if kind == "telegram":
        return (
            "📡 Добавить источник Telegram",
            "Введите @имя или числовой ID канала или чата. У аккаунта коллектора уже должен быть доступ.",
            ("peers", 0),
        )
    if kind == "interval":
        return INTERVAL_FIELD.title, INTERVAL_FIELD.examples, ("interval_edit", key, origin)
    field = SETTINGS[key]
    return field.title, field.examples, ("setting_edit", key)
