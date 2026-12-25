import asyncio
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.config import Settings
from app.database.connection import initialize_database, open_database
from app.database.repository import SQLiteAdvertisementRepository
from app.database.review import ReviewRepository
from app.models import Advertisement, ReviewStatus
from app.services.admin import AdminService, AdminValidationError


async def setup_service(tmp_path, *, validator=None, **settings_overrides):
    settings = Settings(
        _env_file=None, database_path=tmp_path / "admin.sqlite3", **settings_overrides
    )
    await initialize_database(settings.database_path)
    service = AdminService(settings, validator or AsyncMock(return_value=-10001))
    await service.load()
    return settings, service


def advertisement(collected_at=None, platform="fl_ru"):
    record_id = str(uuid4())
    return Advertisement(
        external_id=record_id,
        content_hash=record_id,
        source_platform=platform,
        source_name=platform,
        title="Python",
        original_url="https://example.test/advertisement",
        collected_at=collected_at or datetime.now(UTC),
    )


@pytest.mark.asyncio
async def test_migration_preserves_existing_advertisements(tmp_path):
    settings, _ = await setup_service(tmp_path)
    repository = SQLiteAdvertisementRepository(settings.database_path)
    ad = advertisement()
    await repository.add(ad)
    # Simulate the layout left by the preceding migration.
    async with open_database(settings.database_path) as db:
        for name in ("insert", "status", "delete"):
            await db.execute(f"DROP TRIGGER ads_{name}")
        await db.execute("DROP TABLE pending_review_ads")
        await db.execute("DROP TABLE ad_revision")
        await db.execute("DROP TABLE cleared_ads")
        await db.execute("ALTER TABLE batch_deliveries DROP COLUMN dismissed")
        await db.execute("DROP TABLE admin_settings")
        await db.execute("DROP TABLE admin_telegram_sources")
        await db.execute("DROP INDEX advertisements_collected_at")
        await db.execute("DELETE FROM schema_migrations WHERE version>=5")
        await db.commit()
    await initialize_database(settings.database_path)
    await initialize_database(settings.database_path)
    async with open_database(settings.database_path) as db:
        async with db.execute("SELECT version FROM schema_migrations ORDER BY version") as cursor:
            assert [row[0] for row in await cursor.fetchall()] == [1, 2, 3, 4, 5, 6, 7]
    assert await repository.get(ad.id) == ad


@pytest.mark.asyncio
async def test_keyword_edits_and_reopen_use_sqlite_values(tmp_path):
    settings, service = await setup_service(
        tmp_path, processing={"include_keywords": ("  PYTHON  ",), "exclude_keywords": ("test",)},
    )
    assert service.snapshot.include_keywords == ("python",)
    assert await service.add_keywords("include", ["python", "  Web   DEV  ", "web dev"]) == 1
    assert await service.add_keywords("exclude", ["TEST", "Спам", "    "]) == 1
    assert await service.remove_keyword("exclude", "спам")
    assert not await service.remove_keyword("exclude", "спам")
    assert await service.remove_keyword("include", "WEB DEV")
    assert await service.remove_keyword("include", "python")
    await service.set_setting("minimum_budget", "10,25")
    await service.set_setting("max_age_days", 4)
    await service.set_setting("notification_interval", 60)
    await service.set_interval("fl_ru", 120)
    await service.set_platform("fl_ru", False)

    restarted = AdminService(settings, AsyncMock())
    await restarted.load()
    assert restarted.snapshot == service.snapshot
    assert restarted.snapshot.include_keywords == ()
    assert restarted.snapshot.exclude_keywords == ("test",)
    assert restarted.snapshot.max_age_days == 4
    assert restarted.snapshot.minimum_budget == Decimal("10.25")
    assert restarted.snapshot.notification_interval == 60
    assert restarted.snapshot.intervals["fl_ru"] == 120
    assert not restarted.snapshot.platforms["fl_ru"]
    await restarted.set_setting("minimum_budget", None)
    assert restarted.snapshot.minimum_budget is None


@pytest.mark.asyncio
async def test_runtime_changes_wake_all_waiters_and_never_lose_earlier_change(tmp_path):
    _, service = await setup_service(tmp_path)
    original = service.snapshot
    first = asyncio.create_task(service.wait_for_change(original))
    second = asyncio.create_task(service.wait_for_change(original))
    await asyncio.sleep(0)
    await service.set_interval("fl_ru", 47)
    assert (await asyncio.wait_for(first, 1)).intervals["fl_ru"] == 47
    assert (await asyncio.wait_for(second, 1)).intervals["fl_ru"] == 47
    assert await asyncio.wait_for(service.wait_for_change(original), 1) is service.snapshot
    current = service.snapshot
    await service.set_interval("fl_ru", 47)
    assert service.snapshot is current


