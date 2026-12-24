"""Apply administration settings to collectors and notification scheduling."""

import asyncio
import logging
from collections.abc import Callable

from aiogram import Bot

from ..collectors.base import Collector
from ..collectors.telegram import TelegramCollector
from ..config import Settings
from ..database.review import ReviewRepository
from ..errors import SourceUnavailableError
from ..models import Advertisement
from .admin import AdminService, AdminSnapshot
from .notifications import send_pending_batches
from .scheduler import collect_once

logger = logging.getLogger(__name__)


async def wait_for_interval(
    admin: AdminService,
    interval: Callable[[AdminSnapshot], int],
    active: Callable[[AdminSnapshot], bool] = lambda _: True,
) -> None:
    """Recalculate the next run from the same clock when settings change."""
    loop = asyncio.get_running_loop()
    started = loop.time()
    while active(snapshot := admin.snapshot):
        delay = started + interval(snapshot) - loop.time()
        if delay <= 0:
            return
        try:
            async with asyncio.timeout(delay):
                await admin.wait_for_change(snapshot)
        except TimeoutError:
            return


async def run_platform(
    admin: AdminService, platform: str, collector: Collector,
    queue: asyncio.Queue[Advertisement | None],
) -> None:
    """Keep a single worker per platform and finish any request already in flight."""
    def enabled(snapshot: AdminSnapshot) -> bool:
        return snapshot.platforms[platform]

    while True:
        snapshot = admin.snapshot
        if not enabled(snapshot):
            await admin.wait_for_change(snapshot)
            continue
        await collect_once(collector, queue, lambda: enabled(admin.snapshot))
        await wait_for_interval(admin, lambda state: state.intervals[platform], enabled)


async def run_notifications(
    admin: AdminService, repository: ReviewRepository, bot: Bot, settings: Settings,
) -> None:
    config = settings.notifications
    while True:
        try:
            await send_pending_batches(
                repository, bot, config.authorized_user_ids,
                admin.snapshot.notification_interval, config.batch_size,
            )
        except Exception as exc:
            logger.error("Notification scheduler failed (%s)", type(exc).__name__)
        await wait_for_interval(admin, lambda state: state.notification_interval)


class TelegramRuntime:
    """Own one Telethon session for collection and administrative validation."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._collector: TelegramCollector | None = None
        self._lock = asyncio.Lock()

    def _create(self, peers: tuple[str, ...]) -> TelegramCollector:
        if not self._settings.telegram_session_path.is_file():
            raise SourceUnavailableError("The configured Telegram session file is missing")
        return TelegramCollector.from_settings(
            self._settings.model_copy(update={"telegram_sources": peers})
        )

    async def validate(self, peer: str) -> int:
        async with asyncio.timeout(12):
            async with self._lock:
                collector = self._collector or self._create((peer,))
                return await collector.validate_source(peer)

    @staticmethod
    def _peers(snapshot: AdminSnapshot) -> tuple[str, ...]:
        if not snapshot.platforms["telegram"]:
            return ()
        return tuple(source.peer for source in snapshot.telegram_sources if source.enabled)

    async def run(
        self, admin: AdminService, queue: asyncio.Queue[Advertisement | None],
    ) -> None:
        while True:
            snapshot = admin.snapshot
            peers = self._peers(snapshot)
            if not peers:
                await admin.wait_for_change(snapshot)
                continue
            try:
                await self._run_stream(admin, peers, queue)
            except Exception as exc:
                logger.warning("Telegram collection unavailable (%s)", type(exc).__name__)
            await wait_for_interval(
                admin, lambda state: state.intervals["telegram"],
                lambda state: self._peers(state) == peers,
            )

    async def _run_stream(
        self, admin: AdminService, peers: tuple[str, ...],
        queue: asyncio.Queue[Advertisement | None],
    ) -> None:
        async def watch_sources() -> None:
            while self._peers(snapshot := admin.snapshot) == peers:
                await admin.wait_for_change(snapshot)

        async with self._lock:
            if self._peers(admin.snapshot) != peers:
                return
            self._collector = self._create(peers)
            worker = asyncio.create_task(collect_once(
                self._collector, queue, lambda: self._peers(admin.snapshot) == peers,
            ))
        watcher = asyncio.create_task(watch_sources())
        try:
            await asyncio.wait((worker, watcher), return_when=asyncio.FIRST_COMPLETED)
        finally:
            watcher.cancel()
            async with self._lock:
                worker.cancel()
                await asyncio.gather(watcher, worker, return_exceptions=True)
                self._collector = None
