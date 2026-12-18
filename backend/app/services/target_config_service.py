import json
import re

from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.core.config import S3_TARGET_CONFIG_PREFIX

from app.models.target_config import (
    TargetConfig,
    TargetConfigCreate,
    TargetConfigVersionCreate,
    TargetConfigSummary
)

from app.services.s3_service import S3Service


# --------------------------------------------------
# Service exceptions
# --------------------------------------------------

class TargetConfigNotFound(Exception):
    pass


class TargetConfigConflict(Exception):
    pass


class TargetConfigStorageError(Exception):
    pass


# --------------------------------------------------
# Storage helpers
# --------------------------------------------------

def _config_prefix(
    target_id: UUID | None = None
) -> str:

    prefix = S3_TARGET_CONFIG_PREFIX.rstrip("/") + "/"

    if target_id is not None:
        return f"{prefix}{target_id}/"

    return prefix


def _config_key(
    target_id: UUID,
    version: int
) -> str:

    return (
        f"{_config_prefix(target_id)}"
        f"v{version}.json"
    )


def _write_config(
    storage: S3Service,
    config: TargetConfig
) -> None:

    storage.write_json(
        key=_config_key(
            config.target_id,
            config.version
        ),
        data=config.model_dump(
            mode="json",
            by_alias=True
        )
    )


def _read_config(
    storage: S3Service,
    target_id: UUID,
    version: int
) -> TargetConfig:

    try:

        data = storage.read_json(
            key=_config_key(
                target_id,
                version
            )
        )

        config = TargetConfig.model_validate(data)

    except ValueError as e:

        raise TargetConfigStorageError(
            "Invalid TargetConfig artifact in storage"
        ) from e

    if (
        config.target_id != target_id
        or config.version != version
    ):

        raise TargetConfigStorageError(
            "Stored metadata does not match the object key"
        )

    return config


def _to_summary(
    config: TargetConfig
) -> TargetConfigSummary:

    return TargetConfigSummary.model_validate(
        config.model_dump(
            exclude={"schema_"}
        )
    )


# --------------------------------------------------
# Discover existing versions
# --------------------------------------------------

def _discover_versions(
    storage: S3Service,
    target_id: UUID | None = None
) -> dict[UUID, list[int]]:

    keys = storage.list_object_keys(
        prefix=_config_prefix(target_id)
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
    target_id: UUID
) -> list[int]:

    grouped = _discover_versions(
        storage,
        target_id
    )

    versions = grouped.get(
        target_id,
        []
    )

    if not versions:

        raise TargetConfigNotFound(
            "TargetConfig not found"
        )

    return versions


# --------------------------------------------------
# Create a new TargetConfig
# --------------------------------------------------

def create_target_config(
    request: TargetConfigCreate
) -> TargetConfig:

    now = datetime.now(timezone.utc)

    config = TargetConfig(
        target_id=uuid4(),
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
# List saved TargetConfigs
# --------------------------------------------------

def list_target_configs() -> list[TargetConfigSummary]:

    storage = S3Service()

    grouped = _discover_versions(storage)

    configs = []

    for target_id, versions in grouped.items():

        latest_version = versions[0]

        config = _read_config(
            storage,
            target_id,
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
# Retrieve a TargetConfig
# --------------------------------------------------

def get_target_config(
    target_id: UUID,
    version: int | None = None
) -> TargetConfig:

    storage = S3Service()

    if version is None:

        versions = _get_versions(
            storage,
            target_id
        )

        version = versions[0]

    return _read_config(
        storage,
        target_id,
        version
    )


# --------------------------------------------------
# Retrieve version history
# --------------------------------------------------

def list_target_config_versions(
    target_id: UUID
) -> list[TargetConfigSummary]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        target_id
    )

    history = []

    for version in versions:

        config = _read_config(
            storage,
            target_id,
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
    current: TargetConfig,
    request: TargetConfigVersionCreate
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

def create_target_config_version(
    target_id: UUID,
    request: TargetConfigVersionCreate
) -> tuple[TargetConfig, bool]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        target_id
    )

    latest_version = versions[0]

    if request.base_version != latest_version:

        raise TargetConfigConflict(
            f"Base version v{request.base_version} "
            f"is outdated. "
            f"Latest version is v{latest_version}."
        )

    current = _read_config(
        storage,
        target_id,
        latest_version
    )

    if not _has_changes(
        current,
        request
    ):

        return current, False

    config = TargetConfig(
        target_id=target_id,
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
