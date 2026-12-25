"""Editable application configuration and validation for the administration bot."""

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from decimal import Decimal
from types import MappingProxyType
from uuid import UUID

from ..config import Settings
from ..database.admin import AdminRepository, AdvertisementStatistics, TelegramPeer
from ..database.review import ReviewRepository
from ..models import Advertisement, ReviewStatus
from ..processing.normalizer import normalize_text

PLATFORMS = ("telegram", "kwork", "fl_ru", "youdo")
KEYWORD_FIELDS = {"include": "include_keywords", "exclude": "exclude_keywords"}
UNAVAILABLE_PLATFORMS = {
    "youdo": "Сбор YouDo недоступен: нет разрешённой публичной ленты.",
}
PERIOD_DAYS = {"day": 1, "week": 7, "month": 30, "all": None}
MAX_INTERVAL = 7 * 86400
MAX_AGE_DAYS = 3650
MAX_BUDGET = Decimal(1_000_000_000)
MAX_KEYWORD_LENGTH = 100
MAX_KEYWORDS = 1000
MAX_TELEGRAM_PEERS = 100


class AdminValidationError(ValueError):
    """Validation failure with text safe to show in the bot."""


@dataclass(frozen=True, slots=True)
class AdminSnapshot:
    platforms: Mapping[str, bool]
    intervals: Mapping[str, int]
    telegram_sources: tuple[TelegramPeer, ...]
    include_keywords: tuple[str, ...]
    exclude_keywords: tuple[str, ...]
    notification_interval: int
    max_age_days: int | None
    minimum_budget: Decimal | None


def _peer_key(peer: str) -> str:
    value = peer.strip()
    link = re.fullmatch(r"https?://(?:t\.me|telegram\.me)/([A-Za-z0-9_]{1,32})/?", value, re.I)
    if link:
        value = "@" + link[1]
    if re.fullmatch(r"-?[0-9]{1,19}", value):
        number = int(value)
        if -(2**63) <= number < 0:
            return str(number)
    elif re.fullmatch(r"@?[A-Za-z][A-Za-z0-9_]{0,31}", value):
        return "@" + value.lstrip("@").lower()
    raise AdminValidationError("Укажите имя канала или чата в формате @username либо его ID.")


def _normalize_keywords(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(filter(None, (normalize_text(value).casefold() for value in values))))


def _positive_integer(value: object, maximum: int, field: str) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise AdminValidationError(f"{field}: укажите целое число от 1 до {maximum}.")
    return value


