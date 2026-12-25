"""Concurrent source collection with per-source failures kept independent."""

import asyncio
from contextlib import aclosing
from unittest.mock import AsyncMock

import pytest
from kwork_projects import KworkClient, RetrievalError

from app.errors import SourceUnavailableError
from app.collectors.fl import FlCollector
from app.collectors.kwork import KworkCollector
from app.collectors.youdo import YouDoCollector


@pytest.mark.asyncio
async def test_collectors_run_concurrently_and_isolate_unavailable_sources(monkeypatch):
    feed = b"""<rss version="2.0"><channel><item>
      <title>Fixture job</title>
      <link>https://www.fl.ru/projects/fixture-42/</link>
      <guid>fixture-42</guid>
      <pubDate>Wed, 24 Dec 2025 12:30:00 +0300</pubDate>
    </item></channel></rss>"""
    fl = FlCollector()
    monkeypatch.setattr(fl, "_fetch_feed", lambda: feed)
    monkeypatch.setattr(KworkClient, "fetch", AsyncMock(side_effect=RetrievalError("network_error")))

    async def collect_one(collector):
        try:
            return [item async for item in collector.collect()]
        except SourceUnavailableError as exc:
            return exc

    async with aclosing(KworkCollector()) as kwork:
        collectors = (fl, kwork, YouDoCollector())
        results = await asyncio.gather(*(collect_one(item) for item in collectors))

    assert len(results[0]) == 1
    assert results[0][0].external_id == "fixture-42"
    assert isinstance(results[1], SourceUnavailableError)
    assert "network_error" in str(results[1])
    assert isinstance(results[2], SourceUnavailableError)
    assert "youdo.com/robots.txt" in str(results[2])
