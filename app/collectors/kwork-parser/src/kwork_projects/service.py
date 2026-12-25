"""Application orchestration independent of the command-line interface."""

from collections import Counter
from time import perf_counter

from .config import Settings
from .deduplication import deduplicate
from .filtering import KeywordFilter
from .models import RunResult
from .parser import ParseError, parse_projects
from .transport import KworkClient, RetrievalError


def process_html(html: str, settings: Settings) -> RunResult:
    """Parse, deduplicate, then filter one HTML page without network I/O."""
    start = perf_counter()
    keyword_filter = KeywordFilter(settings)
    parsed = parse_projects(html)
    unique, duplicates = deduplicate(parsed.projects)
    matched = [result for project in unique
               if (result := keyword_filter.apply(project)) is not None]
    return RunResult(
        projects=matched, processed=parsed.processed, matched=len(matched),
        duplicates=duplicates, errors=parsed.errors,
        elapsed_seconds=perf_counter() - start,
    )


async def collect(client: KworkClient) -> RunResult:
    """Collect one page; expose operational failures in error statistics.

    Configuration errors and cancellation propagate to the caller.
    """
    KeywordFilter(client.settings)
    start = perf_counter()
    before = client.errors.copy()
    try:
        result = process_html(await client.fetch(), client.settings)
    except RetrievalError:
        result = RunResult()
    except ParseError:
        result = RunResult(errors={"parse_error": 1})
    errors = Counter(result.errors) + (client.errors - before)
    result.errors = dict(errors)
    result.elapsed_seconds = perf_counter() - start
    return result
