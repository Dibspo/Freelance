"""Validated public result models. Budgets are RUB; hiring rate is percent."""

from decimal import Decimal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl


class Project(BaseModel):
    """One listing; unavailable optional values remain None."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)
    id: int = Field(gt=0)
    title: str = Field(min_length=1)
    description: str = ""
    url: HttpUrl
    desired_budget: Decimal | None = Field(default=None, ge=0)
    maximum_budget: Decimal | None = Field(default=None, ge=0)
    proposals: int | None = Field(default=None, ge=0)
    remaining_time: str | None = None
    client_hiring_rate: Decimal | None = Field(default=None, ge=0, le=100)
    matched_keywords: tuple[str, ...] = ()
    retrieved_at: AwareDatetime


class ParseResult(BaseModel):
    """Parsing output, including rejected rows and optional-field errors."""

    projects: list[Project] = Field(default_factory=list)
    processed: int = 0
    errors: dict[str, int] = Field(default_factory=dict)


class RunResult(ParseResult):
    """Filtered unique projects and complete run statistics."""

    matched: int = 0
    duplicates: int = 0
    elapsed_seconds: float = 0
