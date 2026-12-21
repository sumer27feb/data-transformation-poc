
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.models.source_config import SourceConfig
from app.models.target_config import TargetConfig
from app.models.mapping_config import MappingConfig


COMPILER_VERSION = "1.0.0"
SPARK_BASELINE_VERSION = "3.5.0"


class CompilationError(Exception):
    """
    Common exception for transformation compilation failures.
    """

    def __init__(
        self,
        message: str,
        *,
        stage: str = "compilation",
        node_id: str | None = None,
        operation: str | None = None,
        field_pointer: str | None = None,
    ) -> None:

        super().__init__(message)

        self.message = message
        self.stage = stage
        self.node_id = node_id
        self.operation = operation
        self.field_pointer = field_pointer

    def to_dict(self) -> dict[str, Any]:

        return {
            "message": self.message,
            "stage": self.stage,
            "node_id": self.node_id,
            "operation": self.operation,
            "field_pointer": self.field_pointer,
        }


@dataclass
class CompilationContext:
    """
    In-memory context for a single compilation request.

    Contains resolved configuration artifacts and registry
    definitions. Does not perform data processing or S3 I/O.
    """

    source_config: SourceConfig
    target_config: TargetConfig
    mapping_config: MappingConfig

    data_type_registry: dict[str, Any]
    transformation_registry: dict[str, Any]

    compiler_version: str = field(
        default=COMPILER_VERSION,
        init=False,
    )

    spark_version: str = field(
        default=SPARK_BASELINE_VERSION,
        init=False,
    )

    _operation_index: dict[
        tuple[str, int],
        dict[str, Any]
    ] = field(
        default_factory=dict,
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:

        self._validate_config_references()
        self._validate_registry_versions()
        self._build_operation_index()

    @property
    def source_schema(self) -> dict[str, Any]:

        return self.source_config.schema_

    @property
    def target_schema(self) -> dict[str, Any]:

        return self.target_config.schema_

    @property
    def logical_types(self) -> dict[str, Any]:

        return self.data_type_registry["logical_types"]

    @property
    def type_groups(self) -> dict[str, list[str]]:

        return self.data_type_registry["type_groups"]

    def _validate_config_references(self) -> None:

        source_ref = self.mapping_config.source
        target_ref = self.mapping_config.target

        if (
            source_ref.source_id
            != self.source_config.source_id
        ):
            raise CompilationError(
                "SourceConfig ID does not match "
                "the MappingConfig reference.",
                stage="context",
            )

        if (
            source_ref.version
            != self.source_config.version
        ):
            raise CompilationError(
                "SourceConfig version does not match "
                "the MappingConfig reference.",
                stage="context",
            )

        if (
            target_ref.target_id
            != self.target_config.target_id
        ):
            raise CompilationError(
                "TargetConfig ID does not match "
                "the MappingConfig reference.",
                stage="context",
            )

        if (
            target_ref.version
            != self.target_config.version
        ):
            raise CompilationError(
                "TargetConfig version does not match "
                "the MappingConfig reference.",
                stage="context",
            )

    def _validate_registry_versions(self) -> None:

        data_type_metadata = (
            self.data_type_registry.get("metadata", {})
        )

        transformation_metadata = (
            self.transformation_registry.get("metadata", {})
        )

        actual_data_type_version = (
            data_type_metadata.get("version")
        )

        actual_transformation_version = (
            transformation_metadata.get("version")
        )

        expected_data_type_version = (
            self.mapping_config.data_type_registry_version
        )

        expected_transformation_version = (
            self.mapping_config.transformation_registry_version
        )

        if (
            actual_data_type_version
            != expected_data_type_version
        ):
            raise CompilationError(
                "Data Type Registry version mismatch. "
                f"Expected {expected_data_type_version}, "
                f"received {actual_data_type_version}.",
                stage="context",
            )

        if (
            actual_transformation_version
            != expected_transformation_version
        ):
            raise CompilationError(
                "Transformation Registry version mismatch. "
                f"Expected {expected_transformation_version}, "
                f"received {actual_transformation_version}.",
                stage="context",
            )

        required_data_type_version = (
            transformation_metadata.get(
                "data_type_registry_version"
            )
        )

        if (
            required_data_type_version
            != actual_data_type_version
        ):
            raise CompilationError(
                "Transformation Registry is incompatible "
                "with the loaded Data Type Registry.",
                stage="context",
            )

        for registry_name, metadata in (
            ("Data Type Registry", data_type_metadata),
            (
                "Transformation Registry",
                transformation_metadata,
            ),
        ):

            baseline = metadata.get(
                "spark_baseline_version"
            )

            if baseline != self.spark_version:
                raise CompilationError(
                    f"{registry_name} Spark baseline mismatch. "
                    f"Expected {self.spark_version}, "
                    f"received {baseline}.",
                    stage="context",
                )

    def _build_operation_index(self) -> None:

        transformations = (
            self.transformation_registry.get(
                "transformations"
            )
        )

        if not isinstance(transformations, list):
            raise CompilationError(
                "Transformation Registry must contain "
                "a transformations list.",
                stage="context",
            )

        for definition in transformations:

            if not isinstance(definition, dict):
                raise CompilationError(
                    "Invalid transformation definition.",
                    stage="context",
                )

            operation_id = definition.get("id")
            version = definition.get("version")

            if (
                not isinstance(operation_id, str)
                or not operation_id.strip()
                or type(version) is not int
                or version < 1
            ):
                raise CompilationError(
                    "Transformation definition contains "
                    "an invalid ID or version.",
                    stage="context",
                )

            key = (operation_id, version)

            if key in self._operation_index:
                raise CompilationError(
                    "Duplicate transformation definition: "
                    f"{operation_id}, version {version}.",
                    stage="context",
                    operation=operation_id,
                )

            self._operation_index[key] = definition

    def get_operation(
        self,
        operation_id: str,
        version: int,
        *,
        node_id: str | None = None,
    ) -> dict[str, Any]:

        key = (operation_id, version)

        definition = self._operation_index.get(key)

        if definition is None:
            raise CompilationError(
                f"Unknown transformation: {operation_id}, "
                f"version {version}.",
                stage="operation_resolution",
                node_id=node_id,
                operation=operation_id,
            )

        if not definition.get("enabled", False):
            raise CompilationError(
                f"Transformation is disabled: {operation_id}.",
                stage="operation_resolution",
                node_id=node_id,
                operation=operation_id,
            )

        return definition

    def get_handler_id(
        self,
        operation_id: str,
        version: int,
        *,
        node_id: str | None = None,
    ) -> str:

        definition = self.get_operation(
            operation_id,
            version,
            node_id=node_id,
        )

        handler_id = (
            definition.get("execution", {})
            .get("pyspark", {})
            .get("handler_id")
        )

        if (
            not isinstance(handler_id, str)
            or not handler_id.strip()
        ):
            raise CompilationError(
                "Transformation has no valid "
                "PySpark handler identifier.",
                stage="operation_resolution",
                node_id=node_id,
                operation=operation_id,
            )

        return handler_id

    def get_logical_type(
        self,
        type_name: str,
    ) -> dict[str, Any]:

        definition = self.logical_types.get(type_name)

        if definition is None:
            raise CompilationError(
                f"Unknown logical type: {type_name}.",
                stage="type_resolution",
            )

        return definition

    def get_type_group(
        self,
        group_name: str,
    ) -> list[str]:

        group = self.type_groups.get(group_name)

        if group is None:
            raise CompilationError(
                f"Unknown type group: {group_name}.",
                stage="type_resolution",
            )

        return group

    def get_enabled_operations(
        self,
    ) -> list[dict[str, Any]]:

        return [
            definition
            for definition in self._operation_index.values()
            if definition.get("enabled", False)
        ]
