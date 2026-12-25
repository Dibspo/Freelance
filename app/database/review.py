"""Persistent batches and single-user review sessions."""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ..models import Advertisement, ReviewStatus
from .connection import _WRITE_LOCKS, open_database
from .repository import _load_advertisement


_INTERACTION_LOCKS: dict[Path, asyncio.Lock] = {}


class ReviewRepository:
    def __init__(self, path: Path):
        self.path = path.resolve()
        # Serialize Telegram sends and their message IDs with review changes and cleanup.
        self.interactions = _INTERACTION_LOCKS.setdefault(self.path, asyncio.Lock())
        self._writer = _WRITE_LOCKS.setdefault(self.path, asyncio.Lock())

    async def clear_ads(self, revision: int) -> list[tuple[int, int]] | None:
        async with self.interactions, self._writer, open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT revision FROM ad_revision") as cursor:
                if (await cursor.fetchone())[0] != revision:
                    await db.rollback()
                    return None
            async with db.execute("""
                SELECT chat_id, message_id FROM batch_deliveries WHERE dismissed=0
                UNION SELECT chat_id, message_id FROM notification_batches
                UNION SELECT s.chat_id, s.message_id FROM review_sessions s
                      JOIN advertisements a ON a.id=s.advertisement_id
                      WHERE a.review_status='PENDING'
            """) as cursor:
                messages = [(chat, mid) for chat, mid in await cursor.fetchall() if chat and mid]
            await db.execute("""
                INSERT INTO cleared_ads
                SELECT id, source_platform, source_name, external_id, content_hash
                FROM advertisements
            """)
            for table in ("review_sessions", "batch_deliveries", "notification_batch_ads",
                          "notification_batches", "advertisements"):
                await db.execute(f"DELETE FROM {table}")
            await db.commit()
            return messages

    async def delivery_matches(self, batch_id: str, user_id: int, chat: int, mid: int) -> bool:
        async with open_database(self.path) as db:
            async with db.execute(
                """SELECT 1 FROM batch_deliveries WHERE batch_id=? AND user_id=?
                   AND chat_id=? AND message_id=? AND dismissed=0 AND status='SENT'""",
                (batch_id, user_id, chat, mid),
            ) as cursor:
                return await cursor.fetchone() is not None

    async def dismiss(self, batch_id: str, user_id: int) -> None:
        async with open_database(self.path) as db:
            await db.execute(
                "UPDATE batch_deliveries SET dismissed=1 WHERE batch_id=? AND user_id=?",
                (batch_id, user_id),
            )
            await db.commit()

    async def bind_message(self, user_id: int, ad_id: str, chat: int, mid: int) -> None:
        async with open_database(self.path) as db:
            await db.execute(
                """UPDATE review_sessions SET chat_id=?, message_id=?
                   WHERE user_id=? AND advertisement_id=?""", (chat, mid, user_id, ad_id),
            )
            await db.commit()

    async def finish(self, user_id: int, ad_id: str) -> bool:
        async with open_database(self.path) as db:
            async with db.execute(
                """DELETE FROM review_sessions WHERE user_id=? AND advertisement_id=?
                   AND EXISTS (SELECT 1 FROM advertisements WHERE id=? AND review_status='PENDING')""",
                (user_id, ad_id, ad_id),
            ) as cursor:
                changed = cursor.rowcount == 1
            await db.commit()
            return changed

    async def create_batch(self, limit: int, user_ids: tuple[int, ...] = ()) -> tuple[str, tuple[Advertisement, ...]] | None:
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                """SELECT * FROM advertisements a WHERE review_status='PENDING'
                   AND NOT EXISTS (SELECT 1 FROM notification_batch_ads b
                                   WHERE b.advertisement_id=a.id)
                   ORDER BY collected_at, id LIMIT ?""", (limit,)
            ) as cur:
                rows = await cur.fetchall()
            if not rows:
                await db.rollback()
                return None
            batch_id = str(uuid4())
            await db.execute("INSERT INTO notification_batches(id, created_at) VALUES (?, ?)",
                             (batch_id, datetime.now(UTC).isoformat()))
            for position, row in enumerate(rows, 1):
                await db.execute("INSERT INTO notification_batch_ads VALUES (?, ?, ?)",
                                 (batch_id, row["id"], position))
            for user_id in user_ids:
                await db.execute("INSERT INTO batch_deliveries(batch_id,user_id) VALUES(?,?)", (batch_id, user_id))
            await db.commit()
            return batch_id, tuple(_load_advertisement(row) for row in rows)

    async def set_batch_sent(self, batch_id: str, chat_id: int, message_id: int) -> None:
        async with open_database(self.path) as db:
            await db.execute("UPDATE notification_batches SET status='SENT', chat_id=?, message_id=? WHERE id=?",
                             (chat_id, message_id, batch_id))
            await db.commit()

    async def pending_deliveries(self) -> tuple[tuple[str, int, int, int], ...]:
        async with open_database(self.path) as db:
            async with db.execute(
                """SELECT d.batch_id,d.user_id,b.created_at,COUNT(a.advertisement_id) AS ads,
                   COUNT(DISTINCT x.source_platform || ':' || x.source_name) AS sources
                   FROM batch_deliveries d JOIN notification_batches b ON b.id=d.batch_id
                   JOIN notification_batch_ads a ON a.batch_id=b.id
                   JOIN advertisements x ON x.id=a.advertisement_id
                   WHERE d.status='PENDING' AND d.dismissed=0 GROUP BY d.batch_id,d.user_id"""
            ) as cur:
                return tuple((r["batch_id"], r["user_id"], r["ads"], r["sources"]) for r in await cur.fetchall())

    async def ensure_deliveries(self, batch_id: str, user_ids: tuple[int, ...]) -> None:
        async with open_database(self.path) as db:
            for user_id in user_ids:
                await db.execute("INSERT OR IGNORE INTO batch_deliveries(batch_id,user_id) VALUES(?,?)",
                                 (batch_id, user_id))
            await db.commit()

    async def finish_delivery(self, batch_id: str, user_id: int, chat_id: int, message_id: int) -> None:
        async with open_database(self.path) as db:
            await db.execute("UPDATE batch_deliveries SET status='SENT',chat_id=?,message_id=? WHERE batch_id=? AND user_id=?",
                             (chat_id, message_id, batch_id, user_id))
            await db.commit()

    async def get_batch(self, batch_id: str) -> tuple[Advertisement, ...]:
        async with open_database(self.path) as db:
            async with db.execute(
                """SELECT a.* FROM advertisements a JOIN notification_batch_ads b
                   ON b.advertisement_id=a.id WHERE b.batch_id=? ORDER BY b.position""", (batch_id,)
            ) as cur:
                return tuple(_load_advertisement(row) for row in await cur.fetchall())

    async def review_size(self, user_id: int, batch_id: str | None) -> int:
        async with open_database(self.path) as db:
            if batch_id is None:
                query = "SELECT COUNT(*) FROM pending_review_ads WHERE user_id=?"
                params = (user_id,)
            else:
                query = "SELECT COUNT(*) FROM notification_batch_ads WHERE batch_id=?"
                params = (batch_id,)
            async with db.execute(query, params) as cursor:
                return (await cursor.fetchone())[0]

    async def start_or_resume(
        self, user_id: int, batch_id: str | None,
    ) -> tuple[int, Advertisement] | None:
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                """SELECT s.batch_id, s.position, a.* FROM review_sessions s
                   JOIN advertisements a ON a.id=s.advertisement_id WHERE s.user_id=?""",
                (user_id,),
            ) as cur:
                session = await cur.fetchone()
            if session:
                if session["review_status"] == ReviewStatus.PENDING.value:
                    if session["batch_id"] != batch_id:
                        return None
                    return session["position"], _load_advertisement(session)
                if session["batch_id"] is None and batch_id is None:
                    item = await self._next(db, user_id, batch_id, session["position"])
                    if item:
                        await db.commit()
                        return item
                await db.execute("DELETE FROM review_sessions WHERE user_id=?", (user_id,))

            if batch_id is None:
                query = """SELECT *, 1 AS position FROM advertisements
                           WHERE review_status='PENDING' ORDER BY collected_at, id LIMIT 1"""
                params = ()
            else:
                query = """SELECT a.*, b.position FROM advertisements a JOIN notification_batch_ads b
                           ON b.advertisement_id=a.id WHERE b.batch_id=? AND a.review_status='PENDING'
                           ORDER BY b.position LIMIT 1"""
                params = (batch_id,)
            async with db.execute(query, params) as cur:
                row = await cur.fetchone()
            if row is None:
                await db.commit()
                return None
            await db.execute(
                """INSERT INTO review_sessions(user_id,batch_id,advertisement_id,position,updated_at)
                   VALUES(?,?,?,?,?)""",
                (user_id, batch_id, row["id"], row["position"], datetime.now(UTC).isoformat()),
            )
            if batch_id is None:
                await db.execute(
                    """INSERT INTO pending_review_ads(user_id, position, advertisement_id)
                       SELECT ?, ROW_NUMBER() OVER (ORDER BY collected_at, id), id
                       FROM advertisements WHERE review_status='PENDING'""",
                    (user_id,),
                )
            await db.commit()
            return row["position"], _load_advertisement(row)

    async def update_review(self, user_id: int, ad_id: str, status: ReviewStatus) -> bool:
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT advertisement_id FROM review_sessions WHERE user_id=?", (user_id,)) as cur:
                row = await cur.fetchone()
            if not row or row["advertisement_id"] != ad_id:
                await db.rollback()
                return False
            async with db.execute(
                "UPDATE advertisements SET review_status=?, reviewed_at=? WHERE id=? AND review_status='PENDING'",
                (status.value, datetime.now(UTC).isoformat(), ad_id),
            ) as cur:
                changed = cur.rowcount == 1
            if changed:
                # A restart before advance must never treat a saved message as pending.
                await db.execute(
                    "UPDATE review_sessions SET chat_id=NULL, message_id=NULL WHERE user_id=?",
                    (user_id,),
                )
            await db.commit()
            return changed

    async def get_session(self, user_id: int):
        async with open_database(self.path) as db:
            async with db.execute("SELECT * FROM review_sessions WHERE user_id=?", (user_id,)) as cur:
                return await cur.fetchone()

    async def advance(
        self, user_id: int, batch_id: str | None, ad_id: str,
    ) -> tuple[int, Advertisement] | None:
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute(
                "SELECT position FROM review_sessions WHERE user_id=? AND batch_id IS ? AND advertisement_id=?",
                (user_id, batch_id, ad_id),
            ) as cur:
                row = await cur.fetchone()
            if not row:
                return None
            item = await self._next(db, user_id, batch_id, row["position"])
            if item is None:
                await db.execute("DELETE FROM review_sessions WHERE user_id=?", (user_id,))
            await db.commit()
            return item

    @staticmethod
    async def _next(db, user_id: int, batch_id: str | None, position: int):
        if batch_id is None:
            membership = "pending_review_ads"
            key, value = "user_id", user_id
        else:
            membership = "notification_batch_ads"
            key, value = "batch_id", batch_id
        async with db.execute(
            f"""SELECT a.*, b.position FROM advertisements a JOIN {membership} b
                ON b.advertisement_id=a.id WHERE b.{key}=? AND b.position>?
                AND a.review_status='PENDING' ORDER BY b.position LIMIT 1""",
            (value, position),
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        await db.execute(
            """UPDATE review_sessions SET advertisement_id=?, position=?, chat_id=NULL,
               message_id=NULL, updated_at=? WHERE user_id=?""",
            (row["id"], row["position"], datetime.now(UTC).isoformat(), user_id),
        )
        return row["position"], _load_advertisement(row)
