"""Async SQLite connection lifecycle and local initialization."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite


@asynccontextmanager
async def open_database(path: Path) -> AsyncIterator[aiosqlite.Connection]:
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    async with aiosqlite.connect(path, timeout=5) as connection:
        connection.row_factory = aiosqlite.Row
        async with connection.execute("PRAGMA foreign_keys = ON"):
            pass
        yield connection


async def initialize_database(path: Path) -> None:
    async with open_database(path) as connection:
        async with connection.execute("PRAGMA journal_mode = WAL") as cursor:
            mode = await cursor.fetchone()
        if mode is None or mode[0] != "wal":
            raise RuntimeError("SQLite WAL mode could not be enabled")
