
import re

from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid5, NAMESPACE_URL

from botocore.exceptions import ClientError

from app.core.config import (
    S3_PYSPARK_ARTIFACT_PREFIX
)

from app.models.mapping_config import (
    MappingConfig
)

from app.models.transformation_artifact import (
    MappingConfigReference,
    TransformationArtifact,
    TransformationArtifactResult
)

from app.compiler.script_generator import (
    GeneratedScript
)

from app.services.s3_service import S3Service


# --------------------------------------------------
# Service exceptions
# --------------------------------------------------

class ArtifactNotFound(Exception):
    pass


class ArtifactConflict(Exception):
    pass


class ArtifactStorageError(Exception):
    pass


# --------------------------------------------------
# Artifact identity
# --------------------------------------------------

def generate_artifact_id(
    source_id: UUID,
    target_id: UUID,
    mapping_id: UUID
) -> UUID:

    identity = (
        f"pyspark:"
        f"{source_id}:"
        f"{target_id}:"
        f"{mapping_id}"
    )

    return uuid5(
        NAMESPACE_URL,
        identity
    )


# --------------------------------------------------
# Storage path helpers
# --------------------------------------------------

def _artifact_prefix(
    artifact_id: UUID | None = None
) -> str:

    prefix = (
        S3_PYSPARK_ARTIFACT_PREFIX.rstrip("/")
        + "/"
    )

    if artifact_id is not None:

        return f"{prefix}{artifact_id}/"

    return prefix


def _version_prefix(
    artifact_id: UUID,
    version: int
) -> str:

    if version < 1:

        raise ValueError(
            "Artifact version must be positive"
        )

    return (
        f"{_artifact_prefix(artifact_id)}"
        f"v{version}/"
    )


def _code_key(
    artifact_id: UUID,
    version: int
) -> str:

    return (
        f"{_version_prefix(artifact_id, version)}"
        "transformation.py"
    )


def _metadata_key(
    artifact_id: UUID,
    version: int
) -> str:

    return (
        f"{_version_prefix(artifact_id, version)}"
        "metadata.json"
    )


# --------------------------------------------------
# S3 error classification
# --------------------------------------------------

def _is_not_found(
    exc: ClientError
) -> bool:

    code = exc.response.get(
        "Error", {}
    ).get("Code", "")

    return code in (
        "NoSuchKey",
        "NotFound",
        "404"
    )


def _is_write_conflict(
    exc: ClientError
) -> bool:

    code = exc.response.get(
        "Error", {}
    ).get("Code", "")

    return code in (
        "PreconditionFailed",
        "ConditionalRequestConflict",
        "412",
        "409"
    )


# --------------------------------------------------
# Discover artifact revisions
# --------------------------------------------------

def _discover_objects(
    storage: S3Service,
    artifact_id: UUID | None = None
) -> dict[UUID, dict[int, set[str]]]:

    root_prefix = _artifact_prefix()

    keys = storage.list_object_keys(
        prefix=_artifact_prefix(artifact_id)
    )

    grouped: dict[
        UUID,
        dict[int, set[str]]
    ] = {}

    for key in keys:

        if not key.startswith(root_prefix):

            continue

        relative_key = key[len(root_prefix):]

        parts = relative_key.split("/")

        if len(parts) != 3:

            continue

        id_part, version_part, filename = parts

        try:

            discovered_id = UUID(id_part)

        except ValueError:

            continue

        if str(discovered_id) != id_part:

            continue

        if (
            artifact_id is not None
            and discovered_id != artifact_id
        ):

            continue

        match = re.fullmatch(
            r"v([1-9][0-9]*)",
            version_part
        )

        if not match:

            continue

        if filename not in (
            "transformation.py",
            "metadata.json"
        ):

            continue

        version = int(match.group(1))

        grouped.setdefault(
            discovered_id, {}
        ).setdefault(
            version, set()
        ).add(filename)

    return grouped


def _discover_versions(
    storage: S3Service,
    artifact_id: UUID | None = None
) -> dict[UUID, list[int]]:

    objects = _discover_objects(
        storage,
        artifact_id
    )

    grouped: dict[UUID, list[int]] = {}

    required_files = {
        "transformation.py",
        "metadata.json"
    }

    for discovered_id, revisions in objects.items():

        versions = [

            version

            for version, files in revisions.items()

            if required_files.issubset(files)
        ]

        if versions:

            grouped[discovered_id] = sorted(
                versions,
                reverse=True
            )

    return grouped


def _get_versions(
    storage: S3Service,
    artifact_id: UUID
) -> list[int]:

    grouped = _discover_versions(
        storage,
        artifact_id
    )

    versions = grouped.get(
        artifact_id,
        []
    )

    if not versions:

        raise ArtifactNotFound(
            "Transformation artifact not found"
        )

    return versions


# --------------------------------------------------
# Read and validate artifact metadata
# --------------------------------------------------

