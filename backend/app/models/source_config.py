from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator
)


class SourceConfigCreate(BaseModel):

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=100
    )

    description: str = Field(
        default="",
        max_length=2000
    )

    schema_: dict[str, Any] = Field(
        alias="schema"
    )

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):

        if isinstance(value, str):
            return value.strip()

        return value


class SourceConfigVersionCreate(SourceConfigCreate):

    base_version: int = Field(
        ge=1
    )

    change_note: str = Field(
        default="",
        max_length=1000
    )


class SourceConfig(SourceConfigCreate):

    source_id: UUID

    version: int = Field(
        default=1,
        ge=1
    )

    parent_version: int | None = Field(
        default=None,
        ge=1
    )

    change_note: str = Field(
        default="",
        max_length=1000
    )

    created_at: datetime

    updated_at: datetime


class SourceConfigSummary(BaseModel):

    source_id: UUID

    name: str

    description: str

    version: int

    parent_version: int | None = None

    change_note: str = ""

    created_at: datetime

    updated_at: datetime