from datetime import datetime
from typing import Any
from uuid import UUID
from jsonschema import Draft202012Validator, SchemaError

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator
)


class TargetSchemaDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: dict[str, Any] = Field(alias="schema")

    @field_validator("schema_")
    @classmethod
    def validate_schema(cls, schema):
        # The transformation engine produces object-valued JSON records.
        if schema.get("type") != "object":
            raise ValueError("Target schema root must have type object")
        dialect = schema.get("$schema")
        if dialect not in (None, "https://json-schema.org/draft/2020-12/schema"):
            raise ValueError("Only JSON Schema Draft 2020-12 is supported")
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            location = "/".join(str(part) for part in exc.path)
            raise ValueError(f"Invalid JSON Schema at {location or 'root'}: {exc.message}") from exc
        return schema


class TargetConfigCreate(TargetSchemaDraft):

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=100
    )

    description: str = Field(
        default="",
        max_length=2000
    )

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):

        if isinstance(value, str):
            return value.strip()

        return value


class TargetConfigVersionCreate(TargetConfigCreate):

    base_version: int = Field(
        ge=1
    )

    change_note: str = Field(
        default="",
        max_length=1000
    )


class TargetConfig(TargetConfigCreate):

    target_id: UUID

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


class TargetConfigSummary(BaseModel):

    target_id: UUID

    name: str

    description: str

    version: int

    parent_version: int | None = None

    change_note: str = ""

    created_at: datetime

    updated_at: datetime


class TargetTemplate(TargetConfigCreate):
    template_id: str
