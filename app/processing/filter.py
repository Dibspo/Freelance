"""Deterministic relevance and age filtering for normalized ads."""

from collections.abc import AsyncIterable, AsyncIterator, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, PositiveInt, ValidationError

from ..collectors.base import AdvertisementRepository
from ..models import Advertisement, Source
from .normalizer import normalize_advertisement


class ProcessingConfig(BaseModel):
    """Keyword and age rules applied consistently to every source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    include_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    max_age_days: PositiveInt | None = None
    minimum_budget: Decimal | None = None


def _matches_keywords(advertisement: Advertisement, config: ProcessingConfig) -> bool:
    text = f"{advertisement.title}\n{advertisement.description}".casefold()
    includes = tuple(keyword.strip().casefold() for keyword in config.include_keywords if keyword.strip())
    excludes = tuple(keyword.strip().casefold() for keyword in config.exclude_keywords if keyword.strip())
    if includes and not any(keyword in text for keyword in includes):
        return False
    return not any(keyword in text for keyword in excludes)


def _is_recent(advertisement: Advertisement, config: ProcessingConfig, now: datetime) -> bool:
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
    """Yield valid, relevant, recent content once across all source records."""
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
        if config.minimum_budget is not None and (
            advertisement.budget is None or advertisement.budget < config.minimum_budget
        ):
            continue
        seen_hashes.add(advertisement.content_hash)
        if repository is not None and await repository.contains_content_hash(advertisement.content_hash):
            continue
        yield advertisement


__all__ = ["ProcessingConfig", "process_advertisements"]
