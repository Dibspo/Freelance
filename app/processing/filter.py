"""Deterministic relevance and age filtering for normalized ads."""

import asyncio
import re
from collections.abc import AsyncIterable, AsyncIterator, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any

from pydantic import BaseModel, ConfigDict, PositiveInt, ValidationError

from ..collectors.base import AdvertisementRepository
from ..models import Advertisement, Source
from .normalizer import normalize_advertisement, normalize_text


class ProcessingConfig(BaseModel):
    """Keyword and age rules applied consistently to every source."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    include_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    max_age_days: PositiveInt | None = None
    minimum_budget: Decimal | None = None


@lru_cache(maxsize=1)
def _russian_analyzer():
    from pymorphy3 import MorphAnalyzer

    return MorphAnalyzer(lang="ru")


@lru_cache(maxsize=16384)
def _lemma(word: str) -> str:
    return _russian_analyzer().parse(word)[0].normal_form


def _canonical_text(value: str, russian: bool) -> str:
    text = normalize_text(value).casefold()
    if not russian:
        return text
    return re.sub(r"\b[а-яё]{1,100}\b", lambda match: _lemma(match[0]), text)


@lru_cache(maxsize=32)
def _keyword_pattern(words: tuple[str, ...], russian: bool) -> re.Pattern | None:
    terms = [re.escape(_canonical_text(word, russian)) for word in words if word.strip()]
    if not terms:
        return None
    return re.compile(r"(?<!\w)(?:" + "|".join(terms) + r")(?!\w)")


@lru_cache(maxsize=32)
def _uses_russian(config: ProcessingConfig) -> bool:
    words = config.include_keywords + config.exclude_keywords
    return any(re.search("[а-яё]", word.casefold()) for word in words)


def _matches_keywords(ad: Advertisement, config: ProcessingConfig) -> bool:
    russian = _uses_russian(config)
    excludes = _keyword_pattern(config.exclude_keywords, russian)
    includes = _keyword_pattern(config.include_keywords, russian)
    if not includes and not excludes:
        return True
    # A phrase must fit inside one field.
    text = "\n".join(_canonical_text(field, russian) for field in (ad.title, ad.description))
    if excludes and excludes.search(text):
        return False
    return includes is None or includes.search(text) is not None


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
    collected_at: datetime | None = None,
) -> AsyncIterator[Advertisement]:
    """Yield valid, relevant, recent content once across all source records."""
    reference_time = (now or datetime.now(UTC)).astimezone(UTC)
    seen_hashes: set[str] = set()
    async for record in records:
        try:
            advertisement = normalize_advertisement(
                record, source, collected_at=collected_at or reference_time,
            )
        except (TypeError, ValueError, ValidationError):
            continue
        if advertisement.content_hash in seen_hashes:
            continue
        if _uses_russian(config):
            # Keep dictionary loading and morphology off the polling event loop.
            matches = await asyncio.to_thread(_matches_keywords, advertisement, config)
        else:
            matches = _matches_keywords(advertisement, config)
        if not matches:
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
