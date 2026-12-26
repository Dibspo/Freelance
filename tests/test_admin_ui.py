"""Exercise the Telegram administration router with mocked Bot API calls."""

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.methods import DeleteMessage, AnswerCallbackQuery, EditMessageText, SendMessage

from app.bot.admin import create_admin_router
from app.bot.handlers.review import create_review_router
from app.config import Settings
from app.database.connection import initialize_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.main import make_processor
from app.services.admin import AdminService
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
async def test_menu_reuses_panel_and_cancels_input(service):
    telegram = Telegram(service)
    await asyncio.gather(telegram.send("Меню"), telegram.send("Меню"))
    assert isinstance(telegram.panel, EditMessageText)
    assert telegram.panel.message_id == telegram.panel_id == 502
    await telegram.click("🔑 Ключевые слова")
    await telegram.click("➕ Добавить")
    await telegram.send("Меню")
    assert "Панель управления" in telegram.panel.text
    await telegram.send("случайный ввод")
    service.add_keywords.assert_not_awaited()
    await telegram.send("/admin")
    assert telegram.panel.message_id == telegram.panel_id == 502
    telegram.failure = "Bad Request: message to edit not found"
    await telegram.send("Меню")
    assert telegram.panel_id == 503
    assert isinstance(telegram.panel, SendMessage)


@pytest.mark.asyncio
async def test_menu_restricted_to_authorized_private_chats(service):
    telegram = Telegram(service)
    telegram.dispatcher.include_router(create_review_router(SimpleNamespace(), (77,)))
    await telegram.send("Меню", user_id=99)
    assert "авторизованным" in telegram.last_api_method.text
    for update_id, text in enumerate(("/start", "Меню"), 2):
        message = telegram.message_data(77, update_id, text)
        message["chat"] = {"id": -123, "type": "group"}
        await telegram.dispatcher.feed_raw_update(
            telegram.bot, {"update_id": update_id, "message": message},
        )
        assert telegram.last_api_method.reply_markup is None
    service.stats.assert_not_awaited()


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
    rows = telegram.panel.reply_markup.inline_keyboard
    assert [len(row) for row in rows] == [1, 2, 2, 2]
    assert rows[0][0].text == "Просмотреть объявления"
    assert rows[0][0].style == "success"
    assert [[button.text for button in row] for row in rows[1:]] == [
        ["📡 Источники", "🔑 Ключевые слова"],
        ["🚫 Стоп-слова", "📋 Объявления"],
        ["⚙️ Настройки", "📊 Статистика"],
    ]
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
    await telegram.click("⚪ YouDo")
    service.set_platform.side_effect = AdminValidationError("YouDo недоступен.")
    await telegram.click("Включить")
    assert telegram.last_api_method.text == "YouDo недоступен."
    assert telegram.last_api_method.show_alert
    service.set_platform.side_effect = None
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


@pytest.mark.asyncio
async def test_clear_confirmation_cancel_expiry_and_cleanup(tmp_path):
    path = tmp_path / "clear.sqlite3"
    await initialize_database(path)
    service = AdminService(Settings(_env_file=None, database_path=path), AsyncMock())
    await service.load()
    await service.add_keywords("exclude", ["spam"])
    ads = SQLiteAdvertisementRepository(path)
    review = ReviewRepository(path)
    for n in range(3):
        assert await ads.add(Advertisement(
            external_id=str(n), source_platform="fl_ru", source_name="FL",
            title="test", original_url="https://example.test", content_hash=str(n),
        ))
    batch, items = await review.create_batch(3, (77,))
    await review.finish_delivery(batch, 77, 77, 10)
    await review.start_or_resume(77, batch)
    await review.bind_message(77, str(items[0].id), 77, 11)
    await service.change_status(items[1].id, ReviewStatus.PENDING, ReviewStatus.INTERESTED)
    await service.change_status(items[2].id, ReviewStatus.PENDING, ReviewStatus.NOT_INTERESTED)
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click("📋 Объявления")
    clear = "🗑 Очистить всё"
    confirm = "🗑 Подтвердить"
    assert telegram.panel.reply_markup.inline_keyboard[3][0].style == "danger"
    await telegram.click(clear)
    assert isinstance(telegram.panel, EditMessageText)
    assert "Непросмотренные: 1\nИнтересные: 1\nНеинтересные: 1" in telegram.panel.text
    assert "Всего будет удалено: 3" in telegram.panel.text
    assert telegram.panel.reply_markup.inline_keyboard[0][0].style == "danger"
    stale = telegram.data(confirm)
    await telegram.click("Отмена")
    await telegram.click(callback_data=stale)
    assert (await service.stats("all")).total == 3
    await telegram.click(clear)
    current = telegram.data(confirm)
    await telegram.click(callback_data=current, user_id=99)
    assert (await service.stats("all")).total == 3
    await service.change_status(items[2].id, ReviewStatus.NOT_INTERESTED, ReviewStatus.PENDING)
    await telegram.click(callback_data=current)
    assert "Непросмотренные: 2" in telegram.panel.text
    await service.change_status(items[2].id, ReviewStatus.PENDING, ReviewStatus.NOT_INTERESTED)
    await telegram.click(confirm)
    current = telegram.data(confirm)
    await telegram.click(confirm)
    disabled = telegram.panel.reply_markup.inline_keyboard[3][0]
    assert disabled.disabled is not None and disabled.callback_data is None
    assert "Непросмотренные: 0" in telegram.panel.text
    assert (await service.stats("all")).total == 0
    assert not await review.get_session(77)
    assert not await review.get_batch(batch)
    assert not await review.pending_deliveries()
    await service.load()
    assert "spam" in service.snapshot.exclude_keywords
    await telegram.click(callback_data=current)
    assert sorted(call.args[1].message_id for call in telegram.session.call_args_list
                  if isinstance(call.args[1], DeleteMessage)) == [10, 11]


