"""Kwork collection status.

Kwork's published terms prohibit automated collection, so this module does
not make network requests or attempt to read listings.
"""

from collections.abc import AsyncIterator

from ..errors import SourceUnavailableError
from ..models import Advertisement, Source


class KworkCollector:
    """Represent Kwork as unavailable until an authorized feed is offered."""

    _REASON = (
        "Kwork collection is unavailable: Kwork's Terms of Service prohibit "
        "robots, spiders, or other automated processes used to extract, copy, "
        "or collect information or data. No official authorized interface for "
        "public project listings was identified. See "
        "https://kwork.ru/terms_of_service."
    )

    def __init__(self, source: Source | None = None) -> None:
        self._source = source or Source(platform="kwork", name="Kwork")

    @property
    def source(self) -> Source:
        return self._source

    async def collect(self) -> AsyncIterator[Advertisement]:
        """Raise without accessing Kwork because automated collection is barred."""
        raise SourceUnavailableError(self._REASON)
        # Keep this an async generator to satisfy Collector's AsyncIterator contract.
        yield  # pragma: no cover
