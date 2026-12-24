"""Application configuration loaded from environment and local dotenv."""

from pathlib import Path
from typing import Annotated, Literal
import json

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class CollectionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    interval_seconds: PositiveInt = 300
    queue_capacity: PositiveInt = 100


class NotificationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    interval_seconds: PositiveInt = 900
    batch_size: PositiveInt = 20
    authorized_user_ids: Annotated[tuple[int, ...], NoDecode] = ()

    @field_validator("authorized_user_ids", mode="before")
    @classmethod
    def parse_authorized_user_ids(cls, value):
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return ()
            if value.startswith("["):
                value = json.loads(value)
            else:
                value = value.split(",")
        if isinstance(value, (list, tuple)):
            return tuple(int(item) for item in value if str(item).strip())
        return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FM_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        env_nested_delimiter="__",
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_path: Path = Path("data/freelance_monitor.sqlite3")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    telegram_api_id: PositiveInt | None = None
    telegram_api_hash: SecretStr | None = None
    telegram_bot_token: SecretStr | None = None
    telegram_bot_proxy: SecretStr | None = None
    telegram_bot_proxy_type: Literal["http", "socks5"] = "http"
    telegram_session_path: Path = Path("data/telegram.session")
    telegram_sources: tuple[str, ...] = ()
    collection: CollectionConfig = Field(default_factory=CollectionConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
