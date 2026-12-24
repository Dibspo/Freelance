from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

import aiosqlite
import pytest

from freelance_monitor.database import SQLiteAdvertisementRepository, initialize_database, open_database
from freelance_monitor.models import Advertisement, ReviewStatus, Source


def make_advertisement(**overrides):
    values = {
        "external_id": "ext-1",
        "source_platform": "example",
        "source_name": "jobs",
        "title": "Python work",
        "description": "Build a tool",
        "original_url": "https://example.test/job/1",
        "budget": Decimal("125.50"),
        "currency": "USD",
        "published_at": datetime(2026, 12, 20, tzinfo=UTC),
        "content_hash": "abc123",
    }
    values.update(overrides)
    return Advertisement(**values)


@pytest.mark.asyncio
async def test_migration_is_versioned_and_idempotent(tmp_path):
    path = tmp_path / "db.sqlite3"
    await initialize_database(path)
    await initialize_database(path)
    async with open_database(path) as connection:
        async with connection.execute("SELECT version FROM schema_migrations") as cursor:
            assert [row[0] for row in await cursor.fetchall()] == [1, 2, 3]


@pytest.mark.asyncio
async def test_repository_round_trip_and_source_identity_deduplication(tmp_path):
    path = tmp_path / "db.sqlite3"
    await initialize_database(path)
    repository = SQLiteAdvertisementRepository(path)
    advertisement = make_advertisement()

    assert await repository.add(advertisement) is True
    assert await repository.add(
        make_advertisement(id=uuid4(), title="Updated title", content_hash="different")
    ) is False
    with pytest.raises(aiosqlite.IntegrityError):
        await repository.add(
            make_advertisement(
                id=advertisement.id, external_id="different", content_hash="different-2"
            )
        )
    assert await repository.get(advertisement.id) == advertisement
    assert await repository.get_by_source(Source(platform="example", name="jobs"), "ext-1") == advertisement
    assert await repository.list_by_status(ReviewStatus.PENDING, limit=10) == (advertisement,)


@pytest.mark.asyncio
async def test_review_update_is_atomic_and_persists(tmp_path):
    path = tmp_path / "db.sqlite3"
    await initialize_database(path)
    repository = SQLiteAdvertisementRepository(path)
    advertisement = make_advertisement()
    assert await repository.add(advertisement)

    reviewed_at = datetime(2026, 12, 24, tzinfo=UTC)
    updated = await repository.update_review(
        advertisement.id, ReviewStatus.INTERESTED, reviewed_at
    )
    assert updated is not None
    assert updated.review_status is ReviewStatus.INTERESTED
    assert updated.reviewed_at == reviewed_at
    assert await repository.contains_content_hash(advertisement.content_hash) is True
    assert await repository.list_by_status(ReviewStatus.PENDING, limit=1) == ()
    assert await repository.get(uuid4()) is None
    assert await repository.update_review(uuid4(), ReviewStatus.PENDING, None) is None


@pytest.mark.asyncio
async def test_content_hash_deduplicates_across_sources_including_reviewed_rows(tmp_path):
    path = tmp_path / "db.sqlite3"
    await initialize_database(path)
    repository = SQLiteAdvertisementRepository(path)
    advertisement = make_advertisement()
    assert await repository.add(advertisement)
    assert await repository.update_review(
        advertisement.id, ReviewStatus.NOT_INTERESTED, datetime(2026, 12, 24, tzinfo=UTC)
    )

    duplicate_from_another_source = make_advertisement(
        id=uuid4(),
        external_id="other-id",
        source_platform="another-platform",
        source_name="another-source",
    )
    assert await repository.contains_content_hash(advertisement.content_hash)
    assert await repository.add(duplicate_from_another_source) is False
    assert await repository.get(duplicate_from_another_source.id) is None


@pytest.mark.asyncio
async def test_migration_refuses_legacy_cross_source_duplicates_without_deleting_rows(tmp_path):
    path = tmp_path / "db.sqlite3"
    await initialize_database(path)
    repository = SQLiteAdvertisementRepository(path)
    original = make_advertisement()
    assert await repository.add(original)

    async with open_database(path) as connection:
        await connection.execute("DROP INDEX advertisements_content_hash_unique")
        await connection.execute("DELETE FROM schema_migrations WHERE version > 1")
        await connection.commit()
    assert await repository.add(
        make_advertisement(
            id=uuid4(),
            external_id="legacy-duplicate",
            source_platform="another-platform",
            content_hash=original.content_hash,
        )
    )

    with pytest.raises(RuntimeError, match="Resolve the duplicate rows manually"):
        await initialize_database(path)
    async with open_database(path) as connection:
        async with connection.execute(
            "SELECT COUNT(*) FROM advertisements WHERE content_hash = ?",
            (original.content_hash,),
        ) as cursor:
            assert (await cursor.fetchone())[0] == 2


@pytest.mark.asyncio
async def test_repository_rejects_nonpositive_list_limit(tmp_path):
    repository = SQLiteAdvertisementRepository(tmp_path / "db.sqlite3")
    with pytest.raises(ValueError, match="limit must be positive"):
        await repository.list_by_status(ReviewStatus.PENDING, limit=0)
