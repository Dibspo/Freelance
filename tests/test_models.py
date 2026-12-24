from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from freelance_monitor.models import Advertisement, NotificationBatch, ReviewStatus, Source


@pytest.fixture
def advertisement_data():
    return {
        "external_id": "123",
        "source_platform": "example",
        "source_name": "jobs",
        "title": "Python development",
        "original_url": "https://example.com/jobs/123",
        "content_hash": "sample-hash",
    }


def test_advertisement_defaults_and_identity(advertisement_data):
    first = Advertisement(**advertisement_data)
    second = Advertisement(**advertisement_data)
    assert first.id != second.id
    assert first.review_status is ReviewStatus.PENDING
    assert first.reviewed_at is None
    assert first.collected_at.tzinfo is UTC
    assert first.published_at is None
    assert first.budget is None
    assert first.currency is None


def test_utc_and_serialization(advertisement_data):
    timestamp = datetime(2026, 12, 23, 12, tzinfo=timezone(timedelta(hours=3)))
    advertisement = Advertisement(
        **advertisement_data,
        published_at=timestamp,
        collected_at=timestamp,
        reviewed_at=timestamp,
        review_status=ReviewStatus.INTERESTED,
        budget="100.25",
        currency="USD",
    )
    expected = datetime(2026, 12, 23, 9, tzinfo=UTC)
    for value in (advertisement.published_at, advertisement.collected_at,
                  advertisement.reviewed_at):
        assert value == expected
        assert value.tzinfo is UTC
    assert advertisement.budget == Decimal("100.25")
    assert Advertisement.model_validate_json(advertisement.model_dump_json()) == advertisement


@pytest.mark.parametrize("field", ["published_at", "collected_at", "reviewed_at"])
def test_reject_naive_timestamps(advertisement_data, field):
    with pytest.raises(ValidationError):
        Advertisement(**advertisement_data, **{field: datetime(2026, 12, 23)})


@pytest.mark.parametrize("overrides", [
    {"budget": "-1"},
    {"budget": "NaN"},
    {"title": " "},
    {"external_id": ""},
    {"review_status": "INVALID"},
    {"review_status": "INTERESTED"},
    {"reviewed_at": "2026-12-23T12:00:00Z"},
])
def test_invalid_advertisements(advertisement_data, overrides):
    with pytest.raises(ValidationError):
        Advertisement(**(advertisement_data | overrides))


def test_not_interested(advertisement_data):
    advertisement = Advertisement(
        **advertisement_data,
        review_status=ReviewStatus.NOT_INTERESTED,
        reviewed_at="2026-12-23T12:00:00Z",
    )
    assert advertisement.review_status is ReviewStatus.NOT_INTERESTED


def test_source():
    source = Source(platform="example", name=" jobs ")
    assert source.name == "jobs"
    assert source.enabled
    with pytest.raises(ValidationError):
        Source(platform="", name="jobs")


def test_batch(advertisement_data):
    advertisement = Advertisement(**advertisement_data)
    batch = NotificationBatch(
        advertisements=[advertisement], created_at="2026-12-23T12:00:00+03:00"
    )
    assert batch.advertisements == (advertisement,)
    assert batch.created_at == datetime(2026, 12, 23, 9, tzinfo=UTC)
    assert batch.created_at.tzinfo is UTC
    assert NotificationBatch.model_validate_json(batch.model_dump_json()) == batch
    with pytest.raises(ValidationError):
        NotificationBatch(advertisements=[])
    with pytest.raises(ValidationError):
        NotificationBatch(advertisements=[advertisement, advertisement])
    with pytest.raises(ValidationError):
        NotificationBatch(advertisements=[advertisement], created_at="2026-12-23T12:00:00")
