"""Exercise the Telegram administration router with mocked Bot API calls."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.methods import AnswerCallbackQuery, EditMessageText, SendMessage

from app.bot.admin import create_admin_router
from app.bot.handlers.review import create_review_router
from app.models import Advertisement, ReviewStatus
from app.services.admin import AdminValidationError


class Telegram:
    def __init__(self, service):
        self.dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
        self.dispatcher.include_router(create_admin_router(service, (77,)))
        self.session = AsyncMock(side_effect=self._request)
        self.bot = Bot("100:mock", session=self.session)
        self.update_id = 0
        self.panel_id = 501
        self.panel = None
        self.failure = None

    def _request(self, bot, method, **kwargs):
        if isinstance(method, EditMessageText) and self.failure:
            error, self.failure = self.failure, None
            raise TelegramBadRequest(method, error)
        if isinstance(method, (SendMessage, EditMessageText)) and method.reply_markup:
            self.panel = method
        if isinstance(method, SendMessage):
            self.panel_id += 1
            return SimpleNamespace(message_id=self.panel_id)
        return True

    def message_data(self, user_id, message_id, text="⁖"):
        return {
            "message_id": message_id,
            "date": 1767225600,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
            "text": text,
        }

    async def send(self, value, user_id=77):
        self.update_id += 1
        return await self.dispatcher.feed_raw_update(
            self.bot,
            {"update_id": self.update_id, "message": self.message_data(user_id, self.update_id, value)},
        )

    def data(self, label):
        return next(
            button.callback_data
            for row in self.panel.reply_markup.inline_keyboard
            for button in row
            if button.text == label
        )

    async def click(self, label=None, *, callback_data=None, user_id=77, message_id=None):
        self.update_id += 1
        await self.dispatcher.feed_raw_update(
            self.bot,
            {
                "update_id": self.update_id,
                "callback_query": {
                    "id": str(self.update_id),
                    "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
                    "chat_instance": "mock",
                    "message": self.message_data(user_id, message_id or self.panel_id),
                    "data": callback_data or self.data(label),
                },
            },
        )

    @property
    def last_api_method(self):
        return self.session.call_args.args[1]


@pytest.fixture
def service():
    settings = SimpleNamespace(
        platforms={"telegram": False, "kwork": False, "fl_ru": True, "youdo": False},
        intervals={"telegram": 300, "kwork": 300, "fl_ru": 300, "youdo": 300},
        include_keywords=(),
        exclude_keywords=(),
        telegram_sources=(),
        notification_interval=900,
        max_age_days=30,
        minimum_budget=None,
    )
    stats = SimpleNamespace(
        total=12, unique=12, pending=8, interested=1, rejected=3, by_source={"fl_ru": 12},
    )
    return SimpleNamespace(
        snapshot=settings,
        timezone=UTC,
        stats=AsyncMock(return_value=stats),
        set_platform=AsyncMock(),
        set_interval=AsyncMock(),
        set_setting=AsyncMock(),
        add_keywords=AsyncMock(return_value=2),
        remove_keyword=AsyncMock(return_value=True),
        add_telegram_peer=AsyncMock(),
        set_telegram_peer_enabled=AsyncMock(),
        remove_telegram_peer=AsyncMock(return_value=True),
        ad_page=AsyncMock(),
        change_status=AsyncMock(return_value=True),
    )


@pytest.mark.asyncio
async def test_admin_authorization_home_navigation_and_expired_callbacks(service):
    telegram = Telegram(service)
    await telegram.send("/admin", user_id=99)
    assert "авторизованным" in telegram.last_api_method.text
    service.stats.assert_not_called()
    await telegram.send("/admin")
    assert "⚙️ Панель управления" in telegram.panel.text
    assert "Подключённые источники: 1/4" in telegram.panel.text
    assert "Непросмотренные объявления: 8" in telegram.panel.text
    assert [len(row) for row in telegram.panel.reply_markup.inline_keyboard] == [2, 2, 2]
    source_data = telegram.data("📡 Источники")
    assert len(source_data.encode()) <= 64
    await telegram.click(callback_data=source_data, user_id=99)
    assert telegram.last_api_method.text == "Нет доступа."
    await telegram.click(callback_data=source_data, message_id=999)
    assert "устарела" in telegram.last_api_method.text
    await telegram.click(callback_data=source_data)
    assert isinstance(telegram.panel, EditMessageText)
    assert "📡 Источники" in telegram.panel.text
    assert telegram.data("🟢 FL.ru")
    await telegram.click(callback_data=source_data)
    assert "устарела" in telegram.last_api_method.text
    await telegram.click("◀ Назад")
    assert "Панель управления" in telegram.panel.text


@pytest.mark.asyncio
async def test_admin_recovers_from_deleted_message_and_shows_empty_statistics(service):
    service.stats.return_value = SimpleNamespace(
        total=0, unique=0, pending=0, interested=0, rejected=0, by_source={},
    )
    telegram = Telegram(service)
    await telegram.send("/admin")
    original_id = telegram.panel_id
    telegram.failure = "Bad Request: message to edit not found"
    await telegram.click("📊 Статистика")
    assert telegram.panel_id != original_id
    assert isinstance(telegram.panel, SendMessage)
    await telegram.click("За неделю")
    assert "Собрано: 0" in telegram.panel.text
    assert "0.0%" in telegram.panel.text
    assert "Нет объявлений." in telegram.panel.text
    service.stats.assert_awaited_with("week")


@pytest.mark.asyncio
async def test_empty_ad_list_and_regular_start_during_admin_input(service):
    service.ad_page.return_value = (None, 0, 0)
    telegram = Telegram(service)
    telegram.dispatcher.include_router(create_review_router(SimpleNamespace(), (77,)))
    await telegram.send("/admin")
    await telegram.click("📋 Объявления")
    await telegram.click("⏳ Непросмотренные")
    assert "нет объявлений" in telegram.panel.text
    await telegram.click("◀ Назад")
    await telegram.click("◀ Назад")
    await telegram.click("🔑 Ключевые слова")
    await telegram.click("➕ Добавить")
    await telegram.send("/start")
    assert "Привет!" in telegram.last_api_method.text
    service.add_keywords.assert_not_called()
    await telegram.send("новый заказ")
    service.add_keywords.assert_awaited_once_with("include", ["новый заказ"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("section", "kind", "attribute"),
    [("🔑 Ключевые слова", "include", "include_keywords"),
     ("🚫 Стоп-слова", "exclude", "exclude_keywords")],
)
async def test_keyword_entry_cancel_pagination_removal_and_repeat(service, section, kind, attribute):
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click(section)
    await telegram.click("➕ Добавить")
    await telegram.click("Отмена")
    await telegram.send("Игнорировать")
    service.add_keywords.assert_not_called()
    await telegram.click("➕ Добавить")
    assert "новой строки" in telegram.panel.text
    await telegram.send("Первая\nВторая")
    service.add_keywords.assert_awaited_once_with(kind, ["Первая", "Вторая"])
    assert "Добавлено слов: 2." in telegram.panel.text
    setattr(service.snapshot, attribute, tuple(f"слово {i}" for i in range(10)))
    await telegram.click("📋 Список")
    assert "Страница 1 из 2" in telegram.panel.text
    await telegram.click("Следующее ▶")
    assert "слово 9" in telegram.panel.text
    await telegram.click("◀ Назад")
    await telegram.click("➖ Удалить")
    await telegram.click("➖ слово 0")
    service.remove_keyword.assert_not_called()
    submitted = telegram.data("Удалить")
    await telegram.click(callback_data=submitted)
    await telegram.click(callback_data=submitted)
    service.remove_keyword.assert_awaited_once_with(kind, "слово 0")
    assert "устарела" in telegram.last_api_method.text


@pytest.mark.asyncio
async def test_settings_validate_and_restore_fsm_with_cancel(service):
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click("⚙️ Настройки")
    await telegram.click("⏱ Интервал уведомлений")
    await telegram.click("✍ Ввести вручную")
    await telegram.send("-10 мин")
    assert "положительное число" in telegram.panel.text
    service.set_setting.assert_not_called()
    await telegram.send("/cancel")
    await telegram.send("2 ч")
    service.set_setting.assert_not_called()
    await telegram.click("✍ Ввести вручную")
    await telegram.send("2 ч")
    service.set_setting.assert_awaited_once_with("notification_interval", 7200)
    assert "Изменения сохранены." in telegram.panel.text
    await telegram.click("◀ Назад")
    await telegram.click("💰 Минимальный бюджет")
    await telegram.click("Отключить фильтр")
    service.set_setting.assert_awaited_with("minimum_budget", None)


@pytest.mark.asyncio
async def test_source_controls_and_confirmed_peer_removal(service):
    service.snapshot.telegram_sources = (SimpleNamespace(id=12, peer="@jobs", enabled=True),)
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click("📡 Источники")
    await telegram.click("⚪ Kwork")
    service.set_platform.side_effect = AdminValidationError("Kwork недоступен.")
    await telegram.click("Включить")
    assert telegram.last_api_method.text == "Kwork недоступен."
    assert telegram.last_api_method.show_alert
    await telegram.click("◀ Назад")
    await telegram.click("🟢 FL.ru")
    await telegram.click("⏱ Изменить интервал")
    await telegram.click("15 мин")
    service.set_interval.assert_awaited_once_with("fl_ru", 900)
    await telegram.click("◀ Назад")
    await telegram.click("Выключить")
    service.set_platform.assert_awaited_with("fl_ru", False)
    await telegram.click("◀ Назад")
    await telegram.click("⚪ Telegram")
    service.set_platform.side_effect = AdminValidationError("У аккаунта нет доступа.")
    await telegram.click("Включить")
    assert "У аккаунта нет доступа." in telegram.panel.text
    calls = [call.args[1] for call in telegram.session.call_args_list]
    assert isinstance(calls[-2], AnswerCallbackQuery)
    assert "Проверяю доступ" in calls[-2].text
    await telegram.click("📋 Каналы и чаты")
    await telegram.click("➕ Добавить")
    service.add_telegram_peer.side_effect = [
        AdminValidationError("У аккаунта нет доступа к источнику."), None,
    ]
    await telegram.send("@closed")
    assert "нет доступа к источнику" in telegram.panel.text
    await telegram.send("@open")
    service.add_telegram_peer.assert_awaited_with("@open")
    assert "Источник добавлен." in telegram.panel.text
    await telegram.click("🟢 @jobs")
    await telegram.click("Выключить")
    service.set_telegram_peer_enabled.assert_awaited_once_with(12, False)
    await telegram.click("➖ Удалить")
    service.remove_telegram_peer.assert_not_called()
    await telegram.click("Удалить")
    service.remove_telegram_peer.assert_awaited_once_with(12)


@pytest.mark.asyncio
async def test_interval_editor_returns_to_settings_list_after_manual_entry(service):
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click("⚙️ Настройки")
    await telegram.click("📡 Интервалы парсинга")
    await telegram.click("FL.ru · 5 мин")
    await telegram.click("✍ Ввести вручную")
    await telegram.send("2 ч")
    service.set_interval.assert_awaited_once_with("fl_ru", 7200)
    await telegram.click("◀ Назад")
    assert "Интервалы парсинга" in telegram.panel.text
    assert telegram.data("Kwork · 5 мин")


@pytest.mark.asyncio
async def test_ad_pagination_escaping_and_restore_confirmation(service):
    rejected = ReviewStatus.NOT_INTERESTED
    first = Advertisement(
        external_id="1", source_platform="fl_ru", source_name="<FL.ru>",
        title="<b>Заказ</b>", description="<script>" + "x" * 8000, original_url="https://fl.ru/projects/1",
        published_at=datetime(2026, 1, 1, tzinfo=UTC), budget=1200, currency="RUB",
        content_hash="hash1", review_status=rejected, reviewed_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    second = first.model_copy(update={"title": "Второе объявление"})
    service.ad_page.side_effect = lambda status, offset: ((first, second)[offset], 2, offset)
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click("📋 Объявления")
    await telegram.click("🚫 Неинтересные")
    assert "&lt;b&gt;Заказ&lt;/b&gt;" in telegram.panel.text
    assert "&lt;FL.ru&gt;" in telegram.panel.text
    assert "&lt;script&gt;" in telegram.panel.text
    assert "01.01.2026" in telegram.panel.text
    assert "https://fl.ru/projects/1" in telegram.panel.text
    assert len(telegram.panel.text) < 4096
    assert "Объявление 1 из 2" in telegram.panel.text
    await telegram.click("Следующее ▶")
    assert "Второе объявление" in telegram.panel.text
    assert "Объявление 2 из 2" in telegram.panel.text
    await telegram.click("🔄 Изменить статус")
    await telegram.click("⏳ Непросмотренные")
    service.change_status.assert_not_called()
    restore = telegram.data("Восстановить")
    await telegram.click(callback_data=restore)
    await telegram.click(callback_data=restore)
    service.change_status.assert_awaited_once_with(str(second.id), rejected, ReviewStatus.PENDING)
    assert isinstance(telegram.last_api_method, AnswerCallbackQuery)
