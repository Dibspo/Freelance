"""Async contracts shared by future application components."""

from collections.abc import AsyncIterator
from typing import Protocol
from uuid import UUID

from ..models import Advertisement, ReviewStatus, Source, UtcDatetime


class Collector(Protocol):
    """One collection pass for a configured source.

    The caller owns scheduling, cancellation and any downstream buffering.
    """

    @property
    def source(self) -> Source: ...

    def collect(self) -> AsyncIterator[Advertisement]:
        """Yield normalized advertisements incrementally."""
        ...


class AdvertisementRepository(Protocol):
    """Persistence contract for a shared, coordinated write mechanism."""

    async def add(self, advertisement: Advertisement) -> bool:
        """Atomically insert; return False for an existing identity or content hash."""
        ...

    async def contains_content_hash(self, content_hash: str) -> bool:
        """Return whether content exists, regardless of its review status or source."""
        ...

    async def get(self, advertisement_id: UUID) -> Advertisement | None: ...

    async def get_by_source(
        self, source: Source, external_id: str
    ) -> Advertisement | None: ...

    async def list_by_status(
        self, status: ReviewStatus, *, limit: int
    ) -> tuple[Advertisement, ...]:
        """Return up to limit records, oldest collected first, with stable ties."""
        ...

    async def update_review(
        self,
        advertisement_id: UUID,
        status: ReviewStatus,
        reviewed_at: UtcDatetime | None,
    ) -> Advertisement | None:
        """Atomically update only review fields; return None for an unknown ID."""
        ...
