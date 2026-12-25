"""Async SQLite connection lifecycle and local initialization."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

import aiosqlite

from ..collectors.base import AdvertisementRepository as AdvertisementRepositoryProtocol
from ..models import Advertisement, ReviewStatus, Source, UtcDatetime


SCHEMA_VERSION = 7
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
    if version < 4:
        await connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS notification_batches (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'PENDING'
                    CHECK (status IN ('PENDING', 'SENT')),
                chat_id INTEGER,
                message_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS notification_batch_ads (
                batch_id TEXT NOT NULL REFERENCES notification_batches(id),
                advertisement_id TEXT NOT NULL UNIQUE REFERENCES advertisements(id),
                position INTEGER NOT NULL,
                PRIMARY KEY (batch_id, advertisement_id)
            );
            CREATE TABLE IF NOT EXISTS review_sessions (
                user_id INTEGER PRIMARY KEY,
                batch_id TEXT NOT NULL REFERENCES notification_batches(id),
                advertisement_id TEXT NOT NULL REFERENCES advertisements(id),
                position INTEGER NOT NULL,
                chat_id INTEGER,
                message_id INTEGER,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS batch_deliveries (
                batch_id TEXT NOT NULL REFERENCES notification_batches(id),
                user_id INTEGER NOT NULL,
                chat_id INTEGER,
                message_id INTEGER,
                status TEXT NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','SENT')),
                PRIMARY KEY(batch_id, user_id)
            );
            """
        )
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (4, datetime.now(UTC).isoformat()),
        )
    if version < 5:
        await connection.execute("SAVEPOINT administration_migration")
        await connection.execute(
            """CREATE TABLE IF NOT EXISTS admin_settings (
                   name TEXT PRIMARY KEY,
                   value TEXT NOT NULL
               )"""
        )
        await connection.execute(
            """CREATE TABLE IF NOT EXISTS admin_telegram_sources (
                   id INTEGER PRIMARY KEY AUTOINCREMENT,
                   peer TEXT NOT NULL,
                   normalized_peer TEXT NOT NULL UNIQUE,
                   peer_id INTEGER UNIQUE,
                   enabled INTEGER NOT NULL CHECK (enabled IN (0, 1))
               )"""
        )
        await connection.execute(
            """CREATE INDEX IF NOT EXISTS advertisements_collected_at
               ON advertisements (collected_at)"""
        )
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (5, datetime.now(UTC).isoformat()),
        )
        await connection.execute("RELEASE administration_migration")
    if version < 6:
        await connection.execute("SAVEPOINT review_cleanup")
        await connection.execute(
            "ALTER TABLE batch_deliveries ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0"
        )
        await connection.execute("""
            CREATE TABLE cleared_ads (
                id TEXT PRIMARY KEY, source_platform TEXT NOT NULL, source_name TEXT NOT NULL,
                external_id TEXT NOT NULL, content_hash TEXT UNIQUE NOT NULL,
                UNIQUE (source_platform, source_name, external_id)
            )
        """)
        await connection.execute("CREATE TABLE ad_revision (revision INTEGER NOT NULL)")
        await connection.execute("INSERT INTO ad_revision VALUES (0)")
        for name, event in (("insert", "INSERT"), ("status", "UPDATE OF review_status"),
                            ("delete", "DELETE")):
            await connection.execute(f"""
                CREATE TRIGGER ads_{name} AFTER {event} ON advertisements
                BEGIN UPDATE ad_revision SET revision = revision + 1; END
            """)
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (6, datetime.now(UTC).isoformat()),
        )
        await connection.execute("RELEASE review_cleanup")
    if version < 7:
        await connection.execute("SAVEPOINT pending_review")
        # A NULL batch identifies a review opened from the administration panel.
        await connection.execute("""
            CREATE TABLE review_sessions_v7 (
                user_id INTEGER PRIMARY KEY,
                batch_id TEXT REFERENCES notification_batches(id),
                advertisement_id TEXT NOT NULL REFERENCES advertisements(id),
                position INTEGER NOT NULL,
                chat_id INTEGER,
                message_id INTEGER,
                updated_at TEXT NOT NULL
            )
        """)
        await connection.execute("INSERT INTO review_sessions_v7 SELECT * FROM review_sessions")
        await connection.execute("DROP TABLE review_sessions")
        await connection.execute("ALTER TABLE review_sessions_v7 RENAME TO review_sessions")
        await connection.execute("""
            CREATE TABLE pending_review_ads (
                user_id INTEGER NOT NULL REFERENCES review_sessions(user_id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                advertisement_id TEXT NOT NULL REFERENCES advertisements(id),
                PRIMARY KEY (user_id, position)
            )
        """)
        await connection.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (7, datetime.now(UTC).isoformat()),
        )
        await connection.execute("RELEASE pending_review")
    await connection.commit()



from .repository import SQLiteAdvertisementRepository  # noqa: E402
