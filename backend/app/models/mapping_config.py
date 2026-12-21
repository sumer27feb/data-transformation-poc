from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator
)


class MappingModel(BaseModel):

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------
# Configuration references
# --------------------------------------------------

class SourceConfigReference(MappingModel):

    source_id: UUID

    version: int = Field(ge=1)


class TargetConfigReference(MappingModel):

    target_id: UUID

    version: int = Field(ge=1)


# --------------------------------------------------
# Input bindings
# --------------------------------------------------

class SourceBinding(MappingModel):

    kind: Literal["source"]

    ref: str = Field(min_length=1)

    metadata: dict[str, JsonValue] = Field(
        default_factory=dict
    )


class NodeBinding(MappingModel):

    kind: Literal["node"]

    ref: str = Field(min_length=1)

    metadata: dict[str, JsonValue] = Field(
        default_factory=dict
    )


class LiteralBinding(MappingModel):

    kind: Literal["literal"]

    value: JsonValue

    metadata: dict[str, JsonValue] = Field(
        default_factory=dict
    )


MappingBinding = Annotated[
    SourceBinding | NodeBinding | LiteralBinding,
    Field(discriminator="kind")
]


# --------------------------------------------------
# Transformation node
# --------------------------------------------------

class TransformationNode(MappingModel):

    id: str = Field(min_length=1)

    operation: str = Field(min_length=1)

    version: int = Field(ge=1)

    bindings: dict[str, list[MappingBinding]]

    parameters: dict[str, JsonValue] = Field(
        default_factory=dict
    )

    null_policy: str = "native"

    error_policy: str = "fail"

    target: str | None = None


# --------------------------------------------------
# Create MappingConfig
# --------------------------------------------------

class MappingConfigCreate(MappingModel):

    name: str = Field(
        min_length=1,
        max_length=100
    )

    description: str = Field(
        default="",
        max_length=2000
    )

    source: SourceConfigReference

    target: TargetConfigReference

    data_type_registry_version: str = Field(
        min_length=1
    )

    transformation_registry_version: str = Field(
        min_length=1
    )

    nodes: list[TransformationNode] = Field(
        min_length=1
    )

    @field_validator("name", mode="before")
    @classmethod
    def normalize_name(cls, value):

        if isinstance(value, str):
            return value.strip()

        return value


# --------------------------------------------------
# Create new version
# --------------------------------------------------

class MappingConfigVersionCreate(MappingConfigCreate):

    base_version: int = Field(ge=1)

    change_note: str = Field(
        default="",
        max_length=1000
    )


# --------------------------------------------------
# Persisted MappingConfig
# --------------------------------------------------

class MappingConfig(MappingConfigCreate):

    mapping_id: UUID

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


# --------------------------------------------------
# MappingConfig summary
# --------------------------------------------------

class MappingConfigSummary(MappingModel):

    mapping_id: UUID

    name: str

    description: str

    version: int

    parent_version: int | None = None

    change_note: str = ""

    source: SourceConfigReference

    target: TargetConfigReference

    data_type_registry_version: str

    transformation_registry_version: str

    node_count: int

    created_at: datetime

    updated_at: datetime
