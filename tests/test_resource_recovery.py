import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

import app.browser.manager as browser
import app.main as application
from app.collectors.youdo import YouDoCollector
from app.config import Settings
from app.services.runtime import run_platform


@pytest.mark.asyncio
async def test_unavailable_platform_waits_for_interval_and_cancels_cleanly():
    waiting = asyncio.Event()

    async def wait_for_change(snapshot):
        waiting.set()
        await asyncio.Future()

    admin = SimpleNamespace(
        snapshot=SimpleNamespace(platforms={"youdo": True}, intervals={"youdo": 60}),
        wait_for_change=wait_for_change,
    )
    collector = YouDoCollector()
    collector.collect = Mock(wraps=collector.collect)
    queue = asyncio.Queue(maxsize=1)
    task = asyncio.create_task(run_platform(admin, "youdo", collector, queue))
    try:
        await asyncio.wait_for(waiting.wait(), timeout=2)
        collector.collect.assert_called_once()
        assert queue.empty()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=2)


@pytest.mark.asyncio
async def test_browser_disconnect_releases_old_driver_and_context_capacity(monkeypatch):
    drivers = []

    def playwright():
        context = Mock(close=AsyncMock())
        instance = Mock(new_context=AsyncMock(return_value=context), close=AsyncMock())
        instance.is_connected.return_value = True
        driver = Mock(stop=AsyncMock())
        driver.chromium.launch = AsyncMock(return_value=instance)
        drivers.append(driver)
        return Mock(start=AsyncMock(return_value=driver))

    monkeypatch.setattr(browser, "async_playwright", playwright)
    async with browser.BrowserManager(browser.BrowserConfig(max_contexts=1)) as manager:
        old = await manager.new_context()
        drivers[0].chromium.launch.return_value.is_connected.return_value = False
        async with manager.context() as current:
            assert current is not old
    for driver in drivers:
        driver.stop.assert_awaited_once()
    current.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["kwork", "bot"])
async def test_shutdown_failure_still_releases_workers_and_browser(monkeypatch, failure):
    settings = Settings(
        _env_file=None,
        telegram_bot_token="fixture-token",
        browser={"enabled": True},
        notifications={"authorized_user_ids": (123,)},
    )
    browser_manager = AsyncMock()
    bot = AsyncMock()
    kwork = AsyncMock()
    closer = kwork.aclose if failure == "kwork" else bot.session.close
    closer.side_effect = OSError("fixture disconnect")
    monkeypatch.setattr(application, "initialize_database", AsyncMock())
    monkeypatch.setattr(application.AdminService, "load", AsyncMock())
    monkeypatch.setattr(application, "BrowserManager", Mock(return_value=browser_manager))
    monkeypatch.setattr(application, "Bot", Mock(return_value=bot))
    monkeypatch.setattr(application, "KworkCollector", Mock(return_value=kwork))
    monkeypatch.setattr(application, "Dispatcher", Mock(return_value=Mock(start_polling=AsyncMock())))
    monkeypatch.setattr(application, "run_platform", AsyncMock())
    monkeypatch.setattr(application.TelegramRuntime, "run", AsyncMock())
    monkeypatch.setattr(application, "run_notifications", AsyncMock())
    before = asyncio.all_tasks()
    try:
        try:
            await asyncio.wait_for(application.run_application(settings), timeout=2)
        except OSError as error:
            assert str(error) == "fixture disconnect"
        browser_manager.close.assert_awaited_once()
        bot.session.close.assert_awaited_once()
        kwork.aclose.assert_awaited_once()
        assert not asyncio.all_tasks() - before
    finally:
        leaked = asyncio.all_tasks() - before
        for task in leaked:
            task.cancel()
        await asyncio.gather(*leaked, return_exceptions=True)
