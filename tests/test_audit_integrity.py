"""Recovery when a live Telegram update arrives during a failed history read."""

import asyncio
from contextlib import aclosing
from types import SimpleNamespace

import pytest
from test_telegram_collector import FakeClient, message

from app.collectors import telegram
from app.database.connection import initialize_database
from app.models import Source
from app.services.scheduler import collect_once, process_queue


@pytest.mark.asyncio
async def test_failed_history_keeps_checkpoint_while_healthy_peer_continues(tmp_path, monkeypatch):
    class Client(FakeClient):
        async def get_entity(self, peer):
            return SimpleNamespace(chat_id=-101 if peer == "@failed" else -102)

        async def iter_messages(self, entity, *, min_id, reverse):
            event = SimpleNamespace(
                chat_id=entity.chat_id,
                message=message(9, "Live update", chat_id=entity.chat_id),
            )
            await self.handler(event)
            if entity.chat_id == -101:
                raise ConnectionError("History interrupted before message 8")
            yield message(7, "Healthy history", chat_id=entity.chat_id)

    monkeypatch.setattr(telegram.utils, "get_peer_id", lambda peer: peer.chat_id)
    path = tmp_path / "checkpoints.sqlite3"
    await initialize_database(path)
    store = telegram.SQLiteTelegramCheckpointStore(path)
    failed = Source(platform="telegram", name="failed")
    await store.save_last_message_id(failed, -101, 7)
    collector = telegram.TelegramCollector(Client(), ["@failed", "@healthy"], store)

    received = []
    async with asyncio.timeout(3), aclosing(collector.collect()) as stream:
        async for ad in stream:
            received.append(ad.external_id)
            if ad.external_id == "-102:9":
                break

    assert await store.get_last_message_id(failed, -101) == 7
    assert received == ["-102:7", "-102:9"]


@pytest.mark.asyncio
async def test_checkpoint_waits_for_worker_and_replays_failed_write(tmp_path, monkeypatch):
    path = tmp_path / "queue.sqlite3"
    await initialize_database(path)
    store = telegram.SQLiteTelegramCheckpointStore(path)
    monkeypatch.setattr(telegram.utils, "get_peer_id", lambda peer: peer.chat_id)
    source = Source(platform="telegram", name="jobs")
    queue = asyncio.Queue(maxsize=1)
    attempted = []
    saved = asyncio.Event()

    async def process(ad):
        yield ad

    async def add(ad):
        attempted.append(ad.external_id)
        if len(attempted) == 1:
            raise OSError("fixture failure")
        saved.set()
        return True

    async def run():
        client = FakeClient(history=[message(1, "First task")])
        collector = telegram.TelegramCollector(client, ["@jobs"], store)
        return await collect_once(collector, queue, wait_for_processing=True)

    worker = asyncio.create_task(process_queue(queue, SimpleNamespace(add=add), process, 1))
    try:
        assert not await asyncio.wait_for(run(), 3)
        assert await store.get_last_message_id(source, -100123) == 0
        retry = asyncio.create_task(run())
        try:
            async with asyncio.timeout(3):
                await saved.wait()
                while await store.get_last_message_id(source, -100123) != 1:
                    await asyncio.sleep(0.01)
            assert attempted == ["-100123:1", "-100123:1"]
        finally:
            retry.cancel()
            await asyncio.gather(retry, return_exceptions=True)
    finally:
        await queue.put(None)
        await worker
