"""Async SQLite connection lifecycle and local initialization."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import aiosqlite

from .interfaces import AdvertisementRepository as AdvertisementRepositoryProtocol
from .models import Advertisement, ReviewStatus, Source, UtcDatetime


SCHEMA_VERSION = 3
_WRITE_LOCKS: dict[Path, asyncio.Lock] = {}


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
        await _migrate(connection)


async def _migrate(connection: aiosqlite.Connection) -> None:
    await connection.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    async with connection.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations") as cursor:
        row = await cursor.fetchone()
    version = int(row[0])
    if version > SCHEMA_VERSION:
        raise RuntimeError(f"Database schema version {version} is newer than supported")
    if version < 1:
        await connection.executescript(
            """
            CREATE TABLE advertisements (
                id TEXT PRIMARY KEY,
                external_id TEXT NOT NULL,
                source_platform TEXT NOT NULL,
                source_name TEXT NOT NULL,
                title TEXT NOT NULL,
                description TEXT NOT NULL,
                original_url TEXT NOT NULL,
                budget TEXT,
                currency TEXT,
                published_at TEXT,
                collected_at TEXT NOT NULL,
                content_hash TEXT NOT NULL,
                review_status TEXT NOT NULL CHECK (
                    review_status IN ('PENDING', 'INTERESTED', 'NOT_INTERESTED')
                ),
                reviewed_at TEXT,
                UNIQUE (source_platform, source_name, external_id),
                CHECK ((review_status = 'PENDING' AND reviewed_at IS NULL) OR
                       (review_status != 'PENDING' AND reviewed_at IS NOT NULL))
            );
            CREATE INDEX advertisements_status_collected
                ON advertisements (review_status, collected_at, id);
            """
        )
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (1, datetime.now(UTC).isoformat()),
        )
        version = 1
    if version < 2:
        async with connection.execute(
            """SELECT content_hash, COUNT(*) AS copies FROM advertisements
               GROUP BY content_hash HAVING COUNT(*) > 1 LIMIT 1"""
        ) as cursor:
            duplicate = await cursor.fetchone()
        if duplicate is not None:
            raise RuntimeError(
                "Cannot migrate advertisements to global content deduplication: "
                f"content hash {duplicate['content_hash']!r} has {duplicate['copies']} rows. "
                "Resolve the duplicate rows manually and retry initialization."
            )
        await connection.execute(
            "CREATE UNIQUE INDEX advertisements_content_hash_unique "
            "ON advertisements (content_hash)"
        )
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (2, datetime.now(UTC).isoformat()),
        )
        version = 2
    if version < 3:
        await connection.execute(
            """CREATE TABLE telegram_checkpoints (
                   source_platform TEXT NOT NULL,
                   source_name TEXT NOT NULL,
                   peer_id INTEGER NOT NULL,
                   last_message_id INTEGER NOT NULL CHECK (last_message_id >= 0),
                   updated_at TEXT NOT NULL,
                   PRIMARY KEY (source_platform, source_name, peer_id)
               )"""
        )
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (3, datetime.now(UTC).isoformat()),
        )
    await connection.commit()


def _dump_datetime(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _load_advertisement(row: aiosqlite.Row) -> Advertisement:
    return Advertisement(
        id=UUID(row["id"]),
        external_id=row["external_id"],
        source_platform=row["source_platform"],
        source_name=row["source_name"],
        title=row["title"],
        description=row["description"],
        original_url=row["original_url"],
        budget=Decimal(row["budget"]) if row["budget"] is not None else None,
        currency=row["currency"],
        published_at=row["published_at"],
        collected_at=row["collected_at"],
        content_hash=row["content_hash"],
        review_status=ReviewStatus(row["review_status"]),
        reviewed_at=row["reviewed_at"],
    )


class SQLiteAdvertisementRepository(AdvertisementRepositoryProtocol):
    """SQLite implementation with serialized, transactionally coordinated writes."""

    def __init__(self, path: Path):
        self._path = path.resolve()
        self._write_lock = _WRITE_LOCKS.setdefault(self._path, asyncio.Lock())

    async def add(self, advertisement: Advertisement) -> bool:
        async with self._write_lock:
            async with open_database(self._path) as connection:
                try:
                    await connection.execute("BEGIN IMMEDIATE")
                    async with connection.execute(
                        """INSERT INTO advertisements VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                           ON CONFLICT (source_platform, source_name, external_id) DO NOTHING""",
                        (
                            str(advertisement.id), advertisement.external_id,
                            advertisement.source_platform, advertisement.source_name,
                            advertisement.title, advertisement.description,
                            advertisement.original_url,
                            str(advertisement.budget) if advertisement.budget is not None else None,
                            advertisement.currency, _dump_datetime(advertisement.published_at),
                            _dump_datetime(advertisement.collected_at), advertisement.content_hash,
                            advertisement.review_status.value, _dump_datetime(advertisement.reviewed_at),
                        ),
                    ) as cursor:
                        inserted = cursor.rowcount == 1
                except aiosqlite.IntegrityError:
                    async with connection.execute(
                        """SELECT 1 FROM advertisements
                           WHERE (source_platform = ? AND source_name = ? AND external_id = ?)
                              OR content_hash = ? LIMIT 1""",
                        (
                            advertisement.source_platform,
                            advertisement.source_name,
                            advertisement.external_id,
                            advertisement.content_hash,
                        ),
                    ) as cursor:
                        duplicate = await cursor.fetchone()
                    await connection.rollback()
                    if duplicate is not None:
                        return False
                    raise
                await connection.commit()
                return inserted

    async def contains_content_hash(self, content_hash: str) -> bool:
        async with open_database(self._path) as connection:
            async with connection.execute(
                "SELECT 1 FROM advertisements WHERE content_hash = ? LIMIT 1",
                (content_hash,),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def get(self, advertisement_id: UUID) -> Advertisement | None:
        async with open_database(self._path) as connection:
            async with connection.execute(
                "SELECT * FROM advertisements WHERE id = ?", (str(advertisement_id),)
            ) as cursor:
                row = await cursor.fetchone()
        return _load_advertisement(row) if row is not None else None

    async def get_by_source(self, source: Source, external_id: str) -> Advertisement | None:
        async with open_database(self._path) as connection:
            async with connection.execute(
                """SELECT * FROM advertisements
                   WHERE source_platform = ? AND source_name = ? AND external_id = ?""",
                (source.platform, source.name, external_id),
            ) as cursor:
                row = await cursor.fetchone()
        return _load_advertisement(row) if row is not None else None

    async def list_by_status(
        self, status: ReviewStatus, *, limit: int
    ) -> tuple[Advertisement, ...]:
        if limit < 1:
            raise ValueError("limit must be positive")
        async with open_database(self._path) as connection:
            async with connection.execute(
                """SELECT * FROM advertisements WHERE review_status = ?
                   ORDER BY collected_at, id LIMIT ?""",
                (status.value, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return tuple(_load_advertisement(row) for row in rows)

    async def update_review(
        self,
        advertisement_id: UUID,
        status: ReviewStatus,
        reviewed_at: UtcDatetime | None,
    ) -> Advertisement | None:
        async with self._write_lock:
            async with open_database(self._path) as connection:
                try:
                    await connection.execute("BEGIN IMMEDIATE")
                    async with connection.execute(
                        """UPDATE advertisements SET review_status = ?, reviewed_at = ?
                           WHERE id = ?""",
                        (status.value, _dump_datetime(reviewed_at), str(advertisement_id)),
                    ) as cursor:
                        changed = cursor.rowcount
                    if not changed:
                        await connection.rollback()
                        return None
                    async with connection.execute(
                        "SELECT * FROM advertisements WHERE id = ?", (str(advertisement_id),)
                    ) as cursor:
                        row = await cursor.fetchone()
                    await connection.commit()
                except Exception:
                    await connection.rollback()
                    raise
        return _load_advertisement(row)
