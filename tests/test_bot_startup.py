import asyncio
from base64 import b64encode
from unittest.mock import AsyncMock, Mock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe

import app.main as startup
from app.config import Settings


@pytest.fixture
def startup_dependencies(monkeypatch):
    bot = Mock()
    bot.me = AsyncMock()
    bot.session.close = AsyncMock()
    dispatcher = Mock()
    dispatcher.start_polling = AsyncMock()
    monkeypatch.setattr(startup, "Bot", Mock(return_value=bot))
    monkeypatch.setattr(startup, "Dispatcher", Mock(return_value=dispatcher))
    monkeypatch.setattr(startup, "initialize_database", AsyncMock())
    monkeypatch.setattr(startup, "notification_loop", AsyncMock())
    monkeypatch.setattr(startup.asyncio, "sleep", AsyncMock())
    monkeypatch.delenv("FM_TELEGRAM_BOT_PROXY", raising=False)
    monkeypatch.delenv("FM_TELEGRAM_BOT_PROXY_TYPE", raising=False)
    settings = Settings(
        _env_file=None,
        telegram_bot_token="fixture-token",
        notifications={"authorized_user_ids": (123,)},
    )
    return settings, bot, dispatcher


@pytest.mark.asyncio
async def test_bot_retries_transient_network_error_and_starts_polling(startup_dependencies):
    settings, bot, dispatcher = startup_dependencies
    bot.me.side_effect = [TelegramNetworkError(GetMe(), "timeout"), Mock()]

    await startup.run_bot(settings)

    assert bot.me.await_count == 2
    startup.asyncio.sleep.assert_awaited_once_with(2)
    dispatcher.start_polling.assert_awaited_once_with(bot, close_bot_session=False)
    bot.session.close.assert_awaited_once()
    startup.Bot.assert_called_once_with("fixture-token", session=None)


def test_main_reports_unreachable_api_without_starting_tasks(startup_dependencies, caplog, monkeypatch):
    settings, bot, dispatcher = startup_dependencies
    bot.me.side_effect = TimeoutError("request details")
    monkeypatch.setattr(startup, "Settings", lambda: settings)

    with pytest.raises(SystemExit) as exit_info:
        startup.main()

    assert exit_info.value.code == 1
    assert bot.me.await_count == 3
    assert [call.args for call in startup.asyncio.sleep.await_args_list] == [(2,), (5,)]
    assert "Cannot reach api.telegram.org:443 after 3 attempts" in caplog.text
    assert "request details" not in caplog.text
    dispatcher.start_polling.assert_not_awaited()
    startup.notification_loop.assert_not_called()
    bot.session.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("proxy_address, expected_proxy", [
    (
        "socks5://fixture-user:fixture-password@127.0.0.1:1080",
        "socks5://fixture-user:fixture-password@127.0.0.1:1080",
    ),
    (
        "127.0.0.1:1080:fixture-user:fixture-password",
        "socks5://fixture-user:fixture-password@127.0.0.1:1080",
    ),
])
async def test_bot_uses_proxy_session_for_polling_and_notifications(
    startup_dependencies, monkeypatch, proxy_address, expected_proxy,
):
    settings, bot, dispatcher = startup_dependencies
    monkeypatch.setenv("FM_TELEGRAM_BOT_PROXY", proxy_address)
    monkeypatch.setenv("FM_TELEGRAM_BOT_PROXY_TYPE", "socks5")
    settings = Settings(
        _env_file=None,
        telegram_bot_token="fixture-token",
        notifications=settings.notifications,
    )
    session = Mock()
    monkeypatch.setattr(startup, "AiohttpSession", Mock(return_value=session))

    notifier_started = asyncio.Event()

    async def notify(*args):
        notifier_started.set()

    async def poll(*args, **kwargs):
        await notifier_started.wait()

    startup.notification_loop.side_effect = notify
    dispatcher.start_polling.side_effect = poll
    await startup.run_bot(settings)

    startup.AiohttpSession.assert_called_once_with(proxy=expected_proxy)
    startup.Bot.assert_called_once_with("fixture-token", session=session)
    bot.me.assert_awaited_once()
    dispatcher.start_polling.assert_awaited_once_with(bot, close_bot_session=False)
    assert startup.notification_loop.await_args.args[1] is bot
    assert "fixture-password" not in repr(settings)


@pytest.mark.asyncio
@pytest.mark.parametrize("proxy_address", [
    "invalid://fixture-secret@127.0.0.1:1080",
    "127.0.0.1:65536:fixture-user:fixture-secret",
    "127.0.0.1:1080::fixture-secret",
])
async def test_invalid_proxy_does_not_fall_back_to_direct_connection(
    startup_dependencies, monkeypatch, proxy_address,
):
    settings, bot, _ = startup_dependencies
    monkeypatch.setenv("FM_TELEGRAM_BOT_PROXY", proxy_address)
    settings = Settings(
        _env_file=None,
        telegram_bot_token="fixture-token",
        notifications=settings.notifications,
    )

    with pytest.raises(startup.BotStartupError, match="Invalid FM_TELEGRAM_BOT_PROXY") as error:
        await startup.run_bot(settings)

    assert "fixture-secret" not in str(error.value)
    startup.Bot.assert_not_called()
    bot.me.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_credentials", [False, True])
async def test_http_proxy_receives_telegram_connect_request(with_credentials):
    requests: list[bytes] = []

    async def reject_tunnel(reader, writer):
        try:
            requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(reject_tunnel, "127.0.0.1", 0)
    async with server:
        port = server.sockets[0].getsockname()[1]
        password = "fixture://password@?#"
        if with_credentials:
            proxy_address = f"127.0.0.1:{port}:fixture-user:{password}"
        else:
            proxy_address = f"http://127.0.0.1:{port}"
        session = startup.create_proxy_session(proxy_address)
        bot = Bot("123456:fixture-token", session=session)
        try:
            with pytest.raises(TelegramNetworkError, match="Telegram proxy request failed"):
                async with asyncio.timeout(3):
                    await bot.me()
        finally:
            await session.close()

    assert len(requests) == 1
    assert requests[0].startswith(b"CONNECT api.telegram.org:443 HTTP/1.1\r\n")
    if with_credentials:
        credentials = b64encode(f"fixture-user:{password}".encode("ascii"))
        headers = dict(line.split(b": ", 1) for line in requests[0].splitlines()[1:] if line)
        assert next(
            value for name, value in headers.items() if name.lower() == b"proxy-authorization"
        ) == b"Basic " + credentials


@pytest.mark.asyncio
async def test_bot_does_not_retry_a_rejected_token(startup_dependencies):
    settings, bot, dispatcher = startup_dependencies
    bot.me.side_effect = TelegramUnauthorizedError(GetMe(), "request details")

    with pytest.raises(startup.BotStartupError, match="Telegram rejected the bot token"):
        await startup.run_bot(settings)

    bot.me.assert_awaited_once()
    startup.asyncio.sleep.assert_not_awaited()
    dispatcher.start_polling.assert_not_awaited()
    bot.session.close.assert_awaited_once()
