"""Screen definitions and advertisement pagination for the admin router."""

from dataclasses import dataclass
from html import escape
from typing import TYPE_CHECKING

from ...collectors.fl import DEFAULT_FEED_URL
from ...models import ReviewStatus
from . import formatting as fmt
from .keyboards import Rows, Route, back, button, pager
from .states import INTERVAL_FIELD, SETTINGS, input_description

if TYPE_CHECKING:
    from ...services.admin import AdminService

PAGE_SIZE = 8
WORD_LABELS = {
    "include": ("🔑 Ключевые слова", "ключевых слов"),
    "exclude": ("🚫 Стоп-слова", "стоп-слов"),
}
PLATFORM_OPTIONS = {
    "telegram": "Сбор идёт по мере поступления сообщений. Интервал задаёт паузу после сбоя.",
    "fl_ru": f"Публичная RSS-лента: {DEFAULT_FEED_URL}",
    "kwork": "Первая страница общей выдачи Kwork. Действуют общие ключевые слова и фильтры.",
    "youdo": "Коллектор недоступен. Разрешённый публичный канал для сбора пока не найден.",
}


@dataclass(frozen=True)
class Screen:
    text: str
    rows: Rows


def heading(title: str, text: str = "") -> str:
    return f"<b>{escape(title)}</b>" + (f"\n\n{text}" if text else "")


def switched(enabled: bool) -> str:
    return "🟢 Включён" if enabled else "⚪ Выключен"


def page(items: tuple, offset: int) -> tuple[tuple, int, int]:
    page_count = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    position = min(max(offset, 0), page_count - 1)
    start = position * PAGE_SIZE
    return items[start:start + PAGE_SIZE], position, page_count


def paging_rows(route: Route, position: int, total: int):
    previous = (*route, position - 1) if position > 0 else None
    following = (*route, position + 1) if position + 1 < total else None
    return pager(previous, following)


def short_button_label(text: str) -> str:
    return fmt.shorten(" ".join(text.split()), 40)


def keyword_list(words: tuple[str, ...], kind: str, mode: str, offset: int) -> Screen:
    shown, position, total = page(words, offset)
    title = WORD_LABELS[kind][0]
    description = ["Нажмите на слово, которое хотите удалить."] if mode == "remove" else []
    description += [f"• {escape(fmt.shorten(word, 120))}" for word in shown]
    if not shown:
        description.append("Список пуст.")
    if total > 1:
        description.append(f"\nСтраница {position + 1} из {total}")
    rows: Rows = []
    if mode == "remove":
        rows.extend(
            [button(f"➖ {short_button_label(word)}", "keyword_confirm", kind, word, position)]
            for word in shown
        )
    rows.extend([paging_rows(("word_list", kind, mode), position, total), back("words", kind)])
    return Screen(heading(title, "\n".join(description)), rows)


def peer_list(peers, offset: int) -> Screen:
    shown, position, total = page(peers, offset)
    rows: Rows = [
        [button(f"{'🟢' if item.enabled else '⚪'} {short_button_label(item.peer)}", "peer", item.id, position)]
        for item in shown
    ]
    rows.extend([
        paging_rows(("peers",), position, total),
        [button("➕ Добавить", "input", "telegram", "")],
        back("platform", "telegram"),
    ])
    details = (
        f"Включено источников: {sum(item.enabled for item in peers)} из {len(peers)}"
        if peers else "Список источников пуст."
    )
    if total > 1:
        details += f"\nСтраница {position + 1} из {total}"
    return Screen(heading("📡 Каналы и чаты Telegram", details), rows)


def peer_screen(peers, peer_id: int, offset: int, *, confirm: bool) -> Screen:
    peer = next((item for item in peers if item.id == peer_id), None)
    if peer is None:
        return peer_list(peers, offset)
    identifier = escape(fmt.shorten(peer.peer, 120))
    if confirm:
        return Screen(
            heading("➖ Удаление источника", f"Удалить источник <b>{identifier}</b>?"),
            [
                [button("Удалить", "remove_peer", peer_id, offset)],
                back("peer", peer_id, offset),
            ],
        )
    return Screen(
        heading("📡 Источник Telegram", f"{identifier}\n{switched(peer.enabled)}"),
        [
            [
                button("Выключить" if peer.enabled else "Включить",
                       "set_peer", peer_id, not peer.enabled, offset),
                button("➖ Удалить", "peer_confirm", peer_id, offset),
            ],
            back("peers", offset),
        ],
    )


