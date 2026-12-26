"""Shared asynchronous Chromium lifecycle with isolated browser contexts."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from playwright.async_api import (
    Browser,
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Response,
    async_playwright,
)
from playwright.async_api._context_manager import PlaywrightContextManager
from playwright.async_api._generated import Playwright


class BrowserConfig(BaseModel):
    """Runtime settings for the shared Chromium process."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    headless: bool = True
    timeout_ms: PositiveInt = 30_000
    navigation_timeout_ms: PositiveInt = 30_000
    max_contexts: PositiveInt = 2
    max_retries: int = Field(default=2, ge=0)
    retry_backoff_seconds: float = Field(default=0.2, ge=0, le=10)


class BrowserManager:
    """Own one Chromium process and any independent contexts created from it.

    Contexts are isolated from each other. Use :meth:`new_context` and close
    contexts explicitly, or use :meth:`context` for scoped cleanup. Manager
    navigation calls are tracked so shutdown waits for them to finish.
    """

    def __init__(self, config: BrowserConfig | None = None) -> None:
        self.config = config or BrowserConfig()
        self._lock = asyncio.Lock()
        self._operations_finished = asyncio.Event()
        self._operations_finished.set()
        self._active_operations = 0
        self._playwright_manager: PlaywrightContextManager | None = None
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._contexts: set[BrowserContext] = set()
        self._closing = False

    @property
    def is_started(self) -> bool:
        return self._browser is not None and self._browser.is_connected()

    async def start(self) -> None:
        async with self._lock:
            await self._start_locked()

    async def _start_locked(self) -> None:
        if self._closing:
            raise RuntimeError("BrowserManager is shutting down and cannot be restarted")
        if self.is_started:
            return
        if self._browser is not None:
            await self._release_locked()
        manager = async_playwright()
        playwright = await manager.start()
        try:
            browser = await playwright.chromium.launch(headless=self.config.headless)
        except BaseException:
            await playwright.stop()
            raise
        self._playwright_manager = manager
        self._playwright = playwright
        self._browser = browser

    async def new_context(self, **options: Any) -> BrowserContext:
        """Create an independent context with configured timeouts."""
        async with self._lock:
            await self._start_locked()
            if len(self._contexts) >= self.config.max_contexts:
                raise RuntimeError("BrowserManager reached its configured context limit")
            assert self._browser is not None
            context = await self._browser.new_context(**options)
            context.set_default_timeout(self.config.timeout_ms)
            context.set_default_navigation_timeout(self.config.navigation_timeout_ms)
            self._contexts.add(context)
            return context

    @asynccontextmanager
    async def context(self, **options: Any) -> AsyncIterator[BrowserContext]:
        """Create a context and guarantee its cleanup at scope exit."""
        context = await self.new_context(**options)
        try:
            yield context
        finally:
            await self.close_context(context)

    async def close_context(self, context: BrowserContext) -> None:
        """Close and unregister a context created by this manager."""
        async with self._lock:
            if context not in self._contexts:
                return
            self._contexts.remove(context)
            try:
                await context.close()
            except PlaywrightError:
                pass

    async def goto(self, page: Page, url: str, **options: Any) -> Response | None:
        """Navigate with configured timeouts and bounded transient retries."""
        async with self._lock:
            if not self.is_started or self._closing:
                raise RuntimeError("BrowserManager is not accepting page operations")
            self._active_operations += 1
            self._operations_finished.clear()
        try:
            return await self._goto_with_retries(page, url, options)
        finally:
            async with self._lock:
                self._active_operations -= 1
                if self._active_operations == 0:
                    self._operations_finished.set()

    async def _goto_with_retries(
        self, page: Page, url: str, options: dict[str, Any]
    ) -> Response | None:
        for attempt in range(self.config.max_retries + 1):
            try:
                return await page.goto(
                    url,
                    timeout=self.config.navigation_timeout_ms,
                    **options,
                )
            except PlaywrightError:
                if attempt >= self.config.max_retries:
                    raise
                await asyncio.sleep(self.config.retry_backoff_seconds * (2**attempt))
        return None

    async def close(self) -> None:
        """Stop accepting work, drain managed navigations, and close all resources."""
        async with self._lock:
            if self._browser is None and self._playwright_manager is None:
                return
            self._closing = True
            operations_finished = self._operations_finished
        await operations_finished.wait()
        async with self._lock:
            await self._release_locked()

    async def _release_locked(self) -> None:
        contexts, self._contexts = tuple(self._contexts), set()
        for context in contexts:
            try:
                await context.close()
            except PlaywrightError:
                pass
        browser, self._browser = self._browser, None
        if browser is not None:
            try:
                await browser.close()
            except PlaywrightError:
                pass
        manager, self._playwright_manager = self._playwright_manager, None
        playwright, self._playwright = self._playwright, None
        if manager is not None and playwright is not None:
            await playwright.stop()

    async def __aenter__(self) -> "BrowserManager":
        await self.start()
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.close()
