"""Fixture-only checks for Kwork's disabled collector."""

import pytest

from freelance_monitor.errors import SourceUnavailableError
from freelance_monitor.kwork_collector import KworkCollector


def test_kwork_collector_exposes_its_source() -> None:
    collector = KworkCollector()

    assert collector.source.platform == "kwork"
    assert collector.source.name == "Kwork"


@pytest.mark.asyncio
async def test_collect_explains_why_kwork_is_unavailable() -> None:
    collector = KworkCollector()

    with pytest.raises(SourceUnavailableError) as exc_info:
        await anext(collector.collect())

    message = str(exc_info.value)
    assert "Terms of Service prohibit" in message
    assert "automated processes" in message
    assert "https://kwork.ru/terms_of_service" in message
