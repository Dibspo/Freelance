from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest

from freelance_monitor.database import SQLiteAdvertisementRepository, initialize_database
from freelance_monitor.models import ReviewStatus, Source
from freelance_monitor.processing import ProcessingConfig, process_advertisements


async def one_record(*, external_id: str, url: str) -> AsyncIterator[dict[str, str]]:
    yield {
        "external_id": external_id,
        "title": "Python API maintenance",
        "description": "Maintain a small service",
        "original_url": url,
    }


@pytest.mark.asyncio
async def test_reviewed_advertisement_is_not_yielded_again_from_another_source(tmp_path):
    path = tmp_path / "pipeline.sqlite3"
    await initialize_database(path)
    repository = SQLiteAdvertisementRepository(path)
    first_source = Source(platform="board-a", name="primary")
    second_source = Source(platform="board-b", name="secondary")
    config = ProcessingConfig(include_keywords=("python",))
    now = datetime(2026, 12, 24, tzinfo=UTC)

    first_pass = [
        item
        async for item in process_advertisements(
            one_record(external_id="a-1", url="https://a.example/1"),
            first_source,
            config,
            repository=repository,
            now=now,
        )
    ]
    assert len(first_pass) == 1
    assert await repository.add(first_pass[0]) is True
    reviewed = await repository.update_review(
        first_pass[0].id, ReviewStatus.INTERESTED, now
    )
    assert reviewed is not None

    second_pass = [
        item
        async for item in process_advertisements(
            one_record(external_id="b-2", url="https://b.example/2"),
            second_source,
            config,
            repository=repository,
            now=now,
        )
    ]
    assert second_pass == []
