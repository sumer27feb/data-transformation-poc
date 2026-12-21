
from __future__ import annotations

from copy import deepcopy
from typing import Any, Callable, TypeVar
from uuid import UUID

from botocore.exceptions import (
    BotoCoreError,
    ClientError,
)

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.models.mapping_config import (
    MappingConfig,
)

from app.models.source_config import (
    SourceConfig,
)

from app.models.target_config import (
    TargetConfig,
)

from app.services.mapping_config_service import (
    get_mapping_config,
    MappingConfigNotFound,
    MappingConfigStorageError,
)

from app.services.source_config_service import (
    get_source_config,
    SourceConfigNotFound,
    SourceConfigStorageError,
)

from app.services.target_config_service import (
    get_target_config,
    TargetConfigNotFound,
    TargetConfigStorageError,
)

from app.services.mapping_validation_service import (
    load_registries,
)


ConfigType = TypeVar(
    "ConfigType",
    MappingConfig,
    SourceConfig,
    TargetConfig,
)


# ==================================================
# CONFIGURATION RESOLVER
# ==================================================


class ConfigurationResolver:
    """
    Resolves persisted configuration artifacts
    into a compiler-ready CompilationContext.

    Responsibilities:

    1. Retrieve an exact MappingConfig version.
    2. Retrieve its referenced SourceConfig version.
    3. Retrieve its referenced TargetConfig version.
    4. Load the existing registries.
    5. Construct and validate CompilationContext.

    This component does not:

    - Modify configuration artifacts.
    - Resolve the latest version implicitly.
    - Validate transformation semantics.
    - Generate PySpark expressions.
    - Write anything to S3.
    """

    def __init__(
        self,
        *,
        mapping_loader: Callable[
            [UUID, int],
            MappingConfig
        ] | None = None,

        source_loader: Callable[
            [UUID, int],
            SourceConfig
        ] | None = None,

        target_loader: Callable[
            [UUID, int],
            TargetConfig
        ] | None = None,

        registry_loader: Callable[
            [],
            tuple[
                dict[str, Any],
                dict[str, Any],
            ],
        ] | None = None,
    ) -> None:

        self._mapping_loader = (
            mapping_loader
            if mapping_loader is not None
            else get_mapping_config
        )

        self._source_loader = (
            source_loader
            if source_loader is not None
            else get_source_config
        )

        self._target_loader = (
            target_loader
            if target_loader is not None
            else get_target_config
        )

        self._registry_loader = (
            registry_loader
            if registry_loader is not None
            else load_registries
        )

    # --------------------------------------------------
    # Error construction
    # --------------------------------------------------

    @staticmethod
    def _error(
        message: str,
    ) -> CompilationError:

        return CompilationError(
            message,

            stage="configuration_resolution",
        )

    # --------------------------------------------------
    # Main entry point
    # --------------------------------------------------

    def resolve(
        self,
        mapping_id: UUID | str,
        version: int,
    ) -> CompilationContext:
        """
        Resolve a specific MappingConfig version
        and all its referenced artifacts.

        The version is mandatory to guarantee
        reproducible compilation.
        """

        resolved_id = self._validate_uuid(
            mapping_id,
            label="MappingConfig ID",
        )

        resolved_version = (
            self._validate_version(
                version,

                label="MappingConfig version",
            )
        )

        mapping_config = (
            self._load_mapping_config(
                resolved_id,
                resolved_version,
            )
        )

        source_config = (
            self._load_source_config(
                mapping_config.source.source_id,

                mapping_config.source.version,
            )
        )

        target_config = (
            self._load_target_config(
                mapping_config.target.target_id,

                mapping_config.target.version,
            )
        )

        (
            data_type_registry,
            transformation_registry,
        ) = self._load_registries()

        return self._build_context(
            mapping_config=mapping_config,

            source_config=source_config,

            target_config=target_config,

            data_type_registry=(
                data_type_registry
            ),

            transformation_registry=(
                transformation_registry
            ),
        )

    # --------------------------------------------------
    # UUID validation
    # --------------------------------------------------

    def _validate_uuid(
        self,
        value: UUID | str,
        *,
        label: str,
    ) -> UUID:

        if isinstance(value, UUID):

            return value

        if not isinstance(value, str):

            raise self._error(
                f"{label} must be a valid UUID."
            )

        try:

            return UUID(value)

        except ValueError as error:

            raise self._error(
                f"{label} must be a valid UUID."
            ) from error

    # --------------------------------------------------
    # Version validation
    # --------------------------------------------------

    def _validate_version(
        self,
        value: int,
        *,
        label: str,
    ) -> int:

        # bool is a subclass of int in Python.
        # Explicitly reject boolean versions.

        if type(value) is not int:

            raise self._error(
                f"{label} must be an integer."
            )

        if value < 1:

            raise self._error(
                f"{label} must be greater "
                "than or equal to 1."
            )

        return value

    # --------------------------------------------------
    # Generic configuration retrieval
    # --------------------------------------------------

    def _load_config(
        self,
        *,
        loader: Callable[
            [UUID, int],
            ConfigType
        ],

        config_id: UUID,

        version: int,

        config_name: str,

        expected_type: type[ConfigType],

        id_attribute: str,

        not_found_error: type[Exception],

        storage_error: type[Exception],
    ) -> ConfigType:

        identity = (
            f"{config_name} "
            f"{config_id} "
            f"version {version}"
        )

        try:

            config = loader(
                config_id,
                version,
            )

        except CompilationError:

            raise

        except not_found_error as error:

            raise self._error(
                f"{identity} was not found."
            ) from error

        except storage_error as error:

            raise self._error(
                f"Unable to read {identity}: "
                "invalid or unavailable "
                "configuration artifact."
            ) from error

        except ClientError as error:

            code = str(
                error.response.get(
                    "Error",
                    {},
                ).get(
                    "Code",
                    "Unknown",
                )
            )

            if code in (
                "NoSuchKey",
                "404",
                "NotFound",
            ):

                raise self._error(
                    f"{identity} was not found."
                ) from error

            if code in (
                "AccessDenied",
                "403",
                "Forbidden",
            ):

                raise self._error(
                    f"Access denied while "
                    f"retrieving {identity}."
                ) from error

            raise self._error(
                f"Storage request failed while "
                f"retrieving {identity}. "
                f"Error code: {code}."
            ) from error

        except BotoCoreError as error:

            raise self._error(
                f"AWS communication or "
                f"configuration failure while "
                f"retrieving {identity}."
            ) from error

        except (ValueError, TypeError) as error:

            raise self._error(
                f"Invalid configuration "
                f"artifact for {identity}."
            ) from error

        if not isinstance(
            config,
            expected_type,
        ):

            raise self._error(
                f"Unexpected artifact type "
                f"returned for {identity}."
            )

        actual_id = getattr(
            config,
            id_attribute,
        )

        if actual_id != config_id:

            raise self._error(
                f"{config_name} identity mismatch. "
                f"Requested {config_id}, "
                f"received {actual_id}."
            )

        if config.version != version:

            raise self._error(
                f"{config_name} version mismatch. "
                f"Requested version {version}, "
                f"received version "
                f"{config.version}."
            )

        # Isolate the compilation context from
        # any mutable configuration object
        # retained by the persistence layer.

        return config.model_copy(
            deep=True
        )

    # --------------------------------------------------
    # MappingConfig retrieval
    # --------------------------------------------------

    def _load_mapping_config(
        self,
        mapping_id: UUID,
        version: int,
    ) -> MappingConfig:

        return self._load_config(
            loader=self._mapping_loader,

            config_id=mapping_id,

            version=version,

            config_name="MappingConfig",

            expected_type=MappingConfig,

            id_attribute="mapping_id",

            not_found_error=(
                MappingConfigNotFound
            ),

            storage_error=(
                MappingConfigStorageError
            ),
        )

    # --------------------------------------------------
    # SourceConfig retrieval
    # --------------------------------------------------

    def _load_source_config(
        self,
        source_id: UUID,
        version: int,
    ) -> SourceConfig:

        source_id = self._validate_uuid(
            source_id,

            label="Referenced SourceConfig ID",
        )

        version = self._validate_version(
            version,

            label=(
                "Referenced SourceConfig version"
            ),
        )

        return self._load_config(
            loader=self._source_loader,

            config_id=source_id,

            version=version,

            config_name="SourceConfig",

            expected_type=SourceConfig,

            id_attribute="source_id",

            not_found_error=(
                SourceConfigNotFound
            ),

            storage_error=(
                SourceConfigStorageError
            ),
        )

    # --------------------------------------------------
    # TargetConfig retrieval
    # --------------------------------------------------

    def _load_target_config(
        self,
        target_id: UUID,
        version: int,
    ) -> TargetConfig:

        target_id = self._validate_uuid(
            target_id,

            label="Referenced TargetConfig ID",
        )

        version = self._validate_version(
            version,

            label=(
                "Referenced TargetConfig version"
            ),
        )

        return self._load_config(
            loader=self._target_loader,

            config_id=target_id,

            version=version,

            config_name="TargetConfig",

            expected_type=TargetConfig,

            id_attribute="target_id",

            not_found_error=(
                TargetConfigNotFound
            ),

            storage_error=(
                TargetConfigStorageError
            ),
        )

    # --------------------------------------------------
    # Registry retrieval
    # --------------------------------------------------

    def _load_registries(
        self,
    ) -> tuple[
        dict[str, Any],
        dict[str, Any],
    ]:

        try:

            registries = (
                self._registry_loader()
            )

        except FileNotFoundError as error:

            raise self._error(
                "Required compiler registry "
                "file was not found."
            ) from error

        except PermissionError as error:

            raise self._error(
                "Permission denied while "
                "reading compiler registries."
            ) from error

        except (ValueError, TypeError) as error:

            raise self._error(
                "Compiler registry contains "
                "invalid data."
            ) from error

        except OSError as error:

            raise self._error(
                "Unable to read compiler "
                "registry files."
            ) from error

        if (
            not isinstance(
                registries,
                tuple,
            )

            or len(registries) != 2
        ):

            raise self._error(
                "Registry loader must return "
                "the data type registry and "
                "transformation registry."
            )

        (
            data_type_registry,
            transformation_registry,
        ) = registries

        if not isinstance(
            data_type_registry,
            dict,
        ):

            raise self._error(
                "Data type registry must "
                "contain a JSON object."
            )

        if not isinstance(
            transformation_registry,
            dict,
        ):

            raise self._error(
                "Transformation registry must "
                "contain a JSON object."
            )

        # The existing registry loader is cached.
        # Deep copies prevent compiler components
        # from mutating shared cached registries.

        return (
            deepcopy(data_type_registry),

            deepcopy(transformation_registry),
        )

    # --------------------------------------------------
    # CompilationContext construction
    # --------------------------------------------------

    def _build_context(
        self,
        *,
        mapping_config: MappingConfig,

        source_config: SourceConfig,

        target_config: TargetConfig,

        data_type_registry: dict[str, Any],

        transformation_registry: dict[str, Any],
    ) -> CompilationContext:

        try:

            return CompilationContext(
                source_config=source_config,

                target_config=target_config,

                mapping_config=mapping_config,

                data_type_registry=(
                    data_type_registry
                ),

                transformation_registry=(
                    transformation_registry
                ),
            )

        except CompilationError:

            # Preserve the original context
            # validation stage and diagnostics.

            raise

        except (
            KeyError,
            TypeError,
            ValueError,
        ) as error:

            raise self._error(
                "Unable to construct "
                "CompilationContext because "
                "a configuration or registry "
                "contract is invalid."
            ) from error


# ==================================================
# PUBLIC CONVENIENCE FUNCTION
# ==================================================


def resolve_compilation_context(
    mapping_id: UUID | str,
    version: int,
) -> CompilationContext:
    """
    Resolve persisted configuration artifacts
    using the default persistence services.
    """

    resolver = ConfigurationResolver()

    return resolver.resolve(
        mapping_id,
        version,
    )
