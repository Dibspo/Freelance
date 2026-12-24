import asyncio
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import pytest

import app.main as application
from app.config import Settings
from app.database.repository import SQLiteAdvertisementRepository
from app.models import Advertisement, ReviewStatus, Source
from app.services.admin import AdminService


@pytest.mark.asyncio
async def test_application_starts_and_closes_all_configured_runtime_resources(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "app.sqlite3",
        telegram_bot_token="fixture-token",
        sources={"fl_ru": False, "kwork": False, "youdo": False, "telegram": False},
        browser={"enabled": True, "headless": True, "concurrency": 3},
        notifications={"authorized_user_ids": (123,)},
    )
    browser = Mock()
    browser.start = AsyncMock()
    browser.close = AsyncMock()
    bot = Mock()
    bot.me = AsyncMock(return_value=Mock())
    bot.session.close = AsyncMock()
    dispatcher = Mock()
    dispatcher.include_router = Mock()
    dispatcher.start_polling = AsyncMock()
    initialize = AsyncMock(wraps=application.initialize_database)
    monkeypatch.setattr(application, "initialize_database", initialize)
    monkeypatch.setattr(application, "BrowserManager", Mock(return_value=browser))
    monkeypatch.setattr(application, "Bot", Mock(return_value=bot))
    monkeypatch.setattr(application, "Dispatcher", Mock(return_value=dispatcher))
    monkeypatch.setattr(application, "run_notifications", AsyncMock())

    await asyncio.wait_for(application.run_application(settings), timeout=1)

    application.initialize_database.assert_awaited_once_with(settings.database_path)
    application.BrowserManager.assert_called_once()
    browser.start.assert_awaited_once()
    assert [call.args[0].name for call in dispatcher.include_router.call_args_list] == [
        "administration", "advertisement-review",
    ]
    dispatcher.start_polling.assert_awaited_once_with(bot, close_bot_session=False)
    bot.session.close.assert_awaited_once()
    browser.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_application_processes_subsequent_ads_with_admin_filters(monkeypatch, tmp_path):
    settings = Settings(
        _env_file=None,
        database_path=tmp_path / "filters.sqlite3",
        telegram_bot_token="fixture-token",
        collection={"processing_workers": 1},
        notifications={"authorized_user_ids": (123,)},
    )
    repository = SQLiteAdvertisementRepository(settings.database_path)
    incoming = asyncio.Queue()
    bot = Mock(me=AsyncMock(), session=Mock(close=AsyncMock()))
    dispatcher = Mock()
    admin = None

    def create_service(*args, **kwargs):
        nonlocal admin
        admin = AdminService(*args, **kwargs)
        return admin

    class Collector:
        source = Source(platform="fl_ru", name="FL.ru")

        async def collect(self):
            while True:
                yield await incoming.get()

    async def put(title, budget):
        identifier = str(len(title)) + title
        await incoming.put(Advertisement(
            external_id=identifier, source_platform="fl_ru", source_name="FL.ru",
            title=title, budget=Decimal(budget), original_url="https://example.test/ads/1",
            content_hash=identifier,
        ))

    async def wait_for_count(count):
        async with asyncio.timeout(2):
            while True:
                ads = await repository.list_by_status(ReviewStatus.PENDING, limit=10)
                if len(ads) >= count:
                    return {ad.title for ad in ads}
                await asyncio.sleep(0.01)

    async def start_polling(*args, **kwargs):
        await put("Initial item", 1)
        assert await wait_for_count(1) == {"Initial item"}
        await admin.add_keywords("include", ("python",))
        await admin.add_keywords("exclude", ("spam",))
        await admin.set_setting("minimum_budget", "100")
        await put("Python spam project", 200)
        await put("Unrelated project", 200)
        await put("Python cheap project", 50)
        await put("Python good project", 200)
        assert await wait_for_count(2) == {"Initial item", "Python good project"}

    dispatcher.start_polling = start_polling
    monkeypatch.setattr(application, "AdminService", create_service)
    monkeypatch.setattr(application, "FlCollector", Collector)
    monkeypatch.setattr(application, "Bot", Mock(return_value=bot))
    monkeypatch.setattr(application, "Dispatcher", Mock(return_value=dispatcher))
    monkeypatch.setattr(application, "run_notifications", AsyncMock())

    await application.run_application(settings)
