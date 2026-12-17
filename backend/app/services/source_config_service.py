from datetime import datetime, timezone
from uuid import uuid4
from typing import Any
import json
import re

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from app.services.s3_service import S3Service
from app.services.schema_inference import infer_schema
from app.core.config import S3_SOURCE_CONFIG_PREFIX

from app.models.source_config import (
    SourceConfig,
    SourceConfigCreate,
    SourceConfigVersionCreate,
    SourceConfigSummary
)

from app.services.s3_service import S3Service
from app.services.schema_inference import infer_schema


class SourceConfigNotFound(Exception):
    pass


class SourceConfigConflict(Exception):
    pass


class SourceConfigStorageError(Exception):
    pass

# --------------------------------------------------
# Storage helpers
# --------------------------------------------------

def _config_prefix(
    source_id: UUID | None = None
) -> str:

    prefix = S3_SOURCE_CONFIG_PREFIX.rstrip("/") + "/"

    if source_id is not None:
        return f"{prefix}{source_id}/"

    return prefix


def _config_key(
    source_id: UUID,
    version: int
) -> str:

    return (
        f"{_config_prefix(source_id)}"
        f"v{version}.json"
    )


def _write_config(
    storage: S3Service,
    config: SourceConfig
) -> None:

    storage.write_json(
        key=_config_key(
            config.source_id,
            config.version
        ),
        data=config.model_dump(
            mode="json",
            by_alias=True
        )
    )


def _read_config(
    storage: S3Service,
    source_id: UUID,
    version: int
) -> SourceConfig:

    try:

        data = storage.read_json(
            key=_config_key(
                source_id,
                version
            )
        )

        config = SourceConfig.model_validate(data)

    except ValueError as e:

        raise SourceConfigStorageError(
            "Invalid SourceConfig artifact in storage"
        ) from e

    if (
        config.source_id != source_id
        or config.version != version
    ):
        raise SourceConfigStorageError(
            "Stored metadata does not match the object key"
        )

    return config


def _to_summary(
    config: SourceConfig
) -> SourceConfigSummary:

    return SourceConfigSummary.model_validate(
        config.model_dump(
            exclude={"schema_"}
        )
    )


# --------------------------------------------------
# Discover existing versions
# --------------------------------------------------

def _discover_versions(
    storage: S3Service,
    source_id: UUID | None = None
) -> dict[UUID, list[int]]:

    keys = storage.list_object_keys(
        prefix=_config_prefix(source_id)
    )

    root_prefix = _config_prefix()

    grouped: dict[UUID, list[int]] = {}

    for key in keys:

        if not key.startswith(root_prefix):
            continue

        relative_key = key[len(root_prefix):]

        parts = relative_key.split("/")

        if len(parts) != 2:
            continue

        id_part, filename = parts

        try:
            config_id = UUID(id_part)

        except ValueError:
            continue

        if str(config_id) != id_part:
            continue

        match = re.fullmatch(
            r"v([1-9][0-9]*)\.json",
            filename
        )

        if not match:
            continue

        version = int(match.group(1))

        grouped.setdefault(
            config_id,
            []
        ).append(version)

    for versions in grouped.values():
        versions.sort(reverse=True)

    return grouped


def _get_versions(
    storage: S3Service,
    source_id: UUID
) -> list[int]:

    grouped = _discover_versions(
        storage,
        source_id
    )

    versions = grouped.get(
        source_id,
        []
    )

    if not versions:

        raise SourceConfigNotFound(
            "SourceConfig not found"
        )

    return versions


# --------------------------------------------------
# Existing schema inference
# --------------------------------------------------

def generate_source_schema(
    key: str,
    limit: int = 5
) -> dict[str, Any]:

    storage = S3Service()

    records = storage.preview_source(
        key,
        limit
    )

    return infer_schema(records)


# --------------------------------------------------
# Create a new configuration
# --------------------------------------------------