def _read_metadata(
    storage: S3Service,
    artifact_id: UUID,
    version: int
) -> TransformationArtifact:

    try:

        data = storage.read_json(
            key=_metadata_key(
                artifact_id,
                version
            )
        )

        artifact = (
            TransformationArtifact.model_validate(
                data
            )
        )

    except ClientError as exc:

        if _is_not_found(exc):

            raise ArtifactNotFound(
                "Artifact revision not found"
            ) from exc

        raise

    except ValueError as exc:

        raise ArtifactStorageError(
            "Invalid artifact metadata in storage"
        ) from exc

    if (
        artifact.artifact_id != artifact_id
        or artifact.version != version
    ):

        raise ArtifactStorageError(
            "Stored artifact metadata does not "
            "match the object key"
        )

    expected_id = generate_artifact_id(
        source_id=artifact.source.source_id,
        target_id=artifact.target.target_id,
        mapping_id=artifact.mapping.mapping_id
    )

    if expected_id != artifact_id:

        raise ArtifactStorageError(
            "Artifact identity does not match "
            "its configuration references"
        )

    return artifact


# --------------------------------------------------
# Verify stored PySpark code
# --------------------------------------------------

def _read_verified_code(
    storage: S3Service,
    artifact: TransformationArtifact
) -> str:

    try:

        code = storage.read_text(
            key=_code_key(
                artifact.artifact_id,
                artifact.version
            )
        )

    except ClientError as exc:

        if _is_not_found(exc):

            raise ArtifactStorageError(
                "Artifact metadata exists but "
                "PySpark code is missing"
            ) from exc

        raise

    except UnicodeDecodeError as exc:

        raise ArtifactStorageError(
            "Stored PySpark code is not valid UTF-8"
        ) from exc

    encoded_code = code.encode("utf-8")

    checksum = sha256(
        encoded_code
    ).hexdigest()

    if checksum != artifact.checksum:

        raise ArtifactStorageError(
            "Stored PySpark checksum mismatch"
        )

    if len(encoded_code) != artifact.size_bytes:

        raise ArtifactStorageError(
            "Stored PySpark file size mismatch"
        )

    if len(code.splitlines()) != artifact.line_count:

        raise ArtifactStorageError(
            "Stored PySpark line count mismatch"
        )

    return code


# --------------------------------------------------
# Validate generated script provenance
# --------------------------------------------------

def _validate_generated_script(
    mapping: MappingConfig,
    generated_script: GeneratedScript
) -> None:

    if (
        generated_script.mapping_id
        != str(mapping.mapping_id)
        or generated_script.mapping_version
        != mapping.version
    ):

        raise ValueError(
            "Generated script does not match "
            "the supplied MappingConfig"
        )

    if not generated_script.code.strip():

        raise ValueError(
            "Generated PySpark code is empty"
        )

    if (
        generated_script.node_count
        != len(mapping.nodes)
    ):

        raise ValueError(
            "Generated script node count does "
            "not match the MappingConfig"
        )


# --------------------------------------------------
# Duplicate generation detection
# --------------------------------------------------

def _matches_generation(
    artifact: TransformationArtifact,
    mapping: MappingConfig,
    generated_script: GeneratedScript
) -> bool:

    return (

        artifact.source == mapping.source

        and artifact.target == mapping.target

        and artifact.mapping.mapping_id
        == mapping.mapping_id

        and artifact.mapping.version
        == mapping.version

        and artifact.compiler_version
        == generated_script.compiler_version

        and artifact.spark_version
        == generated_script.spark_version

        and artifact.data_type_registry_version
        == mapping.data_type_registry_version

        and artifact.transformation_registry_version
        == mapping.transformation_registry_version

        and artifact.checksum
        == generated_script.checksum

        and artifact.spark_settings
        == dict(generated_script.spark_settings)
    )


# --------------------------------------------------
# Construct artifact metadata
# --------------------------------------------------

def _build_artifact(
    artifact_id: UUID,
    version: int,
    mapping: MappingConfig,
    generated_script: GeneratedScript
) -> TransformationArtifact:

    return TransformationArtifact(

        artifact_id=artifact_id,

        version=version,

        parent_version=(
            version - 1
            if version > 1
            else None
        ),

        name=mapping.name,

        description=mapping.description,

        source=mapping.source,

        target=mapping.target,

        mapping=MappingConfigReference(
            mapping_id=mapping.mapping_id,
            version=mapping.version
        ),

        compiler_version=(
            generated_script.compiler_version
        ),

        spark_version=(
            generated_script.spark_version
        ),

        data_type_registry_version=(
            mapping.data_type_registry_version
        ),

        transformation_registry_version=(
            mapping.transformation_registry_version
        ),

        checksum=generated_script.checksum,

        size_bytes=len(
            generated_script.code.encode("utf-8")
        ),

        line_count=generated_script.line_count,

        node_count=generated_script.node_count,

        target_field_count=(
            generated_script.target_field_count
        ),

        validation_check_count=(
            generated_script.validation_check_count
        ),

        native_obligation_count=(
            generated_script.native_obligation_count
        ),

        spark_settings=dict(
            generated_script.spark_settings
        ),

        created_at=datetime.now(timezone.utc)
    )


