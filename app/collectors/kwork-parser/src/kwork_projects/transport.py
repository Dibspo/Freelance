"""Bounded HTTP retrieval with connection reuse and conservative retries."""

import asyncio
import json
import logging
from collections import Counter
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from time import monotonic

import httpx

from .config import Settings

logger = logging.getLogger(__name__)
BASE_URL = "https://kwork.ru/projects"


class RetrievalError(RuntimeError):
    """A stable, credential-free retrieval error code."""


def retry_after(value: str | None) -> float | None:
    """Parse Retry-After seconds or HTTP date; invalid values return None."""
    if not value:
        return None
    if value.strip().isdigit():
        return float(value)
    try:
        date = parsedate_to_datetime(value)
        return max(0, (date - datetime.now(UTC)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None


class KworkClient:
    """Reusable async client. Use as an async context manager.

    Requests are serialized per instance. Supplied clients remain caller-owned;
    only the fixed Kwork origin receives COOKIE. Redirects are not followed.
    """

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.client = client or httpx.AsyncClient(trust_env=settings.trust_env)
        self._owned = client is None
        self._lock = asyncio.Lock()
        self._next_request = 0.0
        self.errors: Counter[str] = Counter()

    async def __aenter__(self) -> "KworkClient":
        return self

    async def __aexit__(self, *args: object) -> None:
        if self._owned:
            await self.client.aclose()

    async def fetch(self) -> str:
        """Retrieve one search page, with bounded decompressed response size."""
        async with self._lock:
            return await self._fetch()

    async def _fetch(self) -> str:
        settings = self.settings
        headers = {"User-Agent": "KworkProjects/0.1", "Accept": "text/html"}
        if settings.cookie.get_secret_value():
            headers["Cookie"] = settings.cookie.get_secret_value()
        for attempt in range(settings.retries + 1):
            await asyncio.sleep(max(0, self._next_request - monotonic()))
            delay = 2 ** attempt
            code = "network_error"
            try:
                async with self.client.stream(
                    "GET", BASE_URL, params=settings.query_params(), headers=headers,
                    timeout=settings.timeout, follow_redirects=False,
                ) as response:
                    status = response.status_code
                    if status in {429, 503, 502, 504}:
                        code = f"http_{status}"
                        requested = retry_after(response.headers.get("Retry-After"))
                        if requested is not None:
                            self._next_request = monotonic() + requested
                            if requested > settings.max_retry_after:
                                raise RetrievalError("retry_after_exceeds_limit")
                            delay = max(delay, requested)
                    elif status != 200:
                        raise RetrievalError(f"http_{status}")
                    else:
                        content_type = response.headers.get("Content-Type", "").split(";")[0]
                        allowed = {"text/html", "application/xhtml+xml"}
                        if content_type.strip().lower() not in allowed:
                            raise RetrievalError("unexpected_content_type")
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            if len(body) + len(chunk) > settings.max_bytes:
                                raise RetrievalError("response_too_large")
                            body.extend(chunk)
                        try:
                            return body.decode("utf-8-sig")
                        except UnicodeDecodeError as exc:
                            raise RetrievalError("invalid_encoding") from exc
            except httpx.RequestError:
                code = "network_error"
            except RetrievalError as exc:
                self.errors[str(exc)] += 1
                raise
            finally:
                self._next_request = max(
                    self._next_request, monotonic() + settings.interval
                )
            self.errors[code] += 1
            logger.warning(json.dumps({"event": "request_failed", "code": code,
                                       "attempt": attempt + 1}))
            if attempt == settings.retries:
                raise RetrievalError(code)
            self._next_request = max(self._next_request, monotonic() + delay)
        raise AssertionError("unreachable")
