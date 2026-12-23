from pathlib import Path

import pytest
from pydantic import ValidationError

from freelance_monitor.config import Settings


def test_defaults(monkeypatch):
    monkeypatch.delenv("FM_DATABASE_PATH", raising=False)
    settings = Settings(_env_file=None)
    assert settings.database_path == Path("data/freelance_monitor.sqlite3")


def test_dotenv_and_environment_precedence(tmp_path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "FM_LOG_LEVEL=WARNING\nFM_TELEGRAM_BOT_TOKEN=sample-secret\n"
        "FM_TELEGRAM_API_ID=\nUNRELATED=ignored\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FM_LOG_LEVEL", "DEBUG")
    monkeypatch.delenv("FM_TELEGRAM_API_ID", raising=False)
    monkeypatch.delenv("FM_TELEGRAM_BOT_TOKEN", raising=False)
    settings = Settings(_env_file=dotenv)
    assert settings.log_level == "DEBUG"
    assert settings.telegram_api_id is None
    assert settings.telegram_bot_token.get_secret_value() == "sample-secret"
    assert "sample-secret" not in repr(settings)


def test_invalid_log_level():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="INVALID")
