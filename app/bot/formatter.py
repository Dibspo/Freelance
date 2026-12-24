"""Russian advertisement and batch message formatting."""

from html import escape

from ..models import Advertisement


def format_advertisement(ad: Advertisement, position: int, total: int) -> str:
    parts = [f"<b>{escape(ad.title)}</b>", escape(ad.description),
             f"Источник: {escape(ad.source_name)}"]
    if ad.published_at:
        parts.append(f"Опубликовано: {ad.published_at:%d.%m.%Y %H:%M UTC}")
    if ad.budget is not None:
        parts.append(f"Бюджет: {escape(str(ad.budget))} {escape(ad.currency or '')}".rstrip())
    parts.extend([f'<a href="{escape(ad.original_url, quote=True)}">Открыть объявление</a>',
                  f"Объявление {position} из {total}"])
    return "\n\n".join(part for part in parts if part)


def format_batch(count: int, sources: int, interval_seconds: int) -> str:
    if interval_seconds % 3600 == 0:
        value, forms = interval_seconds // 3600, ("час", "часа", "часов")
    elif interval_seconds % 60 == 0:
        value, forms = interval_seconds // 60, ("минута", "минуты", "минут")
    else:
        value, forms = interval_seconds, ("секунда", "секунды", "секунд")
    def plural(number: int, one: str, few: str, many: str) -> str:
        last_two = number % 100
        if 11 <= last_two <= 14:
            return many
        return {1: one}.get(number % 10, few if 2 <= number % 10 <= 4 else many)

    return (f"🔔 За {value} {plural(value, *forms)} было собрано {count} "
            f"{plural(count, 'объявление', 'объявления', 'объявлений')} из {sources} "
            f"{plural(sources, 'источник', 'источника', 'источников')}.")
