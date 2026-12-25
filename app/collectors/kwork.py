"""Collect one page of Kwork projects for the shared processing queue."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack

from kwork_projects import (
    KworkClient, ParseError, RetrievalError, Settings, deduplicate, parse_projects,
)
from pydantic import SecretStr

from ..errors import SourceUnavailableError
from ..models import Advertisement, Source
from ..processing import normalize_advertisement

logger = logging.getLogger(__name__)


class KworkCollector:
    """Keep the HTTP client and its retry deadlines across scheduled passes."""

    def __init__(self, source: Source | None = None, *, cookie: SecretStr | None = None):
        self._source = source or Source(platform="kwork", name="Kwork")
        self._settings = Settings(cookie=cookie) if cookie else Settings()
        self._resources = AsyncExitStack()
        self._client: KworkClient | None = None

    @property
    def source(self) -> Source:
        return self._source

    async def aclose(self) -> None:
        await self._resources.aclose()
        self._client = None

    async def collect(self) -> AsyncIterator[Advertisement]:
        if self._client is None:
            self._client = await self._resources.enter_async_context(KworkClient(self._settings))
        try:
            html = await self._client.fetch()
            parsed = await asyncio.to_thread(parse_projects, html)
        except RetrievalError as exc:
            raise SourceUnavailableError(f"Kwork request failed ({exc})") from None
        except ParseError:
            raise SourceUnavailableError("Kwork project list could not be parsed") from None

        if parsed.errors:
            logger.warning("Kwork data errors: %s", parsed.errors)
        projects, _ = deduplicate(parsed.projects)
        for project in projects:
            budget = project.desired_budget
            if budget is None:
                budget = project.maximum_budget
            yield normalize_advertisement(
                {
                    "external_id": str(project.id),
                    "title": project.title,
                    "description": project.description,
                    "original_url": str(project.url),
                    "budget": budget,
                    "currency": "RUB" if budget is not None else None,
                },
                self.source,
                collected_at=project.retrieved_at,
            )
