"""Validated, platform-neutral domain models."""

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID, uuid4

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


def to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(to_utc)]
NonEmptyText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ReviewStatus(StrEnum):
    PENDING = "PENDING"
    INTERESTED = "INTERESTED"
    NOT_INTERESTED = "NOT_INTERESTED"


class Source(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: NonEmptyText
    name: NonEmptyText
    enabled: bool = True


class Advertisement(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID = Field(default_factory=uuid4)
    external_id: NonEmptyText
    source_platform: NonEmptyText
    source_name: NonEmptyText
    title: NonEmptyText
    description: str = ""
    original_url: NonEmptyText
    budget: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    currency: NonEmptyText | None = None
    published_at: UtcDatetime | None = None
    collected_at: UtcDatetime = Field(default_factory=utc_now)
    content_hash: NonEmptyText
    review_status: ReviewStatus = ReviewStatus.PENDING
    reviewed_at: UtcDatetime | None = None

    @model_validator(mode="after")
    def validate_review(self) -> Self:
        if (self.review_status == ReviewStatus.PENDING) != (self.reviewed_at is None):
            raise ValueError("Only reviewed advertisements have a review timestamp")
        return self


class NotificationBatch(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: UUID = Field(default_factory=uuid4)
    advertisements: tuple[Advertisement, ...] = Field(min_length=1)
    created_at: UtcDatetime = Field(default_factory=utc_now)

    @model_validator(mode="after")
    def validate_unique_advertisements(self) -> Self:
        ids = {advertisement.id for advertisement in self.advertisements}
        if len(ids) != len(self.advertisements):
            raise ValueError("A batch cannot contain duplicate advertisement IDs")
        return self
