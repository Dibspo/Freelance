"""Fixture-driven tests for Telethon collection and durable checkpoints."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import errors

import app.collectors.telegram as telegram_module
from app.config import Settings
from app.services.scheduler import collect_once
from app.database.connection import initialize_database
from app.errors import SourceUnavailableError
from app.models import Source
from app.collectors.telegram import (
    SQLiteTelegramCheckpointStore,
    TelegramCollector,
    TelegramSourceConfig,
    normalize_telegram_message,
)


class FakeClient:
    def __init__(
        self, *, entity=None, history=(), connect_failures=0, monitor_failures=0
    ):
        self.entity = entity or SimpleNamespace(id=123, chat_id=-100123, username="jobs")
        self.history = list(history)
        self.connect_failures = connect_failures
        self.monitor_failures = monitor_failures
        self.connect_calls = 0
        self.reconnected = asyncio.Event()
        self.connected = False
        self.authorized = True
        self.disconnected = asyncio.Event()
        self.handler_registered = asyncio.Event()
        self.handler = None
        self.handler_event = None
        self.remove_calls = 0

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connect_calls += 1
        if self.connect_calls <= self.connect_failures:
            raise ConnectionError("temporary test failure")
        self.connected = True
        if self.connect_calls > 1:
            self.disconnected = asyncio.Event()
            self.reconnected.set()

    async def is_user_authorized(self):
        return self.authorized

    async def get_entity(self, peer):
        if peer == "missing":
            raise ValueError("not accessible")
        return self.entity

    def add_event_handler(self, handler, event):
        self.handler = handler
        self.handler_event = event
        self.handler_registered.set()

    def remove_event_handler(self, handler):
        assert handler is self.handler
        self.remove_calls += 1

    async def catch_up(self):
        return None

    def iter_messages(self, entity, *, min_id, reverse):
        assert entity is self.entity
        assert reverse is True

        async def messages():
            for message in self.history:
                if message.id > min_id:
                    yield message

        return messages()

    async def run_until_disconnected(self):
        if self.monitor_failures:
            self.monitor_failures -= 1
            self.connected = False
            raise ConnectionError("temporary disconnect")
        await self.disconnected.wait()

    async def disconnect(self):
        self.connected = False
        self.disconnected.set()


def message(message_id, text, *, chat_id=-100123, published_at=None):
    return SimpleNamespace(
        id=message_id,
        raw_text=text,
        message=text,
        chat_id=chat_id,
        date=published_at or datetime(2026, 12, 24, 12, tzinfo=UTC),
    )


def test_telegram_message_normalizes_text_source_time_and_public_link():
    source = Source(platform="telegram", name="jobs")
    entity = SimpleNamespace(username="jobs")
    published_at = datetime(2026, 12, 24, 15, 30, tzinfo=timezone(timedelta(hours=3)))

    advertisement = normalize_telegram_message(
        source,
        entity,
        message(42, "  Python work  \n  Build an async service  ", published_at=published_at),
    )

    assert advertisement is not None
    assert advertisement.external_id == "-100123:42"
    assert advertisement.source_platform == "telegram"
    assert advertisement.source_name == "jobs"
    assert advertisement.title == "Python work"
    assert advertisement.description == "Build an async service"
    assert advertisement.original_url == "https://t.me/jobs/42"
    assert advertisement.published_at == datetime(2026, 12, 24, 12, 30, tzinfo=UTC)


def test_telegram_message_uses_private_channel_message_link_and_skips_empty_text():
    from telethon.tl.types import Channel

    channel = Channel(
        id=123,
        title="Private jobs",
        photo=None,
        date=datetime(2026, 1, 1, tzinfo=UTC),
        megagroup=True,
    )
    source = Source(platform="telegram", name="private-jobs")
    private_message = message(9, "Task details", chat_id=-1000000000123)
    empty_message = message(10, "  \n ")

    advertisement = normalize_telegram_message(source, channel, private_message)

    assert advertisement is not None
    assert advertisement.original_url == "https://t.me/c/123/9"
    assert normalize_telegram_message(source, channel, empty_message) is None


def test_telegram_collector_requires_credentials_and_configured_sources():
    settings = Settings(_env_file=None, telegram_sources=("@jobs",))

    with pytest.raises(SourceUnavailableError, match="FM_TELEGRAM_API_ID"):
        TelegramCollector.from_settings(settings)

    with pytest.raises(SourceUnavailableError, match="No Telegram channels or chats"):
        TelegramCollector(
            FakeClient(), [], SQLiteTelegramCheckpointStore(Path("unused.sqlite3"))
        )


@pytest.mark.asyncio
async def test_validation_reads_signed_chat_and_cleans_up_temporary_connection(monkeypatch):
    class ValidationClient(FakeClient):
        async def get_entity(self, peer):
            assert peer == -100123
            return self.entity

        async def iter_messages(self, entity, *, limit):
            assert entity is self.entity and limit == 1
            if self.history:
                raise PermissionError("history unavailable")
            return
            yield

    client = ValidationClient()
    collector = TelegramCollector(client, ["-100123"], SQLiteTelegramCheckpointStore(Path("unused.sqlite3")))
    monkeypatch.setattr(telegram_module.utils, "get_peer_id", lambda entity: entity.chat_id)

    assert await collector.validate_source("-100123") == -100123
    assert not client.connected
    client.history.append("failure flag")
    with pytest.raises(PermissionError):
        await collector.validate_source("-100123")
    assert not client.connected


@pytest.mark.asyncio
async def test_sqlite_checkpoints_are_persistent_and_monotonic(tmp_path: Path):
    path = tmp_path / "telegram.sqlite3"
    await initialize_database(path)
    store = SQLiteTelegramCheckpointStore(path)
    source = Source(platform="telegram", name="jobs")

    assert await store.get_last_message_id(source, -100123) == 0
    await store.save_last_message_id(source, -100123, 42)
    await store.save_last_message_id(source, -100123, 40)

    assert await SQLiteTelegramCheckpointStore(path).get_last_message_id(
        source, -100123
    ) == 42


@pytest.mark.asyncio
async def test_checkpoint_advances_after_consumer_accepts_and_duplicate_is_skipped(tmp_path):
    path = tmp_path / "telegram.sqlite3"
    await initialize_database(path)
    store = SQLiteTelegramCheckpointStore(path)
    client = FakeClient()
    collector = TelegramCollector(client, ["@jobs"], store)
    monkeypatch_source_id = telegram_module.utils.get_peer_id
    telegram_module.utils.get_peer_id = lambda entity: entity.chat_id
    try:
        source_info = (await collector._resolve_sources())[0]
        pending = collector._process_message(
            telegram_module._IncomingMessage(source_info, message(7, "New task"))
        )
        advertisement = await anext(pending)
        assert advertisement.external_id == "-100123:7"
        assert await store.get_last_message_id(source_info.source, -100123) == 0
        with pytest.raises(StopAsyncIteration):
            await anext(pending)
        assert await store.get_last_message_id(source_info.source, -100123) == 7

        duplicates = [
            item
            async for item in collector._process_message(
                telegram_module._IncomingMessage(source_info, message(7, "New task"))
            )
        ]
        assert duplicates == []
    finally:
        telegram_module.utils.get_peer_id = monkeypatch_source_id


@pytest.mark.asyncio
async def test_connection_retries_are_bounded_and_backoff_is_exponential():
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)

    client = FakeClient(connect_failures=2)
    collector = TelegramCollector(
        client,
        ["@jobs"],
        SQLiteTelegramCheckpointStore(Path("unused.sqlite3")),
        reconnect_attempts=3,
        reconnect_delay_seconds=0.25,
        sleep=fake_sleep,
    )

    await collector._connect_with_retries()

    assert client.connect_calls == 3
    assert delays == [0.25, 0.5]


@pytest.mark.asyncio
async def test_queue_runner_contains_connection_failure_for_other_components():
    async def fake_sleep(delay):
        return None

    client = FakeClient(connect_failures=3)
    collector = TelegramCollector(
        client,
        ["@jobs"],
        SQLiteTelegramCheckpointStore(Path("unused.sqlite3")),
        reconnect_attempts=2,
        sleep=fake_sleep,
    )
    queue = asyncio.Queue()

    await collect_once(collector, queue)

    assert client.connect_calls == 2
    assert queue.empty()


@pytest.mark.asyncio
async def test_temporary_disconnect_reconnects_and_stream_resumes(tmp_path, monkeypatch):
    path = tmp_path / "telegram-reconnect.sqlite3"
    await initialize_database(path)
    client = FakeClient(monitor_failures=1)
    monkeypatch.setattr(telegram_module.utils, "get_peer_id", lambda entity: entity.chat_id)
    collector = TelegramCollector(
        client,
        ["@jobs"],
        SQLiteTelegramCheckpointStore(path),
        reconnect_delay_seconds=0,
    )
    queue = asyncio.Queue()
    collection = asyncio.create_task(collect_once(collector, queue))
    await asyncio.wait_for(client.reconnected.wait(), timeout=1)

    await client.handler(
        SimpleNamespace(chat_id=-100123, message=message(8, "Recovered task"))
    )
    advertisement = await asyncio.wait_for(queue.get(), timeout=1)

    assert advertisement.external_id == "-100123:8"
    assert client.connect_calls == 2
    await collector.stop()
    await asyncio.wait_for(collection, timeout=1)


@pytest.mark.asyncio
async def test_flood_wait_is_respected_before_one_bounded_retry():
    delays = []
    calls = 0

    async def fake_sleep(delay):
        delays.append(delay)

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise errors.FloodWaitError(request=None, capture=4)
        return "ok"

    collector = TelegramCollector(
        FakeClient(),
        ["@jobs"],
        SQLiteTelegramCheckpointStore(Path("unused.sqlite3")),
        sleep=fake_sleep,
    )

    assert await collector._with_flood_wait(operation) == "ok"
    assert delays == [4]
    assert calls == 2


@pytest.mark.asyncio
async def test_queue_receives_backfill_and_live_messages_then_shutdown_is_clean(
    tmp_path, monkeypatch
):
    path = tmp_path / "telegram.sqlite3"
    await initialize_database(path)
    client = FakeClient(
        history=[
            message(2, "Old checkpoint"),
            message(3, "First task\nDescription"),
            message(4, "Second task"),
        ]
    )
    monkeypatch.setattr(telegram_module.utils, "get_peer_id", lambda entity: entity.chat_id)
    store = SQLiteTelegramCheckpointStore(path)
    checkpoint_saved = asyncio.Event()
    original_save = store.save_last_message_id

    async def save_checkpoint(source, peer_id, message_id):
        await original_save(source, peer_id, message_id)
        if message_id == 5:
            checkpoint_saved.set()

    monkeypatch.setattr(store, "save_last_message_id", save_checkpoint)
    collector = TelegramCollector(
        client,
        ["@jobs"],
        store,
        queue_capacity=4,
    )
    source = collector._sources[0].source
    await SQLiteTelegramCheckpointStore(path).save_last_message_id(source, -100123, 2)
    queue = asyncio.Queue(maxsize=4)

    collection = asyncio.create_task(collect_once(collector, queue))
    await asyncio.wait_for(client.handler_registered.wait(), timeout=1)
    first = await asyncio.wait_for(queue.get(), timeout=1)
    second = await asyncio.wait_for(queue.get(), timeout=1)
    assert [first.external_id, second.external_id] == ["-100123:3", "-100123:4"]

    await client.handler(SimpleNamespace(chat_id=-100123, message=message(4, "Second task")))
    await client.handler(SimpleNamespace(chat_id=-100123, message=message(5, "Live task")))
    third = await asyncio.wait_for(queue.get(), timeout=1)
    assert third.external_id == "-100123:5"
    await asyncio.wait_for(checkpoint_saved.wait(), timeout=1)
    assert await store.get_last_message_id(source, -100123) == 5

    await collector.stop()
    await asyncio.wait_for(collection, timeout=1)
    assert client.remove_calls == 1
    assert not client.connected
    assert queue.empty()


@pytest.mark.asyncio
async def test_inaccessible_source_does_not_block_other_configured_peers(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(telegram_module.utils, "get_peer_id", lambda entity: entity.chat_id)
    collector = TelegramCollector(
        client,
        [TelegramSourceConfig("missing"), TelegramSourceConfig("@jobs")],
        SQLiteTelegramCheckpointStore(Path("unused.sqlite3")),
    )

    resolved = await collector._resolve_sources()

    assert len(resolved) == 1
    assert resolved[0].source.name == "jobs"
