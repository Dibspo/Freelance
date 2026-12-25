"""Offline checks for the Kwork adapter and shared pipeline."""

import json
from contextlib import aclosing
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from kwork_projects import KworkClient

from app.collectors.kwork import KworkCollector
from app.config import Settings
from app.database.connection import initialize_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.errors import SourceUnavailableError
from app.main import make_processor
from app.services.admin import AdminService


def page(*rows):
    return "<script>window.stateData=" + json.dumps({"wants": rows}) + ";</script>"


@pytest.mark.asyncio
async def test_kwork_general_page_and_cleanup(monkeypatch):
    html = page(
        {"id": 15, "name": "Build API", "description": "<b>Python</b>",
         "priceLimit": "500.50", "possiblePriceLimit": 1000},
        {"id": 15, "name": "Duplicate"},
        {"id": 16, "name": "Design", "possiblePriceLimit": 800},
        {"id": 17, "name": "Unknown price"},
        {"id": 18, "name": "Free", "priceLimit": 0, "possiblePriceLimit": 300},
        {"id": 0, "name": "Invalid"},
    )

    async def respond(request):
        assert str(request.url) == "https://kwork.ru/projects"
        assert "cookie" not in request.headers
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    factory = Mock(return_value=client)
    monkeypatch.setattr("kwork_projects.transport.httpx.AsyncClient", factory)
    async with aclosing(KworkCollector()) as collector:
        ads = [item async for item in collector.collect()]
        assert collector.source.platform == "kwork"
        assert collector.source.name == "Kwork"
        assert [item.external_id for item in ads] == ["15", "16", "17", "18"]
        assert [item.budget for item in ads] == [500.5, 800, None, 0]
        assert ads[0].currency == "RUB"
        assert ads[0].description == "Python"
        assert ads[0].original_url == "https://kwork.ru/projects/15/view"
        assert ads[0].published_at is None
        monkeypatch.setattr(KworkClient, "fetch", AsyncMock(return_value=page()))
        assert [item async for item in collector.collect()] == []
        factory.assert_called_once()
    assert client.is_closed


@pytest.mark.asyncio
async def test_malformed_page_is_not_an_empty_result(monkeypatch):
    monkeypatch.setattr(KworkClient, "fetch", AsyncMock(return_value="<html>Login</html>"))
    async with aclosing(KworkCollector()) as collector:
        with pytest.raises(SourceUnavailableError):
            await anext(collector.collect())


@pytest.mark.asyncio
async def test_kwork_budget_duplicates_and_clear(tmp_path, monkeypatch):
    path = tmp_path / "jobs.sqlite3"
    await initialize_database(path)
    admin = AdminService(Settings(_env_file=None, database_path=path), AsyncMock())
    await admin.load()
    await admin.set_setting("minimum_budget", 500)
    ads = SQLiteAdvertisementRepository(path)
    review = ReviewRepository(path)
    process = make_processor(admin, ads)
    html = page(
        {"id": 1, "name": "Cheap", "priceLimit": 200, "possiblePriceLimit": 900},
        {"id": 2, "name": "Project", "possiblePriceLimit": 500},
    )
    monkeypatch.setattr(KworkClient, "fetch", AsyncMock(return_value=html))
    async with aclosing(KworkCollector()) as collector:
        async def run_pass():
            inserted = []
            async for raw in collector.collect():
                async for item in process(raw):
                    assert item.collected_at == raw.collected_at
                    if await ads.add(item):
                        inserted.append(item.external_id)
            return inserted

        assert await run_pass() == ["2"]
        assert await run_pass() == []
        assert (await admin.stats("all")).by_source == {"kwork": 1}
        _, members = await review.create_batch(10, (77,))
        assert [ad.external_id for ad in members] == ["2"]
        assert await admin.clear_ads((await admin.stats("all")).revision) == []
        assert await run_pass() == []
