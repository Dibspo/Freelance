import asyncio

import pytest
from playwright.async_api import Error as PlaywrightError

from freelance_monitor.browser_manager import BrowserConfig, BrowserManager


@pytest.mark.asyncio
async def test_headless_concurrent_pages_use_independent_contexts():
    manager = BrowserManager(BrowserConfig(headless=True, timeout_ms=5_000))
    async with manager:
        first, second = await asyncio.gather(
            manager.new_context(), manager.new_context()
        )
        assert first is not second
        await first.add_cookies(
            [{"name": "only-first", "value": "yes", "url": "http://local.test"}]
        )
        assert await first.cookies("http://local.test")
        assert await second.cookies("http://local.test") == []

        first_page, second_page = await asyncio.gather(first.new_page(), second.new_page())

        async def fulfill_first(route):
            await route.fulfill(status=200, body="<title>First local page</title>")

        async def fulfill_second(route):
            await route.fulfill(status=200, body="<title>Second local page</title>")

        await first_page.route("**/*", fulfill_first)
        await second_page.route("**/*", fulfill_second)
        await asyncio.gather(
            manager.goto(first_page, "http://local.test/first"),
            manager.goto(second_page, "http://local.test/second"),
        )
        assert await first_page.title() == "First local page"
        assert await second_page.title() == "Second local page"

    assert not manager.is_started


@pytest.mark.asyncio
async def test_navigation_retries_transient_playwright_errors_with_a_bound():
    manager = BrowserManager(
        BrowserConfig(headless=True, max_retries=1, retry_backoff_seconds=0)
    )
    calls = 0

    class FlakyPage:
        async def goto(self, url, *, timeout, **options):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise PlaywrightError("temporary navigation failure")
            return "recovered"

    assert await manager._goto_with_retries(FlakyPage(), "http://local.test/retry", {}) == "recovered"
    assert calls == 2

    calls = 0

    class FailingPage:
        async def goto(self, url, *, timeout, **options):
            nonlocal calls
            calls += 1
            raise PlaywrightError("still unavailable")

    with pytest.raises(PlaywrightError, match="still unavailable"):
        await manager._goto_with_retries(FailingPage(), "http://local.test/fail", {})
    assert calls == 2


@pytest.mark.asyncio
async def test_shutdown_waits_for_active_navigation_then_closes_resources():
    manager = BrowserManager(BrowserConfig(headless=True, retry_backoff_seconds=0))
    await manager.start()
    context = await manager.new_context()
    page = await context.new_page()
    request_started = asyncio.Event()
    allow_response = asyncio.Event()

    async def delayed_route(route):
        request_started.set()
        await allow_response.wait()
        await route.fulfill(status=200, body="<title>Finished</title>")

    await page.route("**/*", delayed_route)
    navigation = asyncio.create_task(manager.goto(page, "http://local.test/slow"))
    await request_started.wait()
    shutdown = asyncio.create_task(manager.close())
    await asyncio.sleep(0)
    assert not shutdown.done()
    allow_response.set()
    await navigation
    await shutdown
    assert not manager.is_started


def test_browser_config_validates_timeouts_and_retry_count():
    with pytest.raises(ValueError):
        BrowserConfig(timeout_ms=0)
    with pytest.raises(ValueError):
        BrowserConfig(max_retries=-1)
