"""Deterministic advertisement normalization and filtering."""

import hashlib
import json
import re
import unicodedata
from collections.abc import AsyncIterable, AsyncIterator, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, PositiveInt, ValidationError

from .interfaces import AdvertisementRepository
from .models import Advertisement, Source


class ProcessingConfig(BaseModel):
    """Keyword and age rules applied consistently to every source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    include_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    max_age_days: PositiveInt | None = None


def normalize_text(value: object, *, required: bool = False) -> str:
    """Normalize Unicode and whitespace while retaining readable casing."""
    if value is None:
        value = ""
    if not isinstance(value, str):
        value = str(value)
    normalized = unicodedata.normalize("NFKC", value)
    normalized = re.sub(r"\s+", " ", normalized).strip()
    if required and not normalized:
        raise ValueError("required text is empty after normalization")
    return normalized


def content_digest(title: str, description: str) -> str:
    """Hash normalized textual content independently of its source and URL."""
    canonical = json.dumps(
        [normalize_text(title).casefold(), normalize_text(description).casefold()],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def normalize_advertisement(
    record: Mapping[str, Any],
    source: Source,
    *,
    collected_at: datetime | None = None,
) -> Advertisement:
    """Convert a source record into a validated platform-neutral advertisement."""
    title = normalize_text(record.get("title"), required=True)
    description = normalize_text(record.get("description", ""))
    return Advertisement(
        external_id=record.get("external_id"),
        source_platform=source.platform,
        source_name=source.name,
        title=title,
        description=description,
        original_url=normalize_text(record.get("original_url"), required=True),
        budget=record.get("budget"),
        currency=(normalize_text(record["currency"]) or None)
        if record.get("currency") is not None
        else None,
        published_at=record.get("published_at"),
        collected_at=collected_at or datetime.now(UTC),
        content_hash=content_digest(title, description),
    )


def _matches_keywords(advertisement: Advertisement, config: ProcessingConfig) -> bool:
    text = f"{advertisement.title}\n{advertisement.description}".casefold()
    includes = tuple(keyword.strip().casefold() for keyword in config.include_keywords if keyword.strip())
    excludes = tuple(keyword.strip().casefold() for keyword in config.exclude_keywords if keyword.strip())
    if includes and not any(keyword in text for keyword in includes):
        return False
    return not any(keyword in text for keyword in excludes)


def _is_recent(
    advertisement: Advertisement,
    config: ProcessingConfig,
    now: datetime,
) -> bool:
    if config.max_age_days is None or advertisement.published_at is None:
        return True
    return advertisement.published_at >= now - timedelta(days=config.max_age_days)


async def process_advertisements(
    records: AsyncIterable[Mapping[str, Any]],
    source: Source,
    config: ProcessingConfig,
    *,
    repository: AdvertisementRepository | None = None,
    now: datetime | None = None,
) -> AsyncIterator[Advertisement]:
    """Yield valid, relevant, recent content once across all source records.

    Missing publication dates are retained. Malformed individual source records are
    skipped; persistence errors are allowed to propagate to the caller.
    """
    reference_time = (now or datetime.now(UTC)).astimezone(UTC)
    seen_hashes: set[str] = set()
    async for record in records:
        try:
            advertisement = normalize_advertisement(record, source, collected_at=reference_time)
        except (TypeError, ValueError, ValidationError):
            continue
        if advertisement.content_hash in seen_hashes:
            continue
        if not _matches_keywords(advertisement, config):
            continue
        if not _is_recent(advertisement, config, reference_time):
            continue
        seen_hashes.add(advertisement.content_hash)
        if repository is not None and await repository.contains_content_hash(advertisement.content_hash):
            continue
        yield advertisement
