from unittest.mock import AsyncMock, Mock

import pytest
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe

import app.main as startup


@pytest.mark.asyncio
async def test_connect_bot_retries_transient_network_error(monkeypatch):
    bot = Mock()
    bot.me = AsyncMock(side_effect=[TelegramNetworkError(GetMe(), "timeout"), Mock()])
    sleep = AsyncMock()
    monkeypatch.setattr(startup.asyncio, "sleep", sleep)

    await startup.connect_bot(bot)

    assert bot.me.await_count == 2
    sleep.assert_awaited_once_with(2)


@pytest.mark.asyncio
async def test_connect_bot_hides_network_details(monkeypatch):
    bot = Mock()
    bot.me = AsyncMock(side_effect=TimeoutError("private network details"))
    sleep = AsyncMock()
    monkeypatch.setattr(startup.asyncio, "sleep", sleep)

    with pytest.raises(startup.BotStartupError, match="Cannot reach api.telegram.org:443") as error:
        await startup.connect_bot(bot)

    assert bot.me.await_count == 3
    assert [call.args for call in sleep.await_args_list] == [(2,), (5,)]
    assert "private network details" not in str(error.value)


@pytest.mark.asyncio
async def test_connect_bot_does_not_retry_rejected_token():
    bot = Mock()
    bot.me = AsyncMock(side_effect=TelegramUnauthorizedError(GetMe(), "private details"))

    with pytest.raises(startup.BotStartupError, match="Telegram rejected the bot token"):
        await startup.connect_bot(bot)

    bot.me.assert_awaited_once()


def test_proxy_session_uses_socks5_and_credentials():
    session = startup.create_proxy_session("127.0.0.1:1080:fixture-user:fixture-password")
    try:
        assert session.proxy == "socks5://fixture-user:fixture-password@127.0.0.1:1080"
    finally:
        import asyncio

        asyncio.run(session.close())


def test_http_proxy_is_rejected_without_exposing_credentials():
    address = "http://fixture-user:fixture-secret@127.0.0.1:1080"
    with pytest.raises(startup.BotStartupError) as error:
        startup.create_proxy_session(address)
    assert "fixture-secret" not in str(error.value)
