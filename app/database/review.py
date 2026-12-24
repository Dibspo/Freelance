"""Persistent batches and single-user review sessions."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from ..models import Advertisement, ReviewStatus
from .connection import open_database
from .repository import _load_advertisement


class ReviewRepository:
    def __init__(self, path: Path):
        self.path = path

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
                   WHERE d.status='PENDING' GROUP BY d.batch_id,d.user_id"""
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

    async def start_or_resume(self, user_id: int, batch_id: str) -> tuple[int, Advertisement] | None:
        async with open_database(self.path) as db:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT batch_id, advertisement_id, position FROM review_sessions WHERE user_id=?",
                                  (user_id,)) as cur:
                session = await cur.fetchone()
            if session and session["batch_id"] == batch_id:
                async with db.execute("SELECT * FROM advertisements WHERE id=?", (session["advertisement_id"],)) as cur:
                    row = await cur.fetchone()
                if row and row["review_status"] == ReviewStatus.PENDING.value:
                    await db.commit()
                    return session["position"], _load_advertisement(row)
            elif session:
                async with db.execute("SELECT review_status FROM advertisements WHERE id=?",
                                      (session["advertisement_id"],)) as cur:
                    active = await cur.fetchone()
                if active and active["review_status"] == ReviewStatus.PENDING.value:
                    await db.commit()
                    return None
            async with db.execute(
                """SELECT a.*, b.position FROM advertisements a JOIN notification_batch_ads b
                   ON b.advertisement_id=a.id WHERE b.batch_id=? AND a.review_status='PENDING'
                   ORDER BY b.position LIMIT 1""", (batch_id,)
            ) as cur:
                row = await cur.fetchone()
            if row is None:
                await db.execute("DELETE FROM review_sessions WHERE user_id=?", (user_id,))
                await db.commit()
                return None
            await db.execute(
                """INSERT INTO review_sessions(user_id,batch_id,advertisement_id,position,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET batch_id=excluded.batch_id,
                   advertisement_id=excluded.advertisement_id,position=excluded.position,
                   chat_id=NULL,message_id=NULL,updated_at=excluded.updated_at""",
                (user_id, batch_id, row["id"], row["position"], datetime.now(UTC).isoformat()),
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
            await db.commit()
            return changed

    async def get_session(self, user_id: int):
        async with open_database(self.path) as db:
            async with db.execute("SELECT * FROM review_sessions WHERE user_id=?", (user_id,)) as cur:
                return await cur.fetchone()

    async def advance(self, user_id: int, batch_id: str, ad_id: str) -> tuple[int, Advertisement] | None:
        async with open_database(self.path) as db:
            async with db.execute("SELECT position FROM notification_batch_ads WHERE batch_id=? AND advertisement_id=?",
                                  (batch_id, ad_id)) as cur:
                row = await cur.fetchone()
        if not row:
            return None
        async with open_database(self.path) as db:
            async with db.execute(
                """SELECT a.*, b.position FROM advertisements a JOIN notification_batch_ads b
                   ON b.advertisement_id=a.id WHERE b.batch_id=? AND b.position>? AND a.review_status='PENDING'
                   ORDER BY b.position LIMIT 1""", (batch_id, row["position"])
            ) as cur:
                next_row = await cur.fetchone()
            if not next_row:
                await db.execute("DELETE FROM review_sessions WHERE user_id=?", (user_id,))
                await db.commit()
                return None
            await db.execute("UPDATE review_sessions SET advertisement_id=?,position=?,chat_id=NULL,message_id=NULL,updated_at=? WHERE user_id=?",
                             (next_row["id"], next_row["position"], datetime.now(UTC).isoformat(), user_id))
            await db.commit()
            return next_row["position"], _load_advertisement(next_row)
