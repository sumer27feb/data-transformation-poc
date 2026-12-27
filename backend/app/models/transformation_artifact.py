
from datetime import datetime
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator
)

from app.models.mapping_config import (
    SourceConfigReference,
    TargetConfigReference
)


# --------------------------------------------------
# Base artifact model
# --------------------------------------------------

class ArtifactModel(BaseModel):

    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------
# MappingConfig reference
# --------------------------------------------------

class MappingConfigReference(ArtifactModel):

    mapping_id: UUID

    version: int = Field(ge=1)


# --------------------------------------------------
# Artifact generation request
# --------------------------------------------------

class TransformationArtifactCreate(ArtifactModel):

    mapping: MappingConfigReference


# --------------------------------------------------
# Persisted transformation artifact
# --------------------------------------------------

class TransformationArtifact(ArtifactModel):

    artifact_id: UUID

    version: int = Field(
        default=1,
        ge=1
    )

    parent_version: int | None = Field(
        default=None,
        ge=1
    )

    name: str = Field(
        min_length=1,
        max_length=100
    )

    description: str = Field(
        default="",
        max_length=2000
    )

    # Configuration provenance

    source: SourceConfigReference

    target: TargetConfigReference

    mapping: MappingConfigReference

    # Compiler provenance

    compiler_version: str = Field(
        min_length=1
    )

    spark_version: str = Field(
        min_length=1
    )

    data_type_registry_version: str = Field(
        min_length=1
    )

    transformation_registry_version: str = Field(
        min_length=1
    )

    # Code integrity

    checksum: str = Field(
        pattern=r"^[a-f0-9]{64}$"
    )

    size_bytes: int = Field(gt=0)

    line_count: int = Field(gt=0)

    # Compilation statistics

    node_count: int = Field(ge=1)

    target_field_count: int = Field(ge=0)

    validation_check_count: int = Field(ge=0)

    native_obligation_count: int = Field(ge=0)

    # Runtime configuration

    spark_settings: dict[str, str]

    # Lifecycle metadata

    created_at: datetime

    # --------------------------------------------------
    # Validate version lineage
    # --------------------------------------------------

    @model_validator(mode="after")
    def validate_version_lineage(self):

        if self.version == 1:

            if self.parent_version is not None:

                raise ValueError(
                    "Artifact version 1 must not "
                    "have a parent version"
                )

        elif self.parent_version != self.version - 1:

            raise ValueError(
                "Parent version must be the "
                "immediately preceding artifact version"
            )

        if (
            self.created_at.tzinfo is None
            or self.created_at.utcoffset() is None
        ):

            raise ValueError(
                "created_at must be timezone-aware"
            )

        return self


# --------------------------------------------------
# Artifact generation response
# --------------------------------------------------

class TransformationArtifactResult(ArtifactModel):

    artifact: TransformationArtifact

    created: bool
