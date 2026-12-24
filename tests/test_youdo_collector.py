"""Fixture-only checks for YouDo's disabled collector."""

import pytest

from freelance_monitor.errors import SourceUnavailableError
from freelance_monitor.youdo_collector import YouDoCollector


def test_youdo_collector_exposes_its_source() -> None:
    collector = YouDoCollector()

    assert collector.source.platform == "youdo"
    assert collector.source.name == "YouDo"


@pytest.mark.asyncio
async def test_collect_explains_why_youdo_is_unavailable() -> None:
    collector = YouDoCollector()

    with pytest.raises(SourceUnavailableError) as exc_info:
        await anext(collector.collect())

    message = str(exc_info.value)
    assert "no documented public task-listing API or feed" in message
    assert "robots.txt disallows /jobs and query-string URLs" in message
    assert "https://youdo.com/robots.txt" in message
    assert "https://youdo.com/terms" in message
