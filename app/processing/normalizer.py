"""Normalize source records into the unified advertisement model."""

import re
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from ..models import Advertisement, Source
from .deduplicator import content_digest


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


__all__ = ["normalize_advertisement", "normalize_text"]
