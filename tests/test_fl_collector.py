"""Fixture-only tests for FL.ru RSS collection."""

from datetime import UTC, datetime

import pytest

from freelance_monitor.errors import SourceUnavailableError
from freelance_monitor.fl_collector import FlCollector
from freelance_monitor.processing import content_digest


RSS_FIXTURE = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <item>
    <title>Build a small website</title>
    <description>Need a responsive landing page</description>
    <link>https://www.fl.ru/projects/12345/</link>
    <guid>project-12345</guid>
    <pubDate>Wed, 24 Dec 2025 12:30:00 +0300</pubDate>
  </item>
  <item>
    <title>Second listing</title>
    <link>https://www.fl.ru/projects/67890/</link>
  </item>
  <item>
    <title>Duplicate identifier</title>
    <description>Repeat to validate de-duplication</description>
    <link>https://www.fl.ru/projects/duplicate/</link>
    <guid>project-12345</guid>
  </item>
  <item><description>Missing required title and link</description></item>
</channel></rss>"""


def test_fl_collector_exposes_its_source() -> None:
    collector = FlCollector()

    assert collector.source.platform == "fl_ru"
    assert collector.source.name == "FL.ru"


@pytest.mark.asyncio
async def test_collect_parses_fields_optional_values_and_deduplicates(monkeypatch) -> None:
    collector = FlCollector()
    monkeypatch.setattr(collector, "_fetch_feed", lambda: RSS_FIXTURE)

    advertisements = [item async for item in collector.collect()]

    assert len(advertisements) == 2
    first, second = advertisements
    assert first.external_id == "project-12345"
    assert first.title == "Build a small website"
    assert first.description == "Need a responsive landing page"
    assert first.original_url == "https://www.fl.ru/projects/12345/"
    assert first.published_at == datetime(2025, 12, 24, 9, 30, tzinfo=UTC)
    assert first.content_hash == content_digest(first.title, first.description)
    assert second.external_id == "https://www.fl.ru/projects/67890/"
    assert second.description == ""
    assert second.published_at is None


@pytest.mark.asyncio
async def test_collect_reports_feed_failure(monkeypatch) -> None:
    collector = FlCollector()

    def fail_fetch() -> bytes:
        raise OSError("temporary connection failure")

    monkeypatch.setattr(collector, "_fetch_feed", fail_fetch)
    with pytest.raises(SourceUnavailableError, match="temporary connection failure"):
        await anext(collector.collect())


@pytest.mark.asyncio
async def test_collect_reports_invalid_xml(monkeypatch) -> None:
    collector = FlCollector()
    monkeypatch.setattr(collector, "_fetch_feed", lambda: b"<rss>")

    with pytest.raises(SourceUnavailableError, match="invalid"):
        await anext(collector.collect())