def create_source_config(
    request: SourceConfigCreate
) -> SourceConfig:

    now = datetime.now(timezone.utc)

    config = SourceConfig(
        source_id=uuid4(),
        name=request.name,
        description=request.description,
        schema=request.schema_,
        version=1,
        parent_version=None,
        change_note="",
        created_at=now,
        updated_at=now
    )

    storage = S3Service()

    _write_config(
        storage,
        config
    )

    return config


# --------------------------------------------------
# List saved configurations
# --------------------------------------------------

def list_source_configs() -> list[SourceConfigSummary]:

    storage = S3Service()

    grouped = _discover_versions(storage)

    configs = []

    for source_id, versions in grouped.items():

        latest_version = versions[0]

        config = _read_config(
            storage,
            source_id,
            latest_version
        )

        configs.append(
            _to_summary(config)
        )

    configs.sort(
        key=lambda config: config.updated_at,
        reverse=True
    )

    return configs


# --------------------------------------------------
# Retrieve a configuration
# --------------------------------------------------

def get_source_config(
    source_id: UUID,
    version: int | None = None
) -> SourceConfig:

    storage = S3Service()

    if version is None:

        versions = _get_versions(
            storage,
            source_id
        )

        version = versions[0]

    return _read_config(
        storage,
        source_id,
        version
    )


# --------------------------------------------------
# Retrieve version history
# --------------------------------------------------

def list_source_config_versions(
    source_id: UUID
) -> list[SourceConfigSummary]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        source_id
    )

    history = []

    for version in versions:

        config = _read_config(
            storage,
            source_id,
            version
        )

        history.append(
            _to_summary(config)
        )

    return history


# --------------------------------------------------
# Compare configuration contents
# --------------------------------------------------

def _has_changes(
    current: SourceConfig,
    request: SourceConfigVersionCreate
) -> bool:

    if current.name != request.name:
        return True

    if current.description != request.description:
        return True

    current_schema = json.dumps(
        current.schema_,
        sort_keys=True,
        allow_nan=False
    )

    requested_schema = json.dumps(
        request.schema_,
        sort_keys=True,
        allow_nan=False
    )

    return current_schema != requested_schema


# --------------------------------------------------
# Create a new version
# --------------------------------------------------

def create_source_config_version(
    source_id: UUID,
    request: SourceConfigVersionCreate
) -> tuple[SourceConfig, bool]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        source_id
    )

    latest_version = versions[0]

    if request.base_version != latest_version:

        raise SourceConfigConflict(
            f"Base version v{request.base_version} "
            f"is outdated. "
            f"Latest version is v{latest_version}."
        )

    current = _read_config(
        storage,
        source_id,
        latest_version
    )

    if not _has_changes(
        current,
        request
    ):

        return current, False

    config = SourceConfig(
        source_id=source_id,
        name=request.name,
        description=request.description,
        schema=request.schema_,
        version=latest_version + 1,
        parent_version=latest_version,
        change_note=request.change_note,
        created_at=current.created_at,
        updated_at=datetime.now(timezone.utc)
    )

    _write_config(
        storage,
        config
    )

    return config, True

def generate_source_schema(
    key: str,
    limit: int = 5
) -> dict[str, Any]:

    s3_service = S3Service()

    records = s3_service.preview_source(key, limit)

    schema = infer_schema(records)

    return schema

def create_source_config(
    request: SourceConfigCreate
) -> SourceConfig:

    source_id = uuid4()

    now = datetime.now(timezone.utc)

    source_config = SourceConfig(
        source_id=source_id,
        name=request.name,
        description=request.description,
        schema=request.schema_,
        version=1,
        created_at=now,
        updated_at=now
    )

    prefix = S3_SOURCE_CONFIG_PREFIX.rstrip("/")

    key = (
        f"{prefix}/"
        f"{source_id}/"
        f"v{source_config.version}.json"
    )

    s3_service = S3Service()

    s3_service.write_json(
        key=key,
        data=source_config.model_dump(
            mode="json",
            by_alias=True
        )
    )

    return source_config