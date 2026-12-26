import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from app.models import Advertisement, Source
from app.services.runtime import run_platform
from app.services.scheduler import process_queue


def advertisement(number: int = 1) -> Advertisement:
    return Advertisement(
        external_id=str(number),
        source_platform="fixture",
        source_name="fixture",
        title="Fixture",
        original_url=f"https://example.test/{number}",
        content_hash=f"fixture-{number}",
        collected_at=datetime.now(UTC),
    )


async def schedule(collector, queue):
    async def unchanged(snapshot):
        await asyncio.Future()

    admin = SimpleNamespace(
        snapshot=SimpleNamespace(platforms={"fixture": True}, intervals={"fixture": 0.05}),
        wait_for_change=unchanged,
    )
    await run_platform(admin, "fixture", collector, queue)


class FixtureCollector:
    source = Source(platform="fixture", name="Fixture")

    def __init__(self):
        self.active = 0
        self.maximum_active = 0
        self.calls = 0

    async def collect(self):
        self.active += 1
        self.maximum_active = max(self.maximum_active, self.active)
        self.calls += 1
        await asyncio.sleep(0)
        self.active -= 1
        yield advertisement(self.calls)


@pytest.mark.asyncio
async def test_collection_cycles_do_not_overlap_and_stop_cleanly():
    collector = FixtureCollector()
    queue = asyncio.Queue(maxsize=1)
    task = asyncio.create_task(schedule(collector, queue))

    first = await queue.get()
    queue.task_done()
    second = await queue.get()
    queue.task_done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert first.external_id == "1"
    assert second.external_id == "2"
    assert collector.maximum_active == 1


@pytest.mark.asyncio
async def test_failed_collector_waits_then_retries_without_stopping():
    class FlakyCollector(FixtureCollector):
        async def collect(self):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("fixture failure")
            yield advertisement(self.calls)

    collector = FlakyCollector()
    queue = asyncio.Queue(maxsize=1)
    task = asyncio.create_task(schedule(collector, queue))
    result = await asyncio.wait_for(queue.get(), timeout=1)
    queue.task_done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert collector.calls == 2
    assert result.external_id == "2"


@pytest.mark.asyncio
async def test_processing_workers_are_bounded_and_mark_queue_done():
    queue = asyncio.Queue(maxsize=3)
    for number in range(3):
        await queue.put(advertisement(number))

    handled = []
    active = 0
    max_active = 0

    async def process(ad):
        nonlocal active, max_active
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0)
        handled.append(ad.external_id)
        active -= 1
        yield ad

    class Repository:
        async def add(self, ad):
            return True

    worker = asyncio.create_task(process_queue(queue, Repository(), process, workers=2))
    await queue.join()
    await queue.put(None)
    await queue.put(None)
    await worker

    assert sorted(handled) == ["0", "1", "2"]
    assert max_active <= 2
    assert queue.empty()
