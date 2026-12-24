"""Russian administration presentation and safe Telegram HTML."""

from html import escape
from urllib.parse import urlsplit

from ...models import Advertisement, ReviewStatus

PLATFORMS = {"telegram": "Telegram", "kwork": "Kwork", "fl_ru": "FL.ru", "youdo": "YouDo"}
STATUS_LABELS = {
    ReviewStatus.PENDING: "⏳ Непросмотренные",
    ReviewStatus.INTERESTED: "⭐ Интересные",
    ReviewStatus.NOT_INTERESTED: "🚫 Неинтересные",
}
STATUS_NAMES = {
    ReviewStatus.PENDING: "Непросмотренное",
    ReviewStatus.INTERESTED: "Интересное",
    ReviewStatus.NOT_INTERESTED: "Неинтересное",
}
PERIOD_LABELS = {
    "day": "За сутки", "week": "За неделю", "month": "За месяц", "all": "За всё время",
}


def number(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def shorten(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit - 1] + "…"


def duration(seconds: int) -> str:
    for factor, unit in ((86400, "дн."), (3600, "ч"), (60, "мин")):
        if seconds % factor == 0:
            return f"{seconds // factor} {unit}"
    return f"{seconds} с"


def status_counts(stats) -> str:
    return (
        f"⏳ Непросмотренные: {number(stats.pending)}\n"
        f"⭐ Интересные: {number(stats.interested)}\n"
        f"🚫 Неинтересные: {number(stats.rejected)}"
    )


def statistics(stats, period: str) -> str:
    reviewed = stats.interested + stats.rejected
    share = 100 * stats.interested / reviewed if reviewed else 0
    sources = [
        f"• {escape(shorten(PLATFORMS.get(key, key), 80))} — {number(count)}"
        for key, count in sorted(stats.by_source.items())
    ]
    shown_sources = "\n".join(sources[:20]) or "Нет объявлений."
    if len(sources) > 20:
        shown_sources += f"\nЕщё источников: {len(sources) - 20}"
    return (
        f"<b>📊 Статистика {PERIOD_LABELS[period].lower()}</b>\n\n"
        f"📥 Собрано: {number(stats.total)}\n"
        f"🆕 Уникальные: {number(stats.unique)}\n"
        f"{status_counts(stats)}\n\n"
        f"По источникам:\n{shown_sources}\n\n"
        f"Доля интересных среди просмотренных: {share:.1f}%"
    )


def advertisement(ad: Advertisement, position: int, total: int, timezone) -> str:
    source = escape(shorten(ad.source_name, 120))
    published = ad.published_at.astimezone(timezone) if ad.published_at else None
    date = published.strftime("%d.%m.%Y %H:%M %Z") if published else "не указана"
    parts = [
        f"<b>📋 {escape(shorten(ad.title, 220))}</b>",
        escape(shorten(ad.description, 1000)) or "Описание отсутствует.",
        f"Источник: {source}\nДата публикации: {escape(date)}",
    ]
    if ad.budget is not None:
        amount = shorten(f"{ad.budget} {ad.currency or ''}".rstrip(), 80)
        parts.append(f"Бюджет: {escape(amount)}")
    link = ad.original_url
    try:
        parsed = urlsplit(link)
        http_link = parsed.scheme in {"http", "https"} and parsed.hostname
    except ValueError:
        http_link = False
    if http_link and len(link) <= 1500:
        parts.append(f'<a href="{escape(link, quote=True)}">Открыть объявление</a>')
    else:
        parts.append(f"Оригинал: {escape(shorten(link, 350))}")
    parts.append(
        f"Статус: {STATUS_NAMES[ad.review_status]}\n"
        f"Объявление {number(position)} из {number(total)}"
    )
    return "\n\n".join(parts)
