from collections.abc import AsyncIterator

import pytest

from freelance_monitor.interfaces import Collector
from freelance_monitor.models import Advertisement, Source


class ExampleCollector:
    source = Source(platform="example", name="jobs")

    async def collect(self) -> AsyncIterator[Advertisement]:
        yield Advertisement(
            external_id="123",
            source_platform=self.source.platform,
            source_name=self.source.name,
            title="Example job",
            original_url="https://example.com/jobs/123",
            content_hash="sample-hash",
        )


@pytest.mark.asyncio
async def test_collector_contract():
    collector: Collector = ExampleCollector()
    advertisements = [advertisement async for advertisement in collector.collect()]
    assert len(advertisements) == 1
    assert advertisements[0].source_name == collector.source.name
    assert advertisements[0].source_platform == collector.source.platform
