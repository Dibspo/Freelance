"""Verify each source through the application worker and both review paths."""

import asyncio
import json
from contextlib import aclosing
from unittest.mock import AsyncMock

import pytest

from app.collectors.fl import FlCollector
from app.collectors.kwork import KworkCollector
from app.collectors.telegram import SQLiteTelegramCheckpointStore, TelegramCollector
from app.config import Settings
from app.database.connection import initialize_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.main import make_processor
from app.models import ReviewStatus, Source
from app.processing import normalize_advertisement
from app.services.admin import AdminService
from app.services.scheduler import process_queue
from test_telegram_collector import FakeClient, message


CASES = [
    ("JavaScript", "Frontend"),
    ("Заработок", "Любая работа"),
    ("Java", "Нужны парсеры"),
    ("Дизайн", "Новая страница"),
    ("Заказ", "Разработка Telegram-ботов"),
    ("JAVA", "Antispam"),
]


async def source_ads(platform, path, monkeypatch):
    if platform == "fl_ru":
        collector = FlCollector()
        items = "".join(
            f"<item><title>{title}</title><description>{body}</description>"
            f"<link>https://example.test/{i}</link></item>"
            for i, (title, body) in enumerate(CASES)
        )
        feed = f"<rss><channel>{items}</channel></rss>".encode()
        monkeypatch.setattr(collector, "_fetch_feed", lambda: feed)
        return [ad async for ad in collector.collect()]
    if platform == "telegram":
        history = [message(i, f"{title}\n{body}") for i, (title, body) in enumerate(CASES, 1)]
        client = FakeClient(history=history)
        monkeypatch.setattr("app.collectors.telegram.utils.get_peer_id", lambda entity: entity.chat_id)
        collector = TelegramCollector(client, ["@jobs"], SQLiteTelegramCheckpointStore(path))
        async with asyncio.timeout(5), aclosing(collector.collect()) as stream:
            return [await anext(stream) for _ in history]
    if platform == "kwork":
        rows = [
            {"id": i, "name": title, "description": body}
            for i, (title, body) in enumerate(CASES, 1)
        ]
        html = "<script>window.stateData=" + json.dumps({"wants": rows}) + ";</script>"
        monkeypatch.setattr("kwork_projects.KworkClient.fetch", AsyncMock(return_value=html))
        async with aclosing(KworkCollector()) as collector:
            return [ad async for ad in collector.collect()]
    # YouDo has only an unavailable-source adapter.
    return [
        normalize_advertisement(
            dict(external_id=str(i), title=title, description=body,
                 original_url=f"https://example.test/{i}"),
            Source(platform=platform, name=platform),
        )
        for i, (title, body) in enumerate(CASES)
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("platform", ["fl_ru", "telegram", "kwork", "youdo"])
async def test_source_keywords(platform, tmp_path, monkeypatch):
    path = tmp_path / "source.sqlite3"
    await initialize_database(path)
    settings = Settings(_env_file=None, database_path=path, processing={"include_keywords": []})
    admin = AdminService(settings, AsyncMock())
    await admin.load()
    await admin.add_keywords("include", ["бот", "java"])
    await admin.add_keywords("exclude", ["парсер", "spam"])
    restarted = AdminService(settings, AsyncMock())
    await restarted.load()
    ads = SQLiteAdvertisementRepository(path)
    review = ReviewRepository(path)
    queue = asyncio.Queue()
    for ad in await source_ads(platform, path, monkeypatch):
        assert ad.source_platform == platform
        await queue.put(ad)
    await queue.put(None)
    await process_queue(queue, ads, make_processor(restarted, ads), workers=1)
    pending = await ads.list_by_status(ReviewStatus.PENDING, limit=10)
    assert sorted(ad.title for ad in pending) == ["JAVA", "Заказ"]
    assert (await review.start_or_resume(77, None))[1] == pending[0]
    assert await review.review_size(77, None) == 2
    _, members = await review.create_batch(10, (77,))
    assert members == pending


@pytest.mark.asyncio
async def test_concurrent_sources_share_deduplication(tmp_path, monkeypatch):
    path = tmp_path / "combined.sqlite3"
    await initialize_database(path)
    admin = AdminService(Settings(_env_file=None, database_path=path), AsyncMock())
    await admin.load()
    await admin.add_keywords("include", ["бот", "java"])
    await admin.add_keywords("exclude", ["парсер"])
    sources = ("fl_ru", "telegram", "kwork")
    results = await asyncio.gather(*(source_ads(name, path, monkeypatch) for name in sources))
    queue = asyncio.Queue()
    for name, items in zip(sources, results, strict=True):
        assert len(items) == len(CASES)
        for ad in items:
            assert ad.source_platform == name
            await queue.put(ad)
    for _ in range(2):
        await queue.put(None)
    ads = SQLiteAdvertisementRepository(path)
    await process_queue(queue, ads, make_processor(admin, ads), workers=2)
    assert (await admin.stats("all")).total == 2
    _, members = await admin.reviews.create_batch(10, (77,))
    assert sorted(item.title for item in members) == ["JAVA", "Заказ"]