# --------------------------------------------------
# Persist a new immutable artifact revision
# --------------------------------------------------

def _write_artifact(
    storage: S3Service,
    artifact: TransformationArtifact,
    code: str
) -> None:

    code_key = _code_key(
        artifact.artifact_id,
        artifact.version
    )

    metadata_key = _metadata_key(
        artifact.artifact_id,
        artifact.version
    )

    # Write code first.
    # This conditional write also reserves the revision.

    try:

        storage.write_text(
            key=code_key,
            content=code,
            content_type=(
                "text/x-python; charset=utf-8"
            )
        )

    except ClientError as exc:

        if _is_write_conflict(exc):

            raise ArtifactConflict(
                "Artifact revision is already "
                "reserved or persisted"
            ) from exc

        raise

    # Publish metadata only after code persistence.
    # Metadata acts as the completion marker.

    try:

        storage.write_json(
            key=metadata_key,
            data=artifact.model_dump(
                mode="json"
            )
        )

    except Exception as exc:

        raise ArtifactStorageError(
            "PySpark code was written but metadata "
            "persistence could not be confirmed. "
            "Inspect the revision before retrying."
        ) from exc


# --------------------------------------------------
# Save generated PySpark artifact
# --------------------------------------------------

def save_artifact(
    mapping: MappingConfig,
    generated_script: GeneratedScript
) -> TransformationArtifactResult:

    _validate_generated_script(
        mapping,
        generated_script
    )

    artifact_id = generate_artifact_id(
        source_id=mapping.source.source_id,
        target_id=mapping.target.target_id,
        mapping_id=mapping.mapping_id
    )

    storage = S3Service()

    objects = _discover_objects(
        storage,
        artifact_id
    ).get(
        artifact_id,
        {}
    )

    required_files = {
        "transformation.py",
        "metadata.json"
    }

    completed_versions = sorted(

        [

            version

            for version, files in objects.items()

            if required_files.issubset(files)
        ],

        reverse=True
    )

    # Search all completed revisions for duplicates.

    for version in completed_versions:

        existing = _read_metadata(
            storage,
            artifact_id,
            version
        )

        if _matches_generation(
            existing,
            mapping,
            generated_script
        ):

            _read_verified_code(
                storage,
                existing
            )

            return TransformationArtifactResult(
                artifact=existing,
                created=False
            )

    # Do not allocate another revision while an
    # incomplete revision exists.

    incomplete_versions = sorted(

        version

        for version, files in objects.items()

        if not required_files.issubset(files)
    )

    if incomplete_versions:

        raise ArtifactConflict(
            "Artifact contains incomplete revisions: "
            f"{incomplete_versions}. "
            "Recovery is required before "
            "creating a new revision."
        )

    # Ensure revision history is contiguous.

    if completed_versions:

        latest_version = completed_versions[0]

        expected_versions = list(
            range(
                latest_version,
                0,
                -1
            )
        )

        if completed_versions != expected_versions:

            raise ArtifactStorageError(
                "Artifact revision history "
                "contains missing versions"
            )

        next_version = latest_version + 1

    else:

        next_version = 1

    artifact = _build_artifact(
        artifact_id=artifact_id,
        version=next_version,
        mapping=mapping,
        generated_script=generated_script
    )

    _write_artifact(
        storage,
        artifact,
        generated_script.code
    )

    return TransformationArtifactResult(
        artifact=artifact,
        created=True
    )


# --------------------------------------------------
# Retrieve artifact metadata
# --------------------------------------------------

def get_artifact(
    artifact_id: UUID,
    version: int | None = None
) -> TransformationArtifact:

    storage = S3Service()

    if version is None:

        versions = _get_versions(
            storage,
            artifact_id
        )

        version = versions[0]

    return _read_metadata(
        storage,
        artifact_id,
        version
    )


# --------------------------------------------------
# Retrieve verified PySpark code
# --------------------------------------------------

def get_artifact_code(
    artifact_id: UUID,
    version: int | None = None
) -> str:

    storage = S3Service()

    if version is None:

        versions = _get_versions(
            storage,
            artifact_id
        )

        version = versions[0]

    artifact = _read_metadata(
        storage,
        artifact_id,
        version
    )

    return _read_verified_code(
        storage,
        artifact
    )


# --------------------------------------------------
# List artifact version history
# --------------------------------------------------

def list_artifact_versions(
    artifact_id: UUID
) -> list[TransformationArtifact]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        artifact_id
    )

    return [

        _read_metadata(
            storage,
            artifact_id,
            version
        )

        for version in versions
    ]


# --------------------------------------------------
# List latest revision of each artifact
# --------------------------------------------------

def list_artifacts() -> list[
    TransformationArtifact
]:

    storage = S3Service()

    grouped = _discover_versions(
        storage
    )

    artifacts = []

    for artifact_id, versions in grouped.items():

        latest_version = versions[0]

        artifact = _read_metadata(
            storage,
            artifact_id,
            latest_version
        )

        artifacts.append(artifact)

    artifacts.sort(

        key=lambda artifact: artifact.created_at,

        reverse=True
    )

    return artifacts