def setting_editor(key: str, *, is_interval: bool, origin: str = "platform") -> Screen:
    field = INTERVAL_FIELD if is_interval else SETTINGS[key]
    kind = "interval" if is_interval else "setting"
    presets = [button(label, "set_value", kind, key, value, origin) for label, value in field.presets]
    rows = [presets[index:index + 2] for index in range(0, len(presets), 2)]
    rows.append([button("✍ Ввести вручную", "input", kind, key, origin)])
    if field.clearable:
        rows.append([button("Отключить фильтр", "clear_setting", key)])
    if is_interval:
        rows.append(back("intervals") if origin == "intervals" else back("platform", key))
    else:
        rows.append(back("settings"))
    title = f"{field.title} · {fmt.PLATFORMS[key]}" if is_interval else field.title
    prompt = escape(field.examples)
    if is_interval and key != "fl_ru":
        prompt += f"\n\n{escape(PLATFORM_OPTIONS[key])}"
    return Screen(heading(title, prompt), rows)


def input_screen(kind: str, key: str, origin: str = "platform", *, error: str = "") -> Screen:
    title, prompt, previous = input_description(kind, key, origin)
    text = escape(prompt)
    if error:
        text += f"\n\n{escape(error)}"
    return Screen(heading(title, text), [[button("Отмена", *previous)], back(*previous)])


async def ads_screen(service: "AdminService", route: Route) -> Screen:
    name, raw_status, requested_offset, *target = route
    status = ReviewStatus(raw_status)
    ad, total, offset = await service.ad_page(status, int(requested_offset))
    if ad is None:
        return Screen(
            heading(fmt.STATUS_LABELS[status], "В этой категории нет объявлений."),
            [back("ads")],
        )
    page_route = ("ads_page", status.value, offset)
    if name != "ads_page":
        ad_id, *next_status = target
        if str(ad.id) != ad_id:
            return await ads_screen(service, page_route)
        if name == "restore_confirm":
            new_status = ReviewStatus(next_status[0])
            title = escape(fmt.shorten(ad.title, 220))
            return Screen(
                heading("🔄 Восстановление объявления", f"Восстановить объявление «{title}»?"),
                [
                    [button("Восстановить", "change_status", ad_id, status.value, new_status.value, offset)],
                    back("status_choice", status.value, offset, ad_id),
                ],
            )
        rows: Rows = []
        for option, label in fmt.STATUS_LABELS.items():
            if option == status:
                continue
            action = ("restore_confirm", status.value, offset, ad_id, option.value)
            if status != ReviewStatus.NOT_INTERESTED:
                action = ("change_status", ad_id, status.value, option.value, offset)
            rows.append([button(label, *action)])
        rows.append(back(*page_route))
        return Screen(heading("🔄 Изменить статус", "Выберите новый статус."), rows)
    return Screen(
        fmt.advertisement(ad, offset + 1, total, service.timezone),
        [
            paging_rows(("ads_page", status.value), offset, total),
            [button("🔄 Изменить статус", "status_choice", status.value, offset, str(ad.id))],
            back("ads"),
        ],
    )


