import pytest

from freelance_monitor.__main__ import initialize
from freelance_monitor.config import Settings
from freelance_monitor.database import initialize_database, open_database


@pytest.mark.asyncio
async def test_initialize_creates_database_and_is_idempotent(tmp_path):
    path = tmp_path / "nested" / "database.sqlite3"
    await initialize_database(path)
    await initialize_database(path)
    assert path.is_file()

    async with open_database(path) as connection:
        async with connection.execute("PRAGMA journal_mode") as cursor:
            assert (await cursor.fetchone())[0] == "wal"
        async with connection.execute("PRAGMA foreign_keys") as cursor:
            assert (await cursor.fetchone())[0] == 1
        async with connection.execute("PRAGMA integrity_check") as cursor:
            assert (await cursor.fetchone())[0] == "ok"


@pytest.mark.asyncio
async def test_application_initialization(tmp_path, caplog):
    path = tmp_path / "app.sqlite3"
    settings = Settings(_env_file=None, database_path=path)
    with caplog.at_level("INFO"):
        await initialize(settings)
    assert path.is_file()
    assert "Local database initialized" in caplog.text
