from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import CollectionConfig, NotificationConfig, Settings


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


@pytest.mark.parametrize("raw, expected", [("123456789", (123456789,)),
                                             ("123456789, 987654321", (123456789, 987654321)),
                                             ("[123456789,987654321]", (123456789, 987654321))])
def test_authorized_user_ids_accept_common_env_formats(monkeypatch, raw, expected):
    monkeypatch.setenv("FM_NOTIFICATIONS__AUTHORIZED_USER_IDS", raw)
    settings = Settings(_env_file=None)
    assert settings.notifications.authorized_user_ids == expected


def test_invalid_log_level():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, log_level="INVALID")


def test_processing_defaults():
    assert CollectionConfig().interval_seconds == 300
    assert CollectionConfig().queue_capacity == 100
    assert NotificationConfig().interval_seconds == 900
    assert NotificationConfig().batch_size == 20


def test_nested_configuration(monkeypatch):
    monkeypatch.setenv("FM_COLLECTION__INTERVAL_SECONDS", "60")
    monkeypatch.setenv("FM_COLLECTION__QUEUE_CAPACITY", "5")
    monkeypatch.setenv("FM_NOTIFICATIONS__BATCH_SIZE", "3")
    settings = Settings(_env_file=None)
    assert settings.collection.interval_seconds == 60
    assert settings.collection.queue_capacity == 5
    assert settings.notifications.batch_size == 3


def test_telegram_source_list_uses_json_environment_value(monkeypatch):
    monkeypatch.setenv("FM_TELEGRAM_SOURCES", '["@jobs_channel", "-100123"]')

    settings = Settings(_env_file=None)

    assert settings.telegram_sources == ("@jobs_channel", "-100123")


def test_telethon_credentials_accept_short_env_names(monkeypatch):
    monkeypatch.setenv("TG_API_ID", "12345")
    monkeypatch.setenv("TG_API_HASH", "fixture-hash")

    settings = Settings(_env_file=None)

    assert settings.telegram_api_id == 12345
    assert settings.telegram_api_hash.get_secret_value() == "fixture-hash"


def test_telegram_session_defaults_to_project_root_file():
    settings = Settings(_env_file=None)
    assert settings.telegram_session_path == Path("telegram_session.session")


@pytest.mark.parametrize("model, field", [
    (CollectionConfig, "interval_seconds"),
    (CollectionConfig, "queue_capacity"),
    (NotificationConfig, "interval_seconds"),
    (NotificationConfig, "batch_size"),
])
@pytest.mark.parametrize("value", [0, -1])
def test_processing_configuration_rejects_nonpositive_values(model, field, value):
    with pytest.raises(ValidationError):
        model(**{field: value})
