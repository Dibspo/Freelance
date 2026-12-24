"""YouDo collection status.

YouDo does not document a public task-listing API or feed. Its published
robots.txt also disallows ``/jobs`` and query-string URLs for all crawlers.
This module therefore avoids making requests to listing pages or private APIs.
"""

from collections.abc import AsyncIterator

from ..errors import SourceUnavailableError
from ..models import Advertisement, Source


class YouDoCollector:
    """Represent YouDo as unavailable until an authorized public feed exists."""

    _REASON = (
        "YouDo collection is unavailable: no documented public task-listing "
        "API or feed was identified. YouDo's robots.txt disallows /jobs and "
        "query-string URLs for all crawlers, and the YouDo Business API is "
        "documented for managing a company's projects, tasks, and payouts, "
        "not searching the public task market. See https://youdo.com/robots.txt, "
        "https://youdo.com/terms, and https://b2b.youdo.com/tariffs."
    )

    def __init__(self, source: Source | None = None) -> None:
        self._source = source or Source(platform="youdo", name="YouDo")

    @property
    def source(self) -> Source:
        return self._source

    async def collect(self) -> AsyncIterator[Advertisement]:
        """Raise without accessing YouDo because no permitted listing interface is documented."""
        raise SourceUnavailableError(self._REASON)
        # Keep this an async generator to satisfy Collector's AsyncIterator contract.
        yield  # pragma: no cover
