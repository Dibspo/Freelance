"""Collector for FL.ru's publicly advertised RSS listing feed."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
import ssl
from urllib.error import URLError
from urllib.request import HTTPSHandler, ProxyHandler, Request, build_opener
from xml.etree import ElementTree

import certifi

from ..errors import SourceUnavailableError
from ..models import Advertisement, Source
from ..processing import normalize_advertisement


DEFAULT_FEED_URL = "https://www.fl.ru/rss/all.xml"


class FlCollector:
    """Read one public FL.ru RSS feed pass without accessing listing pages."""

    def __init__(
        self,
        source: Source | None = None,
        *,
        feed_url: str = DEFAULT_FEED_URL,
        timeout_seconds: float = 20,
    ) -> None:
        self._source = source or Source(platform="fl_ru", name="FL.ru")
        self._feed_url = feed_url
        self._timeout_seconds = timeout_seconds

    @property
    def source(self) -> Source:
        return self._source

    async def collect(self) -> AsyncIterator[Advertisement]:
        """Fetch and yield normalized feed entries, once, with duplicate IDs removed."""
        try:
            payload = await asyncio.to_thread(self._fetch_feed)
            entries = self._parse_feed(payload)
        except (OSError, URLError, ElementTree.ParseError, ValueError) as exc:
            raise SourceUnavailableError(
                f"FL.ru RSS feed is temporarily unavailable or invalid: {exc}"
            ) from exc

        seen: set[str] = set()
        for item in entries:
            if item.external_id in seen:
                continue
            seen.add(item.external_id)
            yield item

    def _fetch_feed(self) -> bytes:
        request = Request(
            self._feed_url,
            headers={"User-Agent": "FreelanceMonitor/0.1 (+public RSS subscriber)"},
        )
        context = ssl.create_default_context(cafile=certifi.where())
        opener = build_opener(ProxyHandler({}), HTTPSHandler(context=context))
        with opener.open(request, timeout=self._timeout_seconds) as response:
            return response.read()

    def _parse_feed(self, payload: bytes) -> list[Advertisement]:
        root = ElementTree.fromstring(payload)
        entries: list[Advertisement] = []
        for item in root.findall("./channel/item"):
            title = _text(item, "title")
            link = _text(item, "link")
            external_id = _text(item, "guid") or link
            if not title or not link or not external_id:
                continue
            description = _text(item, "description") or ""
            published_at = _parse_timestamp(_text(item, "pubDate"))
            entries.append(
                normalize_advertisement(
                    {
                        "external_id": external_id,
                        "title": title,
                        "description": description,
                        "original_url": link,
                        "published_at": published_at,
                    },
                    self._source,
                )
            )
        return entries


def _text(parent: ElementTree.Element, tag: str) -> str | None:
    value = parent.findtext(tag)
    return value.strip() if value and value.strip() else None


def _parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