class AdminService:
    def __init__(
        self,
        settings: Settings,
        validate_telegram: Callable[[str], Awaitable[int]],
        *,
        timezone: tzinfo = UTC,
    ) -> None:
        self.timezone = timezone
        self._settings = settings
        self._validate_telegram = validate_telegram
        self._repository = AdminRepository(settings.database_path)
        self.reviews = ReviewRepository(settings.database_path)
        self._lock = asyncio.Lock()
        self._telegram_lock = asyncio.Lock()
        self._condition = asyncio.Condition()
        self._snapshot: AdminSnapshot | None = None

    @property
    def snapshot(self) -> AdminSnapshot:
        if self._snapshot is None:
            raise RuntimeError("Administration settings were not initialized")
        return self._snapshot

    async def load(self) -> None:
        """Seed once from environment settings, then load the database configuration."""
        async with self._lock:
            settings = self._settings
            budget = settings.processing.minimum_budget
            defaults = {
                **{f"enabled_{key}": getattr(settings.sources, key)
                   and key not in UNAVAILABLE_PLATFORMS for key in PLATFORMS},
                **{f"interval_{key}": settings.collection.interval_seconds for key in PLATFORMS},
                "include_keywords": _normalize_keywords(settings.processing.include_keywords),
                "exclude_keywords": _normalize_keywords(settings.processing.exclude_keywords),
                "notification_interval": settings.notifications.interval_seconds,
                "max_age_days": settings.processing.max_age_days,
                "minimum_budget": None if budget is None else str(budget),
            }
            peers = {}
            for peer in settings.telegram_sources:
                try:
                    peers.setdefault(_peer_key(peer), peer.strip())
                except AdminValidationError:
                    continue
            await self._repository.seed(defaults, peers)
            await self._refresh()

    async def _refresh(self) -> None:
        async with self._condition:
            settings, peers = await self._repository.load()
            budget = settings["minimum_budget"]
            snapshot = AdminSnapshot(
                platforms=MappingProxyType({key: settings[f"enabled_{key}"] for key in PLATFORMS}),
                intervals=MappingProxyType({key: settings[f"interval_{key}"] for key in PLATFORMS}),
                telegram_sources=peers,
                include_keywords=tuple(settings["include_keywords"]),
                exclude_keywords=tuple(settings["exclude_keywords"]),
                notification_interval=settings["notification_interval"],
                max_age_days=settings["max_age_days"],
                minimum_budget=None if budget is None else Decimal(budget),
            )
            if self._snapshot != snapshot:
                self._snapshot = snapshot
                self._condition.notify_all()

    async def wait_for_change(self, snapshot: AdminSnapshot) -> AdminSnapshot:
        async with self._condition:
            await self._condition.wait_for(lambda: self._snapshot is not snapshot)
            return self.snapshot

    @staticmethod
    def _platform(platform: str) -> None:
        if platform not in PLATFORMS:
            raise AdminValidationError("Неизвестная площадка.")

    async def _accessible_peer(self, peer: str) -> int:
        try:
            peer_id = await self._validate_telegram(peer)
        except AdminValidationError:
            raise
        except Exception:
            raise AdminValidationError(
                "Аккаунт Telegram не смог открыть этот источник. Проверьте доступ и сессию."
            ) from None
        if type(peer_id) is not int or not -(2**63) <= peer_id < 0:
            raise AdminValidationError("Этот идентификатор не соответствует каналу или чату.")
        return peer_id

    @staticmethod
    @asynccontextmanager
    async def _validation_budget():
        try:
            async with asyncio.timeout(15):
                yield
        except TimeoutError:
            raise AdminValidationError("Проверка Telegram заняла слишком много времени. Повторите позже.") from None

    async def set_platform(self, platform: str, enabled: bool) -> None:
        self._platform(platform)
        if type(enabled) is not bool:
            raise AdminValidationError("Недопустимый статус площадки.")
        if enabled and platform in UNAVAILABLE_PLATFORMS:
            raise AdminValidationError(UNAVAILABLE_PLATFORMS[platform])
        lock = self._telegram_lock if platform == "telegram" else self._lock
        async with lock:
            if self.snapshot.platforms[platform] == enabled:
                return
            if platform == "telegram" and enabled:
                async with self._validation_budget():
                    for source in self.snapshot.telegram_sources:
                        if not source.enabled:
                            continue
                        try:
                            await self._accessible_peer(source.peer)
                        except AdminValidationError:
                            continue
                        break
                    else:
                        raise AdminValidationError(
                            "Для запуска Telegram добавьте или включите хотя бы один доступный канал или чат."
                        )
            await self._repository.update_setting(f"enabled_{platform}", lambda _: enabled)
            await self._refresh()

    async def set_interval(self, platform: str, seconds: int) -> None:
        self._platform(platform)
        seconds = _positive_integer(seconds, MAX_INTERVAL, "Интервал сбора в секундах")
        await self._set_value(f"interval_{platform}", seconds)

    async def _set_value(self, key: str, value: str | int | None) -> None:
        async with self._lock:
            await self._repository.update_setting(key, lambda _: value)
            await self._refresh()

    def _get_peer(self, source_id: int) -> TelegramPeer:
        for source in self.snapshot.telegram_sources:
            if source.id == source_id:
                return source
        raise AdminValidationError("Источник уже удалён или не существует.")

    async def _ensure_unique_peer(
        self, peer_id: int, *, ignore_id: int | None = None
    ) -> None:
        # Sources imported from the environment may have no resolved Telegram ID yet.
        for source in self.snapshot.telegram_sources:
            if source.id == ignore_id:
                continue
            other_id = source.peer_id
            if other_id is None:
                try:
                    other_id = await self._accessible_peer(source.peer)
                except AdminValidationError:
                    continue
            if peer_id == other_id:
                raise AdminValidationError("Этот канал или чат уже добавлен.")

    async def add_telegram_peer(self, peer: str) -> TelegramPeer:
        key = _peer_key(peer)
        async with self._telegram_lock:
            sources = self.snapshot.telegram_sources
            if any(_peer_key(source.peer) == key for source in sources):
                raise AdminValidationError("Этот канал или чат уже добавлен.")
            if len(sources) >= MAX_TELEGRAM_PEERS:
                raise AdminValidationError(f"Можно добавить не более {MAX_TELEGRAM_PEERS} источников.")
            async with self._validation_budget():
                peer_id = await self._accessible_peer(key)
                await self._ensure_unique_peer(peer_id)
            source = await self._repository.add_peer(key, key, peer_id)
            if source is None:
                raise AdminValidationError("Этот канал или чат уже добавлен.")
            await self._refresh()
            return source

    async def set_telegram_peer_enabled(self, source_id: int, enabled: bool) -> None:
        if type(source_id) is not int or source_id <= 0 or type(enabled) is not bool:
            raise AdminValidationError("Недопустимый источник или статус.")
        async with self._telegram_lock:
            source = self._get_peer(source_id)
            if source.enabled == enabled:
                return
            peer_id = None
            if enabled:
                async with self._validation_budget():
                    peer_id = await self._accessible_peer(source.peer)
                    await self._ensure_unique_peer(peer_id, ignore_id=source_id)
            if not await self._repository.set_peer_enabled(source_id, enabled, peer_id):
                raise AdminValidationError("Не удалось изменить источник. Обновите список.")
            await self._refresh()

    async def remove_telegram_peer(self, source_id: int) -> bool:
        if type(source_id) is not int or source_id <= 0:
            raise AdminValidationError("Недопустимый источник.")
        async with self._telegram_lock:
            removed = await self._repository.remove_peer(source_id)
            await self._refresh()
            return removed

    async def add_keywords(self, kind: str, values: Iterable[str]) -> int:
        field = KEYWORD_FIELDS.get(kind)
        if field is None:
            raise AdminValidationError("Неизвестный список слов.")
        cleaned = _normalize_keywords(values)
        if not cleaned or any(len(value) > MAX_KEYWORD_LENGTH for value in cleaned):
            raise AdminValidationError(f"Введите слова длиной от 1 до {MAX_KEYWORD_LENGTH} символов.")
        added = 0

        def append(current: list[str]) -> list[str]:
            nonlocal added
            result = list(dict.fromkeys((*current, *cleaned)))
            if len(result) > MAX_KEYWORDS:
                raise AdminValidationError(f"В одном списке может быть не более {MAX_KEYWORDS} слов.")
            added = len(result) - len(current)
            return result

        async with self._lock:
            await self._repository.update_setting(field, append)
            await self._refresh()
        return added

    async def remove_keyword(self, kind: str, keyword: str) -> bool:
        field = KEYWORD_FIELDS.get(kind)
        if field is None:
            raise AdminValidationError("Неизвестный список слов.")
        key = normalize_text(keyword).casefold()
        removed = False

        def discard(current: list[str]) -> list[str]:
            nonlocal removed
            removed = key in current
            return [value for value in current if value != key]

        async with self._lock:
            await self._repository.update_setting(field, discard)
            await self._refresh()
        return removed

    async def set_setting(self, key: str, value: int | str | Decimal | None) -> None:
        if key == "notification_interval":
            value = _positive_integer(value, MAX_INTERVAL, "Интервал уведомлений в секундах")
        elif key == "max_age_days":
            if value is not None:
                value = _positive_integer(value, MAX_AGE_DAYS, "Возраст в днях")
        elif key == "minimum_budget":
            if value is not None:
                raw = str(value).strip().replace(",", ".")
                if not re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?", raw) or Decimal(raw) > MAX_BUDGET:
                    raise AdminValidationError("Введите бюджет от 0 до 1 000 000 000 с точностью до сотых.")
                value = str(Decimal(raw))
        else:
            raise AdminValidationError("Неизвестная настройка.")
        await self._set_value(key, value)

    async def stats(self, period: str, *, now: datetime | None = None) -> AdvertisementStatistics:
        if period not in PERIOD_DAYS:
            raise AdminValidationError("Неизвестный период статистики.")
        now = (now or datetime.now(UTC)).astimezone(UTC)
        days = PERIOD_DAYS[period]
        since = None if days is None else now.astimezone(self.timezone) - timedelta(days=days)
        return await self._repository.stats(None if since is None else since.astimezone(UTC), now)

    async def ad_page(
        self, status: ReviewStatus, offset: int
    ) -> tuple[Advertisement | None, int, int]:
        if not isinstance(status, ReviewStatus) or type(offset) is not int or offset < 0:
            raise AdminValidationError("Недопустимая страница объявлений.")
        return await self._repository.ad_page(status, offset)

    async def change_status(
        self, ad_id: UUID | str, expected_status: ReviewStatus, new_status: ReviewStatus
    ) -> bool:
        try:
            identifier = UUID(str(ad_id))
        except ValueError:
            raise AdminValidationError("Недопустимый идентификатор объявления.") from None
        if not isinstance(expected_status, ReviewStatus) or not isinstance(new_status, ReviewStatus):
            raise AdminValidationError("Недопустимый статус объявления.")
        async with self.reviews.interactions:
            return await self._repository.change_status(identifier, expected_status, new_status)

    async def clear_ads(self, revision: int) -> list[tuple[int, int]] | None:
        return await self.reviews.clear_ads(revision)