async def render(service: "AdminService", route: Route) -> Screen:
    name, *args = route
    settings = service.snapshot
    if name == "main":
        all_time = await service.stats("all")
        daily = await service.stats("day")
        counts = (
            f"📡 Подключённые источники: {sum(settings.platforms.values())}/{len(fmt.PLATFORMS)}\n"
            f"📋 Непросмотренные объявления: {fmt.number(all_time.pending)}\n"
            f"⭐ Интересные объявления: {fmt.number(all_time.interested)}\n"
            f"📊 Собрано за сутки: {fmt.number(daily.total)}"
        )
        return Screen(
            heading("⚙️ Панель управления", counts),
            [
                [button("Просмотреть объявления", "review_pending")],
                [button("📡 Источники", "sources"), button("🔑 Ключевые слова", "words", "include")],
                [button("🚫 Стоп-слова", "words", "exclude"), button("📋 Объявления", "ads")],
                [button("⚙️ Настройки", "settings"), button("📊 Статистика", "stats")],
            ],
        )
    if name in {"sources", "intervals"}:
        if name == "sources":
            buttons = [
                button(f"{'🟢' if settings.platforms[key] else '⚪'} {label}", "platform", key)
                for key, label in fmt.PLATFORMS.items()
            ]
            return Screen(heading("📡 Источники"), [buttons[:2], buttons[2:], back("main")])
        buttons = [
            button(f"{label} · {fmt.duration(settings.intervals[key])}", "interval_edit", key, "intervals")
            for key, label in fmt.PLATFORMS.items()
        ]
        return Screen(heading("📡 Интервалы парсинга"), [buttons[:2], buttons[2:], back("settings")])
    if name == "platform":
        key = str(args[0])
        enabled = settings.platforms[key]
        details = (
            f"{switched(enabled)}\nИнтервал: {fmt.duration(settings.intervals[key])}\n\n"
            f"{escape(PLATFORM_OPTIONS[key])}"
        )
        rows = [[button("Выключить" if enabled else "Включить", "set_platform", key, not enabled),
                 button("⏱ Изменить интервал", "interval_edit", key)]]
        if key == "telegram":
            count = sum(item.enabled for item in settings.telegram_sources)
            details += f"\n\nВключено каналов и чатов: {count}"
            rows.insert(0, [button("📋 Каналы и чаты", "peers", 0)])
        rows.append(back("sources"))
        return Screen(heading(f"📡 {fmt.PLATFORMS[key]}", details), rows)
    if name == "peers":
        return peer_list(settings.telegram_sources, int(args[0]))
    if name in {"peer", "peer_confirm"}:
        return peer_screen(settings.telegram_sources, int(args[0]), int(args[1]), confirm=name == "peer_confirm")
    if name in {"words", "word_list"}:
        kind = str(args[0])
        words = settings.include_keywords if kind == "include" else settings.exclude_keywords
        if name == "word_list":
            return keyword_list(words, kind, str(args[1]), int(args[2]))
        title, subject = WORD_LABELS[kind]
        return Screen(
            heading(title, f"Всего {subject}: {fmt.number(len(words))}"),
            [
                [button("📋 Список", "word_list", kind, "view", 0)],
                [button("➕ Добавить", "input", "keyword", kind),
                 button("➖ Удалить", "word_list", kind, "remove", 0)],
                back("main"),
            ],
        )
    if name == "keyword_confirm":
        kind, word, offset = args
        return Screen(
            heading("➖ Удаление слова", f"Удалить «{escape(fmt.shorten(word, 120))}»?"),
            [
                [button("Удалить", "remove_keyword", kind, word, offset)],
                back("word_list", kind, "remove", offset),
            ],
        )
    if name in {"ads", "clear_prompt", "empty_ads"}:
        stats = await service.stats("all")
        if name == "clear_prompt" and stats.total:
            return Screen(
                "⚠️ Очистка объявлений\n\n"
                "Вы действительно хотите удалить все объявления?\n\n"
                f"Непросмотренные: {stats.pending}\n"
                f"Интересные: {stats.interested}\n"
                f"Неинтересные: {stats.rejected}\n\n"
                f"Всего будет удалено: {stats.total}\n\n"
                "Это действие нельзя отменить.",
                [[button("🗑 Подтвердить", "clear_ads", stats.revision), button("Отмена", "ads")]],
            )
        return Screen(
            heading("📋 Объявления", fmt.status_counts(stats)),
            [[button(label, "ads_page", status.value, 0)] for status, label in fmt.STATUS_LABELS.items()]
            + [[button("🗑 Очистить всё", "clear_prompt" if stats.total else "empty_ads")],
               back("main")],
        )
    if name in {"ads_page", "status_choice", "restore_confirm"}:
        return await ads_screen(service, route)
    if name == "settings":
        age = f"{settings.max_age_days} дн." if settings.max_age_days is not None else "без ограничения"
        budget = "отключён"
        if settings.minimum_budget is not None:
            budget = escape(str(settings.minimum_budget))
        return Screen(
            heading(
                "⚙️ Настройки",
                f"⏱ Интервал уведомлений: {fmt.duration(settings.notification_interval)}\n"
                f"📅 Максимальный возраст: {age}\n💰 Минимальный бюджет: {budget}",
            ),
            [
                [button("⏱ Интервал уведомлений", "setting_edit", "notification_interval"),
                 button("📡 Интервалы парсинга", "intervals")],
                [button("📅 Возраст объявлений", "setting_edit", "max_age_days"),
                 button("💰 Минимальный бюджет", "setting_edit", "minimum_budget")],
                back("main"),
            ],
        )
    if name in {"setting_edit", "interval_edit"}:
        origin = str(args[1]) if len(args) > 1 else "platform"
        return setting_editor(str(args[0]), is_interval=name == "interval_edit", origin=origin)
    if name == "stats":
        options = [button(label, "stats_period", key) for key, label in fmt.PERIOD_LABELS.items()]
        return Screen(heading("📊 Статистика"), [options[:2], options[2:], back("main")])
    if name == "stats_period":
        period = str(args[0])
        return Screen(fmt.statistics(await service.stats(period), period), [back("stats")])
    raise ValueError(f"Unknown administration screen: {name}")
