"""Independent, non-overlapping collection cycles."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable

from ..collectors.base import Collector
from ..collectors.base import AdvertisementRepository
from ..errors import SourceUnavailableError
from ..models import Advertisement

logger = logging.getLogger(__name__)


async def collect_forever(
    collector: Collector,
    queue: asyncio.Queue[Advertisement | None],
    interval_seconds: int,
    stopping: asyncio.Event,
    *,
    continuous: bool = False,
) -> None:
    """Run one collector at a time and isolate failures between cycles."""
    while not stopping.is_set():
        try:
            async for advertisement in collector.collect():
                await queue.put(advertisement)
                if stopping.is_set():
                    break
            if continuous:
                return
        except asyncio.CancelledError:
            raise
        except SourceUnavailableError as exc:
            logger.warning("%s collection unavailable: %s", collector.source.name, exc)
        except Exception as exc:
            logger.exception("%s collection cycle failed (%s)", collector.source.name, type(exc).__name__)

        try:
            await asyncio.wait_for(stopping.wait(), timeout=interval_seconds)
        except TimeoutError:
            pass


async def process_queue(
    queue: asyncio.Queue[Advertisement | None],
    repository: AdvertisementRepository,
    processor: Callable[[Advertisement], AsyncIterator[Advertisement]],
    workers: int,
) -> None:
    """Process a bounded queue with a fixed number of workers."""
    async def worker() -> None:
        while True:
            advertisement = await queue.get()
            try:
                if advertisement is None:
                    return
                async for accepted in processor(advertisement):
                    await repository.add(accepted)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Advertisement processing failed")
            finally:
                queue.task_done()

    await asyncio.gather(*(worker() for _ in range(workers)))
