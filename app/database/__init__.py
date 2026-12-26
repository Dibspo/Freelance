"""Shared SQLite connection lifecycle and writer locks."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


_WRITE_LOCKS: dict[Path, asyncio.Lock] = {}


@asynccontextmanager
async def open_database(path: Path) -> AsyncIterator[aiosqlite.Connection]:
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    async with aiosqlite.connect(path, timeout=5) as connection:
        connection.row_factory = aiosqlite.Row
        async with connection.execute("PRAGMA foreign_keys = ON"):
            pass
        yield connection
