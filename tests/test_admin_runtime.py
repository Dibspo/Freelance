import asyncio
from unittest.mock import AsyncMock

import pytest

from app.config import Settings, application_timezone
from app.database.connection import initialize_database
from app.models import Source
from app.services.admin import AdminService
from app.services.runtime import TelegramRuntime, run_notifications, run_platform


async def new_admin(tmp_path, validate=None):
    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "runtime.sqlite3",
        sources={"fl_ru": False},
    )
    await initialize_database(settings.database_path)
    admin = AdminService(settings, validate or AsyncMock(return_value=-100123))
    await admin.load()
    return settings, admin


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["fl_ru", "kwork"])
async def test_platform_can_be_enabled_and_interval_changed_in_place(tmp_path, platform):
    _, admin = await new_admin(tmp_path)
    cycles = asyncio.Queue()
    complete = asyncio.Event()

    class Collector:
        source = Source(platform=platform, name=platform)

        async def collect(self):
            await cycles.put(True)
            await complete.wait()
            return
            yield

    worker = asyncio.create_task(run_platform(admin, platform, Collector(), asyncio.Queue()))
    try:
        await asyncio.sleep(0)
        assert cycles.empty()
        await admin.set_platform(platform, True)
        await asyncio.wait_for(cycles.get(), 1)
        await admin.set_platform(platform, False)
        await admin.set_platform(platform, True)
        await admin.set_interval(platform, 1)
        assert cycles.empty()  # A configuration write cannot start an overlapping pass.
        complete.set()
        await asyncio.wait_for(cycles.get(), 2)
        await admin.set_platform(platform, False)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(cycles.get(), 1.1)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.asyncio
async def test_telegram_reopens_only_when_enabled_peer_selection_changes(tmp_path, monkeypatch):
    settings, admin = await new_admin(tmp_path)
    runtime = TelegramRuntime(settings)
    opened = asyncio.Queue()
    active = set()

    class Collector:
        source = Source(platform="telegram", name="Telegram")

        def __init__(self, peers):
            self.peers = peers
            self.retry_needed = asyncio.Event()

        async def collect(self):
            assert not active
            active.add(self.peers)
            await opened.put(self.peers)
            try:
                await asyncio.Future()
            finally:
                active.remove(self.peers)
            yield

    monkeypatch.setattr(runtime, "_create", Collector)
    first = await admin.add_telegram_peer("@first")
    await admin.set_platform("telegram", True)
    worker = asyncio.create_task(runtime.run(admin, asyncio.Queue()))
    try:
        assert await asyncio.wait_for(opened.get(), 1) == ("@first",)
        await admin.set_interval("telegram", 10)
        await admin.add_keywords("include", ("python",))
        assert opened.empty()
        await admin.set_telegram_peer_enabled(first.id, False)
        async with asyncio.timeout(1):
            while active:
                await asyncio.sleep(0)
        await admin.set_telegram_peer_enabled(first.id, True)
        assert await asyncio.wait_for(opened.get(), 1) == ("@first",)
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)
    assert not active


@pytest.mark.asyncio
async def test_partial_failure_retries_without_peer_changes(tmp_path, monkeypatch):
    settings, admin = await new_admin(tmp_path)
    runtime = TelegramRuntime(settings)
    await admin.add_telegram_peer("@first")
    await admin.set_platform("telegram", True)
    await admin.set_interval("telegram", 1)
    opened = asyncio.Queue()

    class Collector:
        def __init__(self, peers):
            self.retry_needed = asyncio.Event()

        async def collect(self):
            await opened.put(self)
            await asyncio.Future()
            yield

    monkeypatch.setattr(runtime, "_create", Collector)
    task = asyncio.create_task(runtime.run(admin, asyncio.Queue()))
    try:
        first = await asyncio.wait_for(opened.get(), 2)
        first.retry_needed.set()
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(opened.get(), 0.1)
        assert await asyncio.wait_for(opened.get(), 2) is not first
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_notification_loop_uses_current_interval_with_one_sender(tmp_path, monkeypatch):
    settings, admin = await new_admin(tmp_path)
    calls = asyncio.Queue()
    release = asyncio.Event()

    async def send(repository, bot, user_ids, interval, batch_size):
        await calls.put(interval)
        await release.wait()

    monkeypatch.setattr("app.services.runtime.send_pending_batches", send)
    worker = asyncio.create_task(run_notifications(admin, object(), object(), settings))
    try:
        assert await asyncio.wait_for(calls.get(), 1) == 900
        await admin.set_setting("notification_interval", 1)
        assert calls.empty()
        release.set()
        assert await asyncio.wait_for(calls.get(), 2) == 1
    finally:
        worker.cancel()
        await asyncio.gather(worker, return_exceptions=True)


def test_statistics_timezone_configuration():
    settings = Settings(_env_file=None, timezone="+03:30")
    assert application_timezone(settings.timezone).utcoffset(None).total_seconds() == 12600