@pytest.mark.asyncio
async def test_review_all_from_admin(tmp_path):
    path = tmp_path / "panel.sqlite3"
    await initialize_database(path)
    service = AdminService(Settings(_env_file=None, database_path=path), AsyncMock())
    await service.load()
    telegram = Telegram(service)
    review = ReviewRepository(path)
    telegram.dispatcher.include_router(create_review_router(review, (77,)))
    await telegram.send("/admin")
    panel_id = telegram.panel_id
    start = telegram.data("Просмотреть объявления")

    async def open_panel_review():
        await telegram.click(callback_data=start, message_id=panel_id)

    await open_panel_review()
    assert telegram.last_api_method.text == "Нет непросмотренных объявлений"
    assert await review.get_session(77) is None
    ads = SQLiteAdvertisementRepository(path)

    async def add(n):
        item = Advertisement(
            external_id=str(n), source_platform="fl_ru", source_name="FL",
            title=f"Задача {n}", original_url="https://example.test", content_hash=str(n),
            collected_at=datetime(2026, 1, n, tzinfo=UTC),
        )
        assert await ads.add(item)
        return item

    first = await add(1)
    hidden, _ = await review.create_batch(1, (77,))
    await review.finish_delivery(hidden, 77, 77, 10)
    await review.dismiss(hidden, 77)
    second = await add(2)
    other, _ = await review.create_batch(1, (77,))
    third = await add(3)
    await telegram.click(callback_data=start, user_id=99)
    assert telegram.last_api_method.text == "Нет доступа."
    await open_panel_review()
    assert "Задача 1" in telegram.panel.text and "1 из 3" in telegram.panel.text
    assert telegram.panel_id == panel_id + 1
    await open_panel_review()
    assert telegram.last_api_method.text == "Просмотр уже открыт"
    assert telegram.panel_id == panel_id + 1
    assert await review.start_or_resume(77, other) is None
    decision = telegram.data("Интересно")
    current = await review.get_session(77)
    await telegram.send("Меню")
    assert telegram.panel.message_id == panel_id
    assert await review.get_session(77) == current
    start = telegram.data("Просмотреть объявления")
    await telegram.click(callback_data=decision, message_id=current["message_id"])
    assert (await ads.get(first.id)).review_status == ReviewStatus.INTERESTED
    assert "Задача 2" in telegram.panel.text
    await telegram.click("Завершить просмотр")
    assert await review.get_session(77) is None
    assert (await ads.get(second.id)).review_status == ReviewStatus.PENDING
    await open_panel_review()
    assert "1 из 2" in telegram.panel.text
    await telegram.click("Не интересно")
    assert (await ads.get(second.id)).review_status == ReviewStatus.NOT_INTERESTED
    assert "Задача 3" in telegram.panel.text and "2 из 2" in telegram.panel.text
    await telegram.click("Интересно")
    assert await review.get_session(77) is None
    await open_panel_review()
    assert telegram.last_api_method.text == "Нет непросмотренных объявлений"
    assert [item.id for item in await review.get_batch(hidden)] == [first.id]
    assert [item.id for item in await review.get_batch(other)] == [second.id]
    assert (await ads.get(third.id)).review_status == ReviewStatus.INTERESTED


@pytest.mark.asyncio
async def test_kwork_controls_persist(tmp_path):
    settings = Settings(_env_file=None, database_path=tmp_path / "kwork.sqlite3")
    await initialize_database(settings.database_path)
    service = AdminService(settings, AsyncMock())
    await service.load()
    telegram = Telegram(service)
    await telegram.send("/admin")
    await telegram.click("📡 Источники")
    await telegram.click("⚪ Kwork")
    assert "Первая страница" in telegram.panel.text
    await telegram.click("Включить")
    await telegram.click("⏱ Изменить интервал")
    await telegram.click("15 мин")
    restarted = AdminService(settings, AsyncMock())
    await restarted.load()
    assert restarted.snapshot.platforms["kwork"]
    assert restarted.snapshot.intervals["kwork"] == 900
    await telegram.click("◀ Назад")
    await telegram.click("Выключить")
    assert not service.snapshot.platforms["kwork"]


@pytest.mark.asyncio
async def test_panel_edits_apply_to_next_ad_only(tmp_path):
    path = tmp_path / "live-keywords.sqlite3"
    await initialize_database(path)
    service = AdminService(Settings(_env_file=None, database_path=path), AsyncMock())
    await service.load()
    telegram = Telegram(service)
    ads = SQLiteAdvertisementRepository(path)
    process = make_processor(service, ads)

    async def submit(title):
        ad = Advertisement(
            external_id=title, source_platform="fl_ru", source_name="FL",
            title=title, original_url="https://example.test", content_hash=title,
        )
        return [await ads.add(item) async for item in process(ad)]

    assert await submit("Дизайн") == [True]
    await telegram.send("/admin")
    await telegram.click("🔑 Ключевые слова")
    await telegram.click("➕ Добавить")
    await telegram.send("Бот\nPython")
    assert not await submit("Заработок")
    assert await submit("Создание ботов") == [True]
    await telegram.send("/admin")
    await telegram.click("🚫 Стоп-слова")
    await telegram.click("➕ Добавить")
    await telegram.send("парсер")
    assert not await submit("Python для парсеров")
    await telegram.click("➖ Удалить")
    await telegram.click("➖ парсер")
    await telegram.click("Удалить")
    assert await submit("Python для парсеров") == [True]
    saved = await ads.list_by_status(ReviewStatus.PENDING, limit=10)
    assert {ad.title for ad in saved} == {"Дизайн", "Создание ботов", "Python для парсеров"}
