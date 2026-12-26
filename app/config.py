"""Application configuration loaded from environment and local dotenv."""

from pathlib import Path
from typing import Annotated, Literal
import json
import re
from datetime import timedelta, timezone, tzinfo
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    PositiveInt,
    SecretStr,
    field_validator,
)
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class CollectionConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    interval_seconds: PositiveInt = 300
    queue_capacity: PositiveInt = 100
    processing_workers: PositiveInt = 2


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fl_ru: bool = True
    kwork: bool = False
    youdo: bool = False
    telegram: bool = False


class BrowserSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = False
    headless: bool = True
    concurrency: PositiveInt = 2


class ProcessingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    include_keywords: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    max_age_days: PositiveInt | None = None
    minimum_budget: Decimal | None = Field(default=None, ge=0)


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
        if not isinstance(value, (list, tuple)):
            raise ValueError("Expected a list of Telegram user IDs")
        ids = []
        for item in value:
            if isinstance(item, str) and re.fullmatch(r"[0-9]+", item.strip()):
                item = int(item)
            if type(item) is not int or not 0 < item < 2**63:
                raise ValueError("Expected a positive Telegram user ID")
            ids.append(item)
        return tuple(dict.fromkeys(ids))


def application_timezone(value: str) -> tzinfo:
    if value == "UTC":
        return timezone.utc
    offset = re.fullmatch(r"([+-])([01]\d|2[0-3]):([0-5]\d)", value)
    if offset is not None:
        sign, hours, minutes = offset.groups()
        delta = timedelta(hours=int(hours), minutes=int(minutes))
        return timezone(-delta if sign == "-" else delta)
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError("Use UTC, a UTC offset such as +03:00, or an installed IANA timezone") from None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FM_",
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        env_nested_delimiter="__",
        extra="ignore",
        hide_input_in_errors=True,
        populate_by_name=True,
    )

    database_path: Path = Path("data/freelance_monitor.sqlite3")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    timezone: Annotated[str, Field(min_length=1, max_length=128)] = "UTC"
    telegram_api_id: PositiveInt | None = Field(
        default=None,
        validation_alias=AliasChoices("FM_TELEGRAM_API_ID", "TG_API_ID"),
    )
    telegram_api_hash: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("FM_TELEGRAM_API_HASH", "TG_API_HASH"),
    )
    telegram_bot_token: SecretStr | None = None
    kwork_cookie: SecretStr | None = None
    telegram_bot_proxy: SecretStr | None = None
    telegram_session_path: Path = Path("telegram_session.session")
    telegram_sources: tuple[str, ...] = ()
    sources: SourcesConfig = Field(default_factory=SourcesConfig)
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    processing: ProcessingSettings = Field(default_factory=ProcessingSettings)
    collection: CollectionConfig = Field(default_factory=CollectionConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        application_timezone(value)
        return value
