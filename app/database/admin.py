"""SQLite persistence and read models for Telegram administration."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from ..models import Advertisement, ReviewStatus
from .connection import open_database
from .repository import _load_advertisement


@dataclass(frozen=True, slots=True)
class TelegramPeer:
    id: int
    peer: str
    enabled: bool
    peer_id: int | None


@dataclass(frozen=True, slots=True)
class AdvertisementStatistics:
    total: int
    unique: int
    pending: int
    interested: int
    rejected: int
    by_source: dict[str, int]
    revision: int = 0


class AdminRepository:
    def __init__(self, path: Path) -> None:
        self.path = path

    async def seed(
        self, defaults: Mapping[str, Any], telegram_peers: Mapping[str, str]
    ) -> None:
        """Only import environment defaults before the first administration run."""
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT 1 FROM admin_settings LIMIT 1") as cursor:
                seeded = await cursor.fetchone()
            if seeded is None:
                await db.executemany(
                    "INSERT INTO admin_settings (name, value) VALUES (?, ?)",
                    ((name, json.dumps(value, ensure_ascii=False))
                     for name, value in defaults.items()),
                )
                await db.executemany(
                    """INSERT INTO admin_telegram_sources
                           (normalized_peer, peer, enabled) VALUES (?, ?, 1)""",
                    telegram_peers.items(),
                )
            await db.commit()

    async def load(self) -> tuple[dict[str, Any], tuple[TelegramPeer, ...]]:
        async with open_database(self.path) as db:
            await db.execute("BEGIN")
            async with db.execute("SELECT name, value FROM admin_settings") as cursor:
                settings = {row["name"]: json.loads(row["value"]) for row in await cursor.fetchall()}
            async with db.execute(
                "SELECT id, peer, enabled, peer_id FROM admin_telegram_sources ORDER BY id"
            ) as cursor:
                peers = tuple(
                    TelegramPeer(row["id"], row["peer"], bool(row["enabled"]), row["peer_id"])
                    for row in await cursor.fetchall()
                )
        return settings, peers

    async def update_setting(self, name: str, transform: Callable[[Any], Any]) -> Any:
        """Serialize read-modify-write updates so concurrent edits cannot overwrite additions."""
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT value FROM admin_settings WHERE name = ?", (name,)
            ) as cursor:
                row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("Administration settings were not initialized")
            old_value = json.loads(row["value"])
            new_value = transform(old_value)
            if old_value != new_value:
                await db.execute(
                    "UPDATE admin_settings SET value = ? WHERE name = ?",
                    (json.dumps(new_value, ensure_ascii=False), name),
                )
            await db.commit()
        return new_value

    async def add_peer(self, peer: str, normalized_peer: str, peer_id: int) -> TelegramPeer | None:
        async with open_database(self.path) as db:
            async with db.execute(
                """INSERT INTO admin_telegram_sources (peer, normalized_peer, peer_id, enabled)
                   VALUES (?, ?, ?, 1) ON CONFLICT DO NOTHING""",
                (peer, normalized_peer, peer_id),
            ) as cursor:
                source_id = cursor.lastrowid if cursor.rowcount == 1 else None
            await db.commit()
        if source_id is None:
            return None
        return TelegramPeer(source_id, peer, True, peer_id)

    async def set_peer_enabled(
        self, source_id: int, enabled: bool, peer_id: int | None = None
    ) -> bool:
        async with open_database(self.path) as db:
            async with db.execute(
                """UPDATE OR IGNORE admin_telegram_sources
                   SET enabled = ?, peer_id = COALESCE(?, peer_id) WHERE id = ?""",
                (int(enabled), peer_id, source_id),
            ) as cursor:
                changed = cursor.rowcount == 1
            await db.commit()
        return changed

    async def remove_peer(self, source_id: int) -> bool:
        async with open_database(self.path) as db:
            async with db.execute("DELETE FROM admin_telegram_sources WHERE id = ?", (source_id,)) as cursor:
                removed = cursor.rowcount == 1
            await db.commit()
        return removed

    async def ad_page(
        self, status: ReviewStatus, offset: int
    ) -> tuple[Advertisement | None, int, int]:
        async with open_database(self.path) as db:
            await db.execute("BEGIN")
            async with db.execute(
                "SELECT COUNT(*) FROM advertisements WHERE review_status = ?", (status.value,)
            ) as cursor:
                total = (await cursor.fetchone())[0]
            if not total:
                return None, 0, 0
            offset = min(offset, total - 1)
            async with db.execute(
                """SELECT * FROM advertisements WHERE review_status = ?
                   ORDER BY collected_at DESC, id DESC LIMIT 1 OFFSET ?""",
                (status.value, offset),
            ) as cursor:
                row = await cursor.fetchone()
        return _load_advertisement(row), total, offset

    async def change_status(
        self, ad_id: UUID, expected: ReviewStatus, new_status: ReviewStatus
    ) -> bool:
        if expected == new_status:
            return False
        reviewed_at = None if new_status == ReviewStatus.PENDING else datetime.now(UTC).isoformat()
        async with open_database(self.path) as db:
            async with db.execute(
                """UPDATE advertisements SET review_status = ?, reviewed_at = ?
                   WHERE id = ? AND review_status = ?""",
                (new_status.value, reviewed_at, str(ad_id), expected.value),
            ) as cursor:
                changed = cursor.rowcount == 1
            await db.commit()
        return changed

    async def stats(self, since: datetime | None, now: datetime) -> AdvertisementStatistics:
        parameters = ()
        query = """
            SELECT source_platform, review_status, COUNT(*) AS count
            FROM advertisements
        """
        if since is not None:
            query += " WHERE collected_at >= ? AND collected_at <= ?"
            parameters = (since.isoformat(), now.isoformat())
        query += " GROUP BY source_platform, review_status"
        counts = dict.fromkeys(ReviewStatus, 0)
        sources: dict[str, int] = {}
        async with open_database(self.path) as db:
            await db.execute("BEGIN")
            async with db.execute("SELECT revision FROM ad_revision") as cursor:
                revision = (await cursor.fetchone())[0]
            async with db.execute(query, parameters) as cursor:
                async for row in cursor:
                    source = row["source_platform"]
                    counts[ReviewStatus(row["review_status"])] += row["count"]
                    sources[source] = sources.get(source, 0) + row["count"]
        total = sum(sources.values())
        return AdvertisementStatistics(
            total, total, counts[ReviewStatus.PENDING], counts[ReviewStatus.INTERESTED],
            counts[ReviewStatus.NOT_INTERESTED], sources, revision,
        )
