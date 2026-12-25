"""Configuration without environment changes or import-time I/O."""

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class Settings(BaseModel):
    """Remote query and independent local filtering settings."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    category: int | None = Field(default=None, gt=0)
    search: str | None = None
    keywords: tuple[str, ...] = ()
    mode: Literal["AND", "OR"] = "OR"
    fields: tuple[Literal["title", "description"], ...] = (
        "title", "description"
    )
    cookie: SecretStr = SecretStr("")
    timeout: float = Field(default=20, gt=0, allow_inf_nan=False)
    interval: float = Field(default=2, ge=0, allow_inf_nan=False)
    retries: int = Field(default=2, ge=0, le=5)
    max_retry_after: float = Field(default=60, ge=0, allow_inf_nan=False)
    max_bytes: int = Field(default=5_000_000, gt=0)
    trust_env: bool = True

    @model_validator(mode="after")
    def check_fields(self) -> "Settings":
        if not self.fields:
            raise ValueError("At least one search field is required")
        return self

    def query_params(self) -> dict[str, str]:
        """Only observed web search parameters are emitted."""
        params = {}
        if self.category is not None:
            params["c"] = str(self.category)
        if self.search:
            params["keyword"] = self.search
        return params


def load_cookie(path: Path = Path(".env")) -> SecretStr:
    """Read COOKIE from environment or a simple single-line .env assignment.

    Matching outer quotes are removed; interpolation and inline comments are
    deliberately unsupported, preserving cookie punctuation and equals signs.
    """
    if "COOKIE" in os.environ:
        return SecretStr(os.environ["COOKIE"])
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() == "COOKIE":
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    value = value[1:-1]
                return SecretStr(value)
    return SecretStr("")
