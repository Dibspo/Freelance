"""SQLite advertisement repository implementation."""

import asyncio
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import aiosqlite

from ..collectors.base import AdvertisementRepository as AdvertisementRepositoryProtocol
from ..models import Advertisement, ReviewStatus, Source, UtcDatetime
from .connection import _WRITE_LOCKS, open_database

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
                        """SELECT 1 FROM cleared_ads WHERE id = ? OR content_hash = ?
                           OR (source_platform = ? AND source_name = ? AND external_id = ?)""",
                        (str(advertisement.id), advertisement.content_hash,
                         advertisement.source_platform, advertisement.source_name,
                         advertisement.external_id),
                    ) as cursor:
                        if await cursor.fetchone():
                            await connection.rollback()
                            return False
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
                """SELECT 1 FROM advertisements WHERE content_hash = ?
                   UNION ALL SELECT 1 FROM cleared_ads WHERE content_hash = ? LIMIT 1""",
                (content_hash, content_hash),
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