@pytest.mark.asyncio
async def test_telegram_source_access_duplicate_toggle_delete_and_persist(tmp_path):
    async def resolve(peer):
        if peer in {"@existing", "@alias"}:
            return -10001
        if peer == "-10002":
            return -10002
        if peer == "@other":
            return -10003
        raise OSError("fixture: unavailable")

    settings, service = await setup_service(
        tmp_path, validator=resolve, telegram_sources=("@existing",)
    )
    with pytest.raises(AdminValidationError):
        await service.add_telegram_peer("@EXISTING")
    with pytest.raises(AdminValidationError):
        await service.add_telegram_peer("@alias")
    with pytest.raises(AdminValidationError):
        await service.add_telegram_peer("@inaccessible")
    with pytest.raises(AdminValidationError):
        await service.add_telegram_peer("https://t.me/+invite")
    with pytest.raises(AdminValidationError):
        await service.add_telegram_peer("12345")
    with pytest.raises(AdminValidationError):
        await service.set_platform("youdo", True)
    await service.set_platform("telegram", True)
    assert service.snapshot.platforms["telegram"]
    added = await service.add_telegram_peer("-10002")
    assert added.enabled
    await service.set_telegram_peer_enabled(added.id, False)
    assert not service.snapshot.telegram_sources[-1].enabled
    await service.set_telegram_peer_enabled(added.id, True)
    assert service.snapshot.telegram_sources[-1].enabled
    assert await service.remove_telegram_peer(added.id)
    assert not await service.remove_telegram_peer(added.id)
    current = await service.add_telegram_peer("@other")
    assert current.id > added.id
    restored = AdminService(settings, resolve)
    await restored.load()
    assert restored.snapshot.telegram_sources[-1] == current


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("not_a_setting", "env"),
        ("notification_interval", 0),
        ("notification_interval", True),
        ("notification_interval", 700_000),
        ("max_age_days", -1),
        ("max_age_days", 10_000_000),
        ("minimum_budget", "NaN"),
        ("minimum_budget", "-10"),
        ("minimum_budget", "1.001"),
        ("minimum_budget", "1000000001"),
    ],
)
@pytest.mark.asyncio
async def test_invalid_settings_preserve_snapshot(tmp_path, key, value):
    _, service = await setup_service(tmp_path)
    original = service.snapshot
    with pytest.raises(AdminValidationError):
        await service.set_setting(key, value)
    assert service.snapshot is original


@pytest.mark.asyncio
async def test_ad_pagination_and_cas_compatible_with_batch_review(tmp_path):
    settings, service = await setup_service(tmp_path)
    repository = SQLiteAdvertisementRepository(settings.database_path)
    review = ReviewRepository(settings.database_path)
    assert await service.ad_page(ReviewStatus.INTERESTED, 1) == (None, 0, 0)
    first = advertisement(datetime.now(UTC) - timedelta(minutes=1))
    second = advertisement()
    await repository.add(first)
    await repository.add(second)
    assert await service.ad_page(ReviewStatus.PENDING, 0) == (second, 2, 0)
    assert await service.ad_page(ReviewStatus.PENDING, 99) == (first, 2, 1)

    batch_id, _ = await review.create_batch(3, (42,))
    assert await review.start_or_resume(42, batch_id) == (1, first)
    assert await service.change_status(first.id, ReviewStatus.PENDING, ReviewStatus.NOT_INTERESTED)
    assert not await review.update_review(42, str(first.id), ReviewStatus.INTERESTED)
    assert not await service.change_status(first.id, ReviewStatus.PENDING, ReviewStatus.INTERESTED)
    rejected = await repository.get(first.id)
    assert rejected.reviewed_at is not None
    assert await review.start_or_resume(42, batch_id) == (2, second)
    assert await service.change_status(first.id, ReviewStatus.NOT_INTERESTED, ReviewStatus.PENDING)
    assert not await service.change_status(first.id, ReviewStatus.NOT_INTERESTED, ReviewStatus.PENDING)
    assert await repository.get(first.id) == first
    assert await review.create_batch(3, (42,)) is None


@pytest.mark.asyncio
async def test_period_statistics_and_empty_db(tmp_path):
    settings, _ = await setup_service(tmp_path)
    service = AdminService(settings, AsyncMock(), timezone=timezone(timedelta(hours=3)))
    await service.load()
    assert (await service.stats("all")).by_source == {}

    now = datetime(2026, 12, 25, 16, tzinfo=UTC)
    repository = SQLiteAdvertisementRepository(settings.database_path)
    recent = advertisement(now - timedelta(hours=24), "telegram")
    previous_week = advertisement(now - timedelta(hours=24, seconds=1))
    previous_month = advertisement(now - timedelta(days=8))
    older = advertisement(now - timedelta(days=31))
    for ad in (recent, previous_week, previous_month, older):
        await repository.add(ad)
    assert await service.change_status(recent.id, ReviewStatus.PENDING, ReviewStatus.INTERESTED)
    assert await service.change_status(previous_week.id, ReviewStatus.PENDING, ReviewStatus.NOT_INTERESTED)
    day = await service.stats("day", now=now)
    assert (day.total, day.unique, day.interested, day.rejected, day.pending) == (1, 1, 1, 0, 0)
    assert day.by_source == {"telegram": 1}
    week = await service.stats("week", now=now)
    assert week.by_source == {"telegram": 1, "fl_ru": 1}
    assert week.rejected == 1
    assert (await service.stats("month", now=now)).total == 3
    assert (await service.stats("all", now=now)).total == 4


@pytest.mark.asyncio
async def test_clear_serializes_collection_and_preserves_history(tmp_path):
    settings, service = await setup_service(tmp_path)
    ads = SQLiteAdvertisementRepository(settings.database_path)
    old, fresh = advertisement(), advertisement()
    assert await ads.add(old)
    revision = (await service.stats("all")).revision
    result, inserted = await asyncio.gather(service.clear_ads(revision), ads.add(fresh))
    assert inserted and await ads.get(fresh.id) == fresh
    if result is None:
        # Collection won the race. A stale confirmation must leave both rows intact.
        assert await ads.get(old.id) == old
        assert await service.clear_ads((await service.stats("all")).revision) == []
    assert await ads.get(old.id) is None
    assert await ads.contains_content_hash(old.content_hash)
    for field in ("content_hash", "external_id", "id"):
        duplicate = advertisement().model_copy(update={field: getattr(old, field)})
        assert not await ads.add(duplicate)
    assert await ads.add(advertisement())
