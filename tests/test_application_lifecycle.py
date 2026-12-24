import asyncio
from unittest.mock import AsyncMock, Mock

import pytest

import app.main as application
from app.config import Settings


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
    monkeypatch.setattr(application, "initialize_database", AsyncMock())
    monkeypatch.setattr(application, "BrowserManager", Mock(return_value=browser))
    monkeypatch.setattr(application, "Bot", Mock(return_value=bot))
    monkeypatch.setattr(application, "Dispatcher", Mock(return_value=dispatcher))
    monkeypatch.setattr(application, "notification_loop", AsyncMock())

    await asyncio.wait_for(application.run_application(settings), timeout=1)

    application.initialize_database.assert_awaited_once_with(settings.database_path)
    application.BrowserManager.assert_called_once()
    browser.start.assert_awaited_once()
    dispatcher.start_polling.assert_awaited_once_with(bot, close_bot_session=False)
    bot.session.close.assert_awaited_once()
    browser.close.assert_awaited_once()
