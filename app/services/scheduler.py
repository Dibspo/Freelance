"""Independent, non-overlapping collection cycles."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing, nullcontext
from dataclasses import dataclass

from ..collectors.base import AdvertisementRepository, Collector
from ..errors import SourceUnavailableError
from ..models import Advertisement

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _PendingWrite:
    advertisement: Advertisement
    completed: asyncio.Future[bool]


type ProcessingQueue = asyncio.Queue[Advertisement | _PendingWrite | None]


async def collect_once(
    collector: Collector,
    queue: ProcessingQueue,
    accepting: Callable[[], bool] = lambda: True,
    *,
    wait_for_processing: bool = False,
) -> bool:
    """Run one pass and close the collector stream before the next cycle."""
    try:
        stream = collector.collect()
        async with aclosing(stream) if hasattr(stream, "aclose") else nullcontext(stream) as records:
            async for advertisement in records:
                if not accepting():
                    break
                if wait_for_processing:
                    # Advancing the Telegram iterator commits its checkpoint.
                    completed = asyncio.get_running_loop().create_future()
                    await queue.put(_PendingWrite(advertisement, completed))
                    if not await completed:
                        return False
                else:
                    await queue.put(advertisement)
        return True
    except SourceUnavailableError as exc:
        logger.warning("%s collection unavailable: %s", collector.source.name, exc)
    except Exception as exc:
        logger.exception("%s collection cycle failed (%s)", collector.source.name, type(exc).__name__)
    return False


async def process_queue(
    queue: ProcessingQueue,
    repository: AdvertisementRepository,
    processor: Callable[[Advertisement], AsyncIterator[Advertisement]],
    workers: int,
) -> None:
    """Process a bounded queue with a fixed number of workers."""
    async def worker() -> None:
        while True:
            item = await queue.get()
            success = False
            try:
                if item is None:
                    return
                advertisement = item.advertisement if isinstance(item, _PendingWrite) else item
                async for accepted in processor(advertisement):
                    await repository.add(accepted)
                success = True
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Advertisement processing failed")
            finally:
                if isinstance(item, _PendingWrite) and not item.completed.done():
                    item.completed.set_result(success)
                queue.task_done()

    await asyncio.gather(*(worker() for _ in range(workers)))
