"""Asynchronous, checkpointed Telegram message collection through Telethon."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from telethon import TelegramClient, errors, events, utils
from telethon.tl.types import Channel

from ..config import Settings
from ..database.connection import open_database
from ..errors import SourceUnavailableError
from .base import Collector
from ..models import Advertisement, Source
from ..processing import content_digest, normalize_text

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class TelegramSourceConfig:
    """A configured peer identifier and stable source name."""

    peer: str
    name: str | None = None

    def __post_init__(self) -> None:
        if not self.peer.strip():
            raise ValueError("Telegram peer cannot be empty")
        lowered = self.peer.casefold()
        if "t.me/+" in lowered or "joinchat/" in lowered or "tg://join" in lowered:
            raise ValueError("Invite links are not accepted; configure an accessible peer")

    @property
    def source(self) -> Source:
        name = self.name or self.peer.removeprefix("@").rstrip("/")
        return Source(platform="telegram", name=name)


class TelegramCheckpointStore(Protocol):
    async def get_last_message_id(self, source: Source, peer_id: int) -> int: ...

    async def save_last_message_id(
        self, source: Source, peer_id: int, message_id: int
    ) -> None: ...


class SQLiteTelegramCheckpointStore:
    """Persist monotonically increasing message IDs per source and Telegram peer."""

    def __init__(self, database_path: Path) -> None:
        self._database_path = database_path

    async def get_last_message_id(self, source: Source, peer_id: int) -> int:
        async with open_database(self._database_path) as connection:
            async with connection.execute(
                """SELECT last_message_id FROM telegram_checkpoints
                   WHERE source_platform = ? AND source_name = ? AND peer_id = ?""",
                (source.platform, source.name, peer_id),
            ) as cursor:
                row = await cursor.fetchone()
        return int(row[0]) if row is not None else 0

    async def save_last_message_id(
        self, source: Source, peer_id: int, message_id: int
    ) -> None:
        if message_id < 0:
            raise ValueError("message_id must be nonnegative")
        async with open_database(self._database_path) as connection:
            await connection.execute(
                """INSERT INTO telegram_checkpoints
                       (source_platform, source_name, peer_id, last_message_id, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (source_platform, source_name, peer_id) DO UPDATE SET
                       last_message_id = MAX(telegram_checkpoints.last_message_id,
                                             excluded.last_message_id),
                       updated_at = excluded.updated_at""",
                (
                    source.platform,
                    source.name,
                    peer_id,
                    message_id,
                    datetime.now(UTC).isoformat(),
                ),
            )
            await connection.commit()


@dataclass(frozen=True, slots=True)
class _ResolvedSource:
    config: TelegramSourceConfig
    source: Source
    entity: Any
    peer_id: int


@dataclass(frozen=True, slots=True)
class _IncomingMessage:
    source_info: _ResolvedSource
    message: Any


class TelegramCollector(Collector):
    """Stream new and missed messages from explicitly configured Telegram peers.

    The collector never joins peers. A previously authorized Telethon session is
    required. Messages are checkpointed after the yielded advertisement has been
    accepted by the consumer, so an interrupted queue handoff can be replayed.
    """

    def __init__(
        self,
        client: TelegramClient,
        sources: Iterable[TelegramSourceConfig | str],
        checkpoint_store: TelegramCheckpointStore,
        *,
        queue_capacity: int = 100,
        reconnect_attempts: int = 3,
        reconnect_delay_seconds: float = 1.0,
        max_flood_wait_seconds: int = 3600,
        session_path: Path | None = None,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        if queue_capacity < 1:
            raise ValueError("queue_capacity must be positive")
        if reconnect_attempts < 1:
            raise ValueError("reconnect_attempts must be positive")
        if reconnect_delay_seconds < 0:
            raise ValueError("reconnect_delay_seconds must be nonnegative")
        if max_flood_wait_seconds < 0:
            raise ValueError("max_flood_wait_seconds must be nonnegative")
        configured = tuple(
            item if isinstance(item, TelegramSourceConfig) else TelegramSourceConfig(item)
            for item in sources
        )
        if not configured:
            raise SourceUnavailableError("No Telegram channels or chats are configured")
        if len({item.peer for item in configured}) != len(configured):
            raise ValueError("Telegram source peers must be unique")

        self._client = client
        self._sources = configured
        self._checkpoints = checkpoint_store
        self._queue_capacity = queue_capacity
        self._reconnect_attempts = reconnect_attempts
        self._reconnect_delay_seconds = reconnect_delay_seconds
        self._max_flood_wait_seconds = max_flood_wait_seconds
        self._session_path = session_path
        self._sleep = sleep
        self._client_lock = asyncio.Lock()
        self._active = False
        self._stop_requested = False
        self._event_queue: asyncio.Queue[_IncomingMessage] | None = None
        self._last_message_ids: dict[tuple[str, int], int] = {}
        self._sources_by_peer_id: dict[int, _ResolvedSource] = {}
        self._failed_peer_ids: set[int] = set()
        self.retry_needed = asyncio.Event()

    @classmethod
    def from_settings(cls, settings: Settings) -> "TelegramCollector":
        """Build a collector from environment-backed settings and a local session."""
        if settings.telegram_api_id is None or settings.telegram_api_hash is None:
            raise SourceUnavailableError(
                "Telegram collection needs FM_TELEGRAM_API_ID and FM_TELEGRAM_API_HASH"
            )
        if not settings.telegram_sources:
            raise SourceUnavailableError("Configure FM_TELEGRAM_SOURCES as a JSON list")

        client = TelegramClient(
            str(settings.telegram_session_path),
            int(settings.telegram_api_id),
            settings.telegram_api_hash.get_secret_value(),
            request_retries=1,
            connection_retries=1,
            retry_delay=1,
            auto_reconnect=True,
            sequential_updates=True,
            flood_sleep_threshold=0,
            catch_up=True,
        )
        sources = tuple(TelegramSourceConfig(peer) for peer in settings.telegram_sources)
        return cls(
            client,
            sources,
            SQLiteTelegramCheckpointStore(settings.database_path),
            queue_capacity=settings.collection.queue_capacity,
            session_path=settings.telegram_session_path,
        )

    @property
    def source(self) -> Source:
        """Expose a stable aggregate identity required by the Collector protocol."""
        return Source(platform="telegram", name="configured-chats")

    async def stop(self) -> None:
        """Request a clean shutdown of a running collection stream."""
        self._stop_requested = True
        if self._active and self._client.is_connected():
            await self._client.disconnect()

    async def validate_source(self, peer: str) -> int:
        """Check that the configured account can read a chat without joining it."""
        async with self._client_lock:
            temporary_connection = not self._active
            try:
                if temporary_connection:
                    await self._connect_with_retries()
                elif not self._client.is_connected():
                    raise SourceUnavailableError("Telegram is reconnecting")
                source = await self._resolve_source(TelegramSourceConfig(peer))
                async for _ in self._client.iter_messages(source.entity, limit=1):
                    break
                return source.peer_id
            finally:
                if temporary_connection and self._client.is_connected():
                    await self._client.disconnect()

    async def collect(self) -> AsyncIterator[Advertisement]:
        if self._active:
            raise RuntimeError("TelegramCollector is already running")
        self._active = True
        self._stop_requested = False
        self._last_message_ids.clear()
        self._event_queue = asyncio.Queue(maxsize=self._queue_capacity)
        handler = self._handle_event
        monitor_task: asyncio.Task[Any] | None = None
        queue_task: asyncio.Task[_IncomingMessage] | None = None
        registered = False
        self._sources_by_peer_id = {}
        self._failed_peer_ids.clear()
        self.retry_needed.clear()

        try:
            async with self._client_lock:
                await self._connect_with_retries()
            resolved_sources = await self._resolve_sources()
            if not resolved_sources:
                raise SourceUnavailableError(
                    "None of the configured Telegram sources is accessible to this account"
                )

            self._sources_by_peer_id = {info.peer_id: info for info in resolved_sources}
            self._client.add_event_handler(
                handler,
                events.NewMessage(
                    chats=[info.entity for info in resolved_sources], incoming=True
                ),
            )
            registered = True
            await self._client.catch_up()
            monitor_task = asyncio.create_task(self._client.run_until_disconnected())

            for source_info in resolved_sources:
                try:
                    async for advertisement in self._catch_up_source(source_info):
                        yield advertisement
                    self._failed_peer_ids.discard(source_info.peer_id)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self._failed_peer_ids.add(source_info.peer_id)
                    self.retry_needed.set()
                    logger.warning(
                        "Telegram source history is unavailable (%s)",
                        type(exc).__name__,
                    )

            while not self._stop_requested:
                queue_task = asyncio.create_task(self._event_queue.get())
                done, _ = await asyncio.wait(
                    (queue_task, monitor_task), return_when=asyncio.FIRST_COMPLETED
                )
                if queue_task in done:
                    incoming = queue_task.result()
                    queue_task = None
                    # Live events can have queued before the history read failed.
                    if incoming.source_info.peer_id in self._failed_peer_ids:
                        continue
                    try:
                        async for advertisement in self._process_message(incoming):
                            yield advertisement
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        self._failed_peer_ids.add(incoming.source_info.peer_id)
                        self.retry_needed.set()
                        logger.warning(
                            "Telegram message processing failed (%s)",
                            type(exc).__name__,
                        )
                else:
                    queue_task.cancel()
                    with suppress(asyncio.CancelledError):
                        await queue_task
                    queue_task = None
                    if not self._stop_requested:
                        async with self._client_lock:
                            monitor_task = await self._reconnect_after_disconnect(monitor_task)
                        for source_info in resolved_sources:
                            try:
                                async for advertisement in self._catch_up_source(
                                    source_info
                                ):
                                    yield advertisement
                                self._failed_peer_ids.discard(source_info.peer_id)
                            except asyncio.CancelledError:
                                raise
                            except Exception as exc:
                                self._failed_peer_ids.add(source_info.peer_id)
                                self.retry_needed.set()
                                logger.warning(
                                    "Telegram source recovery failed (%s)",
                                    type(exc).__name__,
                                )
        finally:
            if queue_task is not None and not queue_task.done():
                queue_task.cancel()
                with suppress(asyncio.CancelledError):
                    await queue_task
            if registered:
                self._client.remove_event_handler(handler)
            if monitor_task is not None:
                monitor_task.cancel()
                await asyncio.gather(monitor_task, return_exceptions=True)
            if self._client.is_connected():
                await self._client.disconnect()
            self._active = False
            self._event_queue = None

    async def _connect_with_retries(self) -> None:
        if self._session_path is not None:
            await asyncio.to_thread(
                self._session_path.parent.mkdir, parents=True, exist_ok=True
            )
        for attempt in range(self._reconnect_attempts):
            try:
                if not self._client.is_connected():
                    await self._client.connect()
                if not await self._client.is_user_authorized():
                    raise SourceUnavailableError(
                        "Telegram session is not authorized; authenticate it locally first"
                    )
                return
            except SourceUnavailableError:
                raise
            except Exception as exc:
                if attempt + 1 == self._reconnect_attempts:
                    raise SourceUnavailableError(
                        "Telegram connection failed after bounded retries"
                    ) from exc
                await self._sleep(self._reconnect_delay_seconds * (2**attempt))

    async def _reconnect_after_disconnect(
        self, previous_task: asyncio.Task[Any]
    ) -> asyncio.Task[Any]:
        if previous_task.cancelled():
            last_error: Exception | None = None
        else:
            last_error = previous_task.exception()
        last_error_type = type(last_error).__name__ if last_error else "disconnected"

        for attempt in range(self._reconnect_attempts):
            try:
                if self._client.is_connected():
                    await self._client.disconnect()
                await self._client.connect()
                if not await self._client.is_user_authorized():
                    raise SourceUnavailableError(
                        "Telegram session is not authorized; authenticate it locally first"
                    )
                await self._client.catch_up()
                return asyncio.create_task(self._client.run_until_disconnected())
            except asyncio.CancelledError:
                raise
            except SourceUnavailableError:
                raise
            except Exception as exc:
                last_error_type = type(exc).__name__
                if attempt + 1 < self._reconnect_attempts:
                    await self._sleep(self._reconnect_delay_seconds * (2**attempt))

        raise SourceUnavailableError(
            f"Telegram reconnection failed after bounded retries ({last_error_type})"
        ) from last_error

    async def _resolve_sources(self) -> tuple[_ResolvedSource, ...]:
        resolved: list[_ResolvedSource] = []
        seen: set[int] = set()
        for config in self._sources:
            try:
                item = await self._with_flood_wait(lambda: self._resolve_source(config))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.retry_needed.set()
                logger.warning(
                    "Configured Telegram source is unavailable (%s)", type(exc).__name__
                )
                continue
            if item.peer_id not in seen:
                seen.add(item.peer_id)
                resolved.append(item)
        return tuple(resolved)

    async def _resolve_source(self, config: TelegramSourceConfig) -> _ResolvedSource:
        peer = config.peer.strip()
        identifier: int | str = peer
        if peer.startswith("-") and peer[1:].isascii() and peer[1:].isdigit():
            identifier = int(peer)
        entity = await self._client.get_entity(identifier)
        peer_id = int(utils.get_peer_id(entity))
        if peer_id >= 0:
            raise SourceUnavailableError("Only Telegram channels and group chats are supported")
        return _ResolvedSource(config, config.source, entity, peer_id)

    async def _with_flood_wait(self, operation: Callable[[], Any]) -> Any:
        for attempt in range(2):
            try:
                return await operation()
            except errors.FloodWaitError as exc:
                seconds = int(exc.seconds)
                if attempt or seconds > self._max_flood_wait_seconds:
                    raise
                logger.warning("Telegram requested a rate-limit wait of %s seconds", seconds)
                await self._sleep(seconds)
        raise RuntimeError("unreachable flood-wait retry state")

    async def _handle_event(self, event: Any) -> None:
        if self._stop_requested or self._event_queue is None:
            return
        peer_id = getattr(event, "chat_id", None)
        source_info = self._sources_by_peer_id.get(peer_id)
        message = getattr(event, "message", None)
        if (
            source_info is not None
            and peer_id not in self._failed_peer_ids
            and message is not None
        ):
            await self._event_queue.put(_IncomingMessage(source_info, message))

    async def _catch_up_source(
        self, source_info: _ResolvedSource
    ) -> AsyncIterator[Advertisement]:
        key = (source_info.source.name, source_info.peer_id)
        checkpoint = await self._checkpoints.get_last_message_id(
            source_info.source, source_info.peer_id
        )
        self._last_message_ids[key] = checkpoint
        flood_wait_retries = 0
        while True:
            try:
                async for message in self._client.iter_messages(
                    source_info.entity, min_id=checkpoint, reverse=True
                ):
                    incoming = _IncomingMessage(source_info, message)
                    async for advertisement in self._process_message(incoming):
                        yield advertisement
                    checkpoint = max(checkpoint, int(message.id))
                return
            except errors.FloodWaitError as exc:
                flood_wait_retries += 1
                if flood_wait_retries > 3:
                    raise SourceUnavailableError(
                        "Telegram history repeatedly hit a rate limit"
                    ) from exc
                await self._wait_flood(exc)
                checkpoint = await self._checkpoints.get_last_message_id(
                    source_info.source, source_info.peer_id
                )

    async def _process_message(
        self, incoming: _IncomingMessage
    ) -> AsyncIterator[Advertisement]:
        source_info = incoming.source_info
        message = incoming.message
        message_id = getattr(message, "id", None)
        if not isinstance(message_id, int) or message_id < 1:
            return
        key = (source_info.source.name, source_info.peer_id)
        checkpoint = self._last_message_ids.get(key)
        if checkpoint is None:
            checkpoint = await self._checkpoints.get_last_message_id(
                source_info.source, source_info.peer_id
            )
        if message_id <= checkpoint:
            return

        advertisement = normalize_telegram_message(
            source_info.source, source_info.entity, message
        )
        if advertisement is not None:
            yield advertisement

        await self._checkpoints.save_last_message_id(
            source_info.source, source_info.peer_id, message_id
        )
        self._last_message_ids[key] = max(checkpoint, message_id)

    async def _wait_flood(self, exc: errors.FloodWaitError) -> None:
        seconds = int(exc.seconds)
        if seconds > self._max_flood_wait_seconds:
            raise SourceUnavailableError(
                "Telegram rate limit exceeds the configured maximum wait"
            ) from exc
        logger.warning("Telegram requested a rate-limit wait of %s seconds", seconds)
        await self._sleep(seconds)


def normalize_telegram_message(
    source: Source, entity: Any, message: Any
) -> Advertisement | None:
    """Convert a Telethon message into the shared advertisement model."""
    raw_text = getattr(message, "raw_text", None)
    if raw_text is None:
        raw_text = getattr(message, "message", None)
    lines = [normalize_text(line) for line in str(raw_text or "").splitlines()]
    lines = [line for line in lines if line]
    text = "\n".join(lines)
    message_id = getattr(message, "id", None)
    chat_id = getattr(message, "chat_id", None)
    if not text or not isinstance(message_id, int) or message_id < 1:
        return None
    if not isinstance(chat_id, int):
        chat_id = utils.get_peer_id(entity)

    title = lines[0]
    description = "\n".join(lines[1:])
    published_at = getattr(message, "date", None)
    if isinstance(published_at, datetime) and published_at.tzinfo is None:
        published_at = published_at.replace(tzinfo=UTC)

    username = getattr(entity, "username", None)
    if username:
        original_url = f"https://t.me/{username}/{message_id}"
    elif isinstance(entity, Channel):
        channel_id, _ = utils.resolve_id(chat_id)
        original_url = f"https://t.me/c/{channel_id}/{message_id}"
    else:
        original_url = f"tg://openmessage?chat_id={chat_id}&message_id={message_id}"

    return Advertisement(
        external_id=f"{chat_id}:{message_id}",
        source_platform=source.platform,
        source_name=source.name,
        title=title,
        description=description,
        original_url=original_url,
        published_at=published_at,
        content_hash=content_digest(title, description),
    )
