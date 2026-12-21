
import json
import re

from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.core.config import (
    S3_MAPPING_CONFIG_PREFIX
)

from app.models.mapping_config import (
    MappingConfig,
    MappingConfigCreate,
    MappingConfigVersionCreate,
    MappingConfigSummary
)

from app.services.s3_service import S3Service

from app.services.mapping_validation_service import (
    validate_mapping_config
)


# --------------------------------------------------
# Service exceptions
# --------------------------------------------------

class MappingConfigNotFound(Exception):
    pass


class MappingConfigConflict(Exception):
    pass


class MappingConfigStorageError(Exception):
    pass


# --------------------------------------------------
# Storage helpers
# --------------------------------------------------

def _config_prefix(
    mapping_id: UUID | None = None
) -> str:

    prefix = (
        S3_MAPPING_CONFIG_PREFIX.rstrip("/") + "/"
    )

    if mapping_id is not None:

        return f"{prefix}{mapping_id}/"

    return prefix


def _config_key(
    mapping_id: UUID,
    version: int
) -> str:

    return (
        f"{_config_prefix(mapping_id)}"
        f"v{version}.json"
    )


def _write_config(
    storage: S3Service,
    config: MappingConfig
) -> None:

    storage.write_json(
        key=_config_key(
            config.mapping_id,
            config.version
        ),
        data=config.model_dump(
            mode="json"
        )
    )


def _read_config(
    storage: S3Service,
    mapping_id: UUID,
    version: int
) -> MappingConfig:

    try:

        data = storage.read_json(
            key=_config_key(
                mapping_id,
                version
            )
        )

        config = MappingConfig.model_validate(data)

    except ValueError as e:

        raise MappingConfigStorageError(
            "Invalid MappingConfig artifact in storage"
        ) from e

    if (
        config.mapping_id != mapping_id
        or config.version != version
    ):

        raise MappingConfigStorageError(
            "Stored metadata does not match the object key"
        )

    return config


def _to_summary(
    config: MappingConfig
) -> MappingConfigSummary:

    return MappingConfigSummary.model_validate({
        **config.model_dump(
            exclude={"nodes"}
        ),
        "node_count": len(config.nodes)
    })


# --------------------------------------------------
# Discover existing versions
# --------------------------------------------------

def _discover_versions(
    storage: S3Service,
    mapping_id: UUID | None = None
) -> dict[UUID, list[int]]:

    keys = storage.list_object_keys(
        prefix=_config_prefix(mapping_id)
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
    mapping_id: UUID
) -> list[int]:

    grouped = _discover_versions(
        storage,
        mapping_id
    )

    versions = grouped.get(
        mapping_id,
        []
    )

    if not versions:

        raise MappingConfigNotFound(
            "MappingConfig not found"
        )

    return versions


# --------------------------------------------------
# Extract configuration content
# --------------------------------------------------

def _content(
    config: MappingConfigCreate
) -> dict:

    return config.model_dump(
        mode="json",
        include=set(
            MappingConfigCreate.model_fields
        )
    )


# --------------------------------------------------
# Create a new MappingConfig
# --------------------------------------------------

def create_mapping_config(
    request: MappingConfigCreate
) -> MappingConfig:

    validated = validate_mapping_config(
        request
    )

    now = datetime.now(timezone.utc)

    config = MappingConfig(
        **_content(validated),
        mapping_id=uuid4(),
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
# List saved MappingConfigs
# --------------------------------------------------

def list_mapping_configs() -> list[MappingConfigSummary]:

    storage = S3Service()

    grouped = _discover_versions(storage)

    configs = []

    for mapping_id, versions in grouped.items():

        latest_version = versions[0]

        config = _read_config(
            storage,
            mapping_id,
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
# Retrieve MappingConfig
# --------------------------------------------------

def get_mapping_config(
    mapping_id: UUID,
    version: int | None = None
) -> MappingConfig:

    storage = S3Service()

    if version is None:

        versions = _get_versions(
            storage,
            mapping_id
        )

        version = versions[0]

    return _read_config(
        storage,
        mapping_id,
        version
    )


# --------------------------------------------------
# Retrieve version history
# --------------------------------------------------

def list_mapping_config_versions(
    mapping_id: UUID
) -> list[MappingConfigSummary]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        mapping_id
    )

    history = []

    for version in versions:

        config = _read_config(
            storage,
            mapping_id,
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
    current: MappingConfig,
    request: MappingConfigCreate
) -> bool:

    current_content = json.dumps(
        _content(current),
        sort_keys=True,
        allow_nan=False
    )

    requested_content = json.dumps(
        _content(request),
        sort_keys=True,
        allow_nan=False
    )

    return current_content != requested_content


# --------------------------------------------------
# Create a new version
# --------------------------------------------------

def create_mapping_config_version(
    mapping_id: UUID,
    request: MappingConfigVersionCreate
) -> tuple[MappingConfig, bool]:

    storage = S3Service()

    versions = _get_versions(
        storage,
        mapping_id
    )

    latest_version = versions[0]

    if request.base_version != latest_version:

        raise MappingConfigConflict(
            f"Base version v{request.base_version} "
            f"is outdated. "
            f"Latest version is v{latest_version}."
        )

    current = _read_config(
        storage,
        mapping_id,
        latest_version
    )

    validated = validate_mapping_config(
        request
    )

    if not _has_changes(
        current,
        validated
    ):

        return current, False

    config = MappingConfig(
        **_content(validated),
        mapping_id=mapping_id,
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
