import pytest
from pydantic import ValidationError

from app.config import NotificationConfig, Settings


@pytest.mark.parametrize(
    "raw",
    ["0", "-1001234", "9223372036854775808", "[true]", "[123.9]", "[null]"],
)
def test_reject_invalid_private_recipients(raw):
    with pytest.raises(ValidationError):
        NotificationConfig(authorized_user_ids=raw)


@pytest.mark.parametrize("raw", ["42, 17, 42", '[42, "17", "42"]'])
def test_recipient_ids_are_unique_in_input_order(monkeypatch, raw):
    monkeypatch.setenv("FM_NOTIFICATIONS__AUTHORIZED_USER_IDS", raw)
    settings = Settings(_env_file=None)

    assert settings.notifications.authorized_user_ids == (42, 17)


def test_configuration_repr_masks_all_secrets():
    settings = Settings(
        _env_file=None,
        telegram_api_hash="fixture-hash",
        telegram_bot_token="fixture-token",
        telegram_bot_proxy="localhost:1080:user:fixture-password",
        kwork_cookie="identity=fixture-cookie",
    )

    assert "fixture-" not in repr(settings)
