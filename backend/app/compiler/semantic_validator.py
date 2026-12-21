
from __future__ import annotations

import json
import math

from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Mapping

from jsonschema import Draft202012Validator

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.execution_planner import (
    ExecutionPlan,
    PlannedNode,
)

from app.compiler.schema_resolver import (
    SchemaResolver,
    ResolvedField,
    get_properties,
    get_required_fields,
    path_to_pointer,
)

from app.compiler.type_system import (
    TypeSystem,
    LogicalType,
)

from app.models.mapping_config import (
    SourceBinding,
    NodeBinding,
    LiteralBinding,
)


# ==================================================
# INTERNAL SEMANTIC MODELS
# ==================================================


@dataclass(frozen=True)
class RuntimeCheck:
    """
    A validation requirement that cannot be
    completely evaluated during compilation.

    The expression compiler and script generator
    must implement these checks at runtime.
    """

    kind: str

    node_id: str

    operation: str

    field_pointer: str | None = None

    details: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class ResolvedBinding:
    """
    A transformation input with its resolved type.

    Original binding order and occurrences
    are preserved.
    """

    port_id: str

    occurrence: int

    binding: SourceBinding | NodeBinding | LiteralBinding

    data_type: LogicalType

    source_field: ResolvedField | None = None

    @property
    def kind(self) -> str:

        return self.binding.kind

    @property
    def metadata(self) -> dict[str, Any]:

        return self.binding.metadata

    @property
    def reference(self) -> str | None:

        if isinstance(
            self.binding,
            (SourceBinding, NodeBinding),
        ):

            return self.binding.ref

        return None


@dataclass(frozen=True)
class ValidatedNode:
    """
    A planned transformation with resolved
    input and output types.
    """

    planned_node: PlannedNode

    bindings: Mapping[
        str,
        tuple[ResolvedBinding, ...]
    ]

    parameters: Mapping[str, Any]

    output_type: LogicalType

    target_type: LogicalType | None

    runtime_checks: tuple[RuntimeCheck, ...]

    @property
    def node_id(self) -> str:

        return self.planned_node.node_id

    @property
    def operation(self) -> str:

        return self.planned_node.operation

    @property
    def handler_id(self) -> str:

        return self.planned_node.handler_id

    @property
    def target(self) -> str | None:

        return self.planned_node.target

    @property
    def null_policy(self) -> str:

        return self.planned_node.node.null_policy

    @property
    def error_policy(self) -> str:

        return self.planned_node.node.error_policy

    def get_input_types(
        self,
        port_id: str,
    ) -> tuple[LogicalType, ...]:

        return tuple(
            binding.data_type

            for binding in self.bindings.get(
                port_id,
                (),
            )
        )


@dataclass(frozen=True)
class ValidatedExecutionPlan:
    """
    Semantically validated transformation graph.

    This is the input contract for the
    expression compilation stage.
    """

    execution_plan: ExecutionPlan

    nodes: tuple[ValidatedNode, ...]

    node_index: Mapping[str, ValidatedNode]

    source_types: Mapping[str, LogicalType]

    target_types: Mapping[str, LogicalType]

    runtime_checks: tuple[RuntimeCheck, ...]

    @property
    def node_count(self) -> int:

        return len(self.nodes)

    @property
    def target_count(self) -> int:

        return len(self.target_types)

    @property
    def runtime_check_count(self) -> int:

        return len(self.runtime_checks)

    def get_node(
        self,
        node_id: str,
    ) -> ValidatedNode:

        node = self.node_index.get(node_id)

        if node is None:

            raise CompilationError(
                f"Validated node does not exist: "
                f"{node_id!r}.",
                stage="semantic_validation",
                node_id=node_id,
            )

        return node

    def get_output_type(
        self,
        node_id: str,
    ) -> LogicalType:

        return self.get_node(
            node_id
        ).output_type

    def to_dict(self) -> dict[str, Any]:

        return {
            "node_count": self.node_count,

            "target_count": self.target_count,

            "runtime_check_count": (
                self.runtime_check_count
            ),

            "source_types": {
                pointer: value.describe()

                for pointer, value
                in self.source_types.items()
            },

            "target_types": {
                pointer: value.describe()

                for pointer, value
                in self.target_types.items()
            },

            "nodes": [
                {
                    "node_id": node.node_id,

                    "operation": node.operation,

                    "handler_id": node.handler_id,

                    "output_type": (
                        node.output_type.describe()
                    ),

                    "target": node.target,

                    "target_type": (
                        node.target_type.describe()
                        if node.target_type
                        else None
                    ),

                    "inputs": {
                        port: [
                            {
                                "kind": binding.kind,

                                "occurrence": (
                                    binding.occurrence
                                ),

                                "reference": (
                                    binding.reference
                                ),

                                "type": (
                                    binding.data_type
                                    .describe()
                                ),
                            }

                            for binding in bindings
                        ]

                        for port, bindings
                        in node.bindings.items()
                    },
                }

                for node in self.nodes
            ],

            "runtime_checks": [
                {
                    "kind": check.kind,

                    "node_id": check.node_id,

                    "operation": check.operation,

                    "field_pointer": (
                        check.field_pointer
                    ),

                    "details": (
                        dict(check.details)
                        if check.details
                        else {}
                    ),
                }

                for check in self.runtime_checks
            ],
        }


# ==================================================
# SEMANTIC VALIDATOR
# ==================================================


class SemanticValidator:

    SUPPORTED_CONSTRAINT_RULES = frozenset({
        "allowed_cast",
        "literal_matches_type",
        "common_type",
        "typed_unique_mapping_entries",
        "list_matches_input",
        "equality_comparable_element",
        "orderable_element",
        "array_element_type",
        "element_compatible",
        "unique_binding_names",
        "equal_occurrences",
        "non_null_unique_map_keys",
        "parameter_type_in",
    })

    def __init__(
        self,
        context: CompilationContext,
    ) -> None:

        self.context = context

        self.types = TypeSystem(
            context.data_type_registry
        )

        self.source_resolver = SchemaResolver(
            context.source_schema,
            schema_name="SourceConfig",
        )

        self.target_resolver = SchemaResolver(
            context.target_schema,
            schema_name="TargetConfig",
        )

        self.definitions = (
            context.transformation_registry.get(
                "$defs",
                {},
            )
        )

    # --------------------------------------------------
    # Error construction
    # --------------------------------------------------

    def _error(
        self,
        message: str,
        *,
        node: PlannedNode | None = None,
        field_pointer: str | None = None,
    ) -> CompilationError:

        return CompilationError(
            message,

            stage="semantic_validation",

            node_id=(
                node.node_id
                if node is not None
                else None
            ),

            operation=(
                node.operation
                if node is not None
                else None
            ),

            field_pointer=field_pointer,
        )

    # --------------------------------------------------
    # Main validation entry point
    # --------------------------------------------------

    def validate(
        self,
        plan: ExecutionPlan,
    ) -> ValidatedExecutionPlan:

        self._validate_registry_constraints()

        self._validate_plan_identity(plan)

        self._validate_target_coverage(plan)

        validated_nodes: list[
            ValidatedNode
        ] = []

        validated_index: dict[
            str,
            ValidatedNode
        ] = {}

        source_types: dict[
            str,
            LogicalType
        ] = {}

        target_types: dict[
            str,
            LogicalType
        ] = {}

        runtime_checks: list[
            RuntimeCheck
        ] = []

        for planned_node in plan.nodes:

            try:

                validated = self._validate_node(
                    planned_node,
                    validated_index,
                    source_types,
                )

            except CompilationError as error:

                if error.stage == (
                    "semantic_validation"
                ) and error.node_id is not None:

                    raise

                raise self._error(
                    error.message,
                    node=planned_node,
                    field_pointer=(
                        error.field_pointer
                    ),
                ) from error

            validated_nodes.append(
                validated
            )

            validated_index[
                validated.node_id
            ] = validated

            runtime_checks.extend(
                validated.runtime_checks
            )

            if validated.target is not None:

                target_types[
                    validated.target
                ] = validated.target_type

        return ValidatedExecutionPlan(
            execution_plan=plan,

            nodes=tuple(validated_nodes),

            node_index=MappingProxyType(
                validated_index
            ),

            source_types=MappingProxyType(
                source_types
            ),

            target_types=MappingProxyType(
                target_types
            ),

            runtime_checks=tuple(
                runtime_checks
            ),
        )

    # --------------------------------------------------
    # Registry contract validation
    # --------------------------------------------------

    def _validate_registry_constraints(
        self,
    ) -> None:

        for operation in (
            self.context.get_enabled_operations()
        ):

            for constraint in operation.get(
                "constraints",
                [],
            ):

                rule = constraint.get("rule")

                if rule not in (
                    self.SUPPORTED_CONSTRAINT_RULES
                ):

                    raise self._error(
                        "Unsupported registry "
                        f"constraint {rule!r} "
                        "declared by operation "
                        f"{operation['id']!r}."
                    )

    def _validate_plan_identity(
        self,
        plan: ExecutionPlan,
    ) -> None:

        configured = tuple(
            self.context.mapping_config.nodes
        )

        planned = tuple(
            item.node
            for item in plan.nodes
        )

        if configured != planned:

            raise self._error(
                "ExecutionPlan does not match "
                "the current MappingConfig."
            )

    # --------------------------------------------------
    # Individual transformation validation
    # --------------------------------------------------

    def _validate_node(
        self,
        planned_node: PlannedNode,
        validated_index: dict[
            str,
            ValidatedNode
        ],
        source_types: dict[
            str,
            LogicalType
        ],
    ) -> ValidatedNode:

        node = planned_node.node

        definition = self.context.get_operation(
            node.operation,
            node.version,
            node_id=node.id,
        )

        checks: list[RuntimeCheck] = []

        self._validate_policies(
            planned_node,
            definition,
        )

        parameters = self._validate_parameters(
            planned_node,
            definition,
        )

        bindings = self._resolve_bindings(
            planned_node,
            definition,
            validated_index,
            source_types,
        )

        self._validate_constraints(
            planned_node,
            definition,
            bindings,
            parameters,
            checks,
        )

        input_types = {
            port: [
                binding.data_type
                for binding in values
            ]

            for port, values
            in bindings.items()
        }

        metadata = {
            port: [
                binding.metadata
                for binding in values
            ]

            for port, values
            in bindings.items()
        }

        output_type = (
            self.types.resolve_output_type(
                definition,
                input_types,
                parameters,
                metadata=metadata,
                null_policy=node.null_policy,
                error_policy=node.error_policy,
            )
        )

        output_type = (
            self._refine_output_nullability(
                planned_node,
                bindings,
                parameters,
                output_type,
            )
        )

        self.types.require_executable(
            output_type
        )

        target_type = None

        if node.target is not None:

            target_type = (
                self._validate_target_assignment(
                    planned_node,
                    output_type,
                    checks,
                )
            )

        return ValidatedNode(
            planned_node=planned_node,

            bindings=MappingProxyType({
                port: tuple(values)

                for port, values
                in bindings.items()
            }),

            parameters=MappingProxyType(
                parameters
            ),

            output_type=output_type,

            target_type=target_type,

            runtime_checks=tuple(checks),
        )

    # --------------------------------------------------
    # Null and error policy validation
    # --------------------------------------------------

    def _validate_policies(
        self,
        node: PlannedNode,
        definition: dict[str, Any],
    ) -> None:

        behavior = definition["behavior"]

        if node.node.null_policy not in behavior[
            "supported_null_policies"
        ]:

            raise self._error(
                f"Unsupported null policy "
                f"{node.node.null_policy!r}.",
                node=node,
            )

        if node.node.error_policy not in behavior[
            "supported_error_policies"
        ]:

            raise self._error(
                f"Unsupported error policy "
                f"{node.node.error_policy!r}.",
                node=node,
            )

    # --------------------------------------------------
    # JSON Schema parameter validation
    # --------------------------------------------------

    def _resolve_local_reference(
        self,
        schema: dict[str, Any],
    ) -> dict[str, Any]:

        reference = schema.get("$ref")

        if reference is None:

            return schema

        prefix = "#/$defs/"

        if not reference.startswith(prefix):

            raise self._error(
                f"Unsupported registry schema "
                f"reference: {reference!r}."
            )

        name = reference[len(prefix):]

        resolved = self.definitions.get(name)

        if resolved is None:

            raise self._error(
                f"Registry schema definition "
                f"does not exist: {name!r}."
            )

        return resolved

    def _materialize_defaults(
        self,
        schema: dict[str, Any],
        value: Any,
    ) -> Any:

        schema = self._resolve_local_reference(
            schema
        )

        if isinstance(value, dict):

            result = deepcopy(value)

            for name, property_schema in (
                schema.get(
                    "properties",
                    {},
                ).items()
            ):

                resolved = (
                    self._resolve_local_reference(
                        property_schema
                    )
                )

                if (
                    name not in result
                    and "default" in resolved
                ):

                    result[name] = deepcopy(
                        resolved["default"]
                    )

                if name in result:

                    result[name] = (
                        self._materialize_defaults(
                            property_schema,
                            result[name],
                        )
                    )

            return result

        if isinstance(value, list):

            item_schema = schema.get("items")

            if isinstance(item_schema, dict):

                return [
                    self._materialize_defaults(
                        item_schema,
                        item,
                    )

                    for item in value
                ]

        return deepcopy(value)

    def _validate_json_value(
        self,
        schema: dict[str, Any],
        value: Any,
        *,
        node: PlannedNode,
        label: str,
    ) -> Any:

        normalized = (
            self._materialize_defaults(
                schema,
                value,
            )
        )

        validation_schema = {
            **schema,

            "$defs": {
                **self.definitions,

                **schema.get(
                    "$defs",
                    {},
                ),
            },
        }

        validator = Draft202012Validator(
            validation_schema
        )

        errors = sorted(
            validator.iter_errors(
                normalized
            ),

            key=lambda error: tuple(
                str(item)

                for item in error.absolute_path
            ),
        )

        if errors:

            error = errors[0]

            path = ".".join(
                str(item)

                for item in error.absolute_path
            )

            location = (
                f"{label}.{path}"
                if path
                else label
            )

            raise self._error(
                f"Invalid {location}: "
                f"{error.message}",
                node=node,
            )

        return normalized

    def _validate_parameters(
        self,
        node: PlannedNode,
        definition: dict[str, Any],
    ) -> dict[str, Any]:

        return self._validate_json_value(
            definition["parameters"],
            node.node.parameters,
            node=node,
            label="parameters",
        )

    # --------------------------------------------------
    # Input binding resolution
    # --------------------------------------------------

    def _resolve_bindings(
        self,
        node: PlannedNode,
        definition: dict[str, Any],
        validated_index: dict[
            str,
            ValidatedNode
        ],
        source_types: dict[
            str,
            LogicalType
        ],
    ) -> dict[
        str,
        list[ResolvedBinding]
    ]:

        result = {}

        for port in definition["inputs"]:

            port_id = port["id"]

            resolved = []

            original_bindings = (
                node.node.bindings.get(
                    port_id,
                    [],
                )
            )

            for occurrence, original in enumerate(
                original_bindings
            ):

                binding = original.model_copy(
                    deep=True
                )

                metadata_schema = port.get(
                    "binding_metadata"
                )

                if metadata_schema is not None:

                    binding.metadata = (
                        self._validate_json_value(
                            metadata_schema,
                            binding.metadata,
                            node=node,
                            label=(
                                f"binding "
                                f"{port_id}[{occurrence}] "
                                "metadata"
                            ),
                        )
                    )

                elif binding.metadata:

                    raise self._error(
                        f"Input port {port_id!r} "
                        "does not accept binding "
                        "metadata.",
                        node=node,
                    )

                resolved.append(
                    self._resolve_binding(
                        node,
                        port_id,
                        occurrence,
                        binding,
                        validated_index,
                        source_types,
                    )
                )

            result[port_id] = resolved

        self._apply_literal_context(
            result
        )

        for port in definition["inputs"]:

            port_id = port["id"]

            for binding in result[port_id]:

                self.types.require_executable(
                    binding.data_type
                )

                if not self.types.accepts(
                    binding.data_type,
                    port["accepted_types"],
                ):

                    raise self._error(
                        f"Input port {port_id!r} "
                        f"received "
                        f"{binding.data_type.describe()}, "
                        "but accepts "
                        f"{port['accepted_types']}.",
                        node=node,
                    )

        return result

    def _resolve_binding(
        self,
        node: PlannedNode,
        port_id: str,
        occurrence: int,
        binding,
        validated_index: dict[
            str,
            ValidatedNode
        ],
        source_types: dict[
            str,
            LogicalType
        ],
    ) -> ResolvedBinding:

        source_field = None

        if isinstance(
            binding,
            SourceBinding,
        ):

            source_field = (
                self.source_resolver.resolve(
                    binding.ref
                )
            )

            data_type = source_types.get(
                binding.ref
            )

            if data_type is None:

                data_type = self.types.from_field(
                    source_field,
                    source=True,
                )

                # JSON temporal fields are strings
                # until explicitly parsed.

                data_type = (
                    self._raw_source_type(
                        data_type
                    )
                )

                source_types[
                    binding.ref
                ] = data_type

        elif isinstance(
            binding,
            NodeBinding,
        ):

            previous = validated_index.get(
                binding.ref
            )

            if previous is None:

                raise self._error(
                    "Referenced node has no "
                    "validated output type: "
                    f"{binding.ref!r}.",
                    node=node,
                )

            data_type = previous.output_type

        elif isinstance(
            binding,
            LiteralBinding,
        ):

            data_type = self.types.from_literal(
                binding.value
            )

        else:

            raise self._error(
                "Unsupported binding type.",
                node=node,
            )

        return ResolvedBinding(
            port_id=port_id,

            occurrence=occurrence,

            binding=binding,

            data_type=data_type,

            source_field=source_field,
        )

    # --------------------------------------------------
    # Physical source type resolution
    # --------------------------------------------------

    def _raw_source_type(
        self,
        value: LogicalType,
    ) -> LogicalType:

        from dataclasses import replace

        if value.name in (
            "date",
            "timestamp",
        ):

            return self.types.primitive(
                "string",
                nullable=value.nullable,
            )

        if value.name == "array":

            return replace(
                value,

                element_type=(
                    self._raw_source_type(
                        value.element_type
                    )
                ),
            )

        if value.name == "object":

            return replace(
                value,

                fields=tuple(
                    replace(
                        field,

                        data_type=(
                            self._raw_source_type(
                                field.data_type
                            )
                        ),
                    )

                    for field in value.fields
                ),
            )

        if value.name == "map":

            return replace(
                value,

                value_type=(
                    self._raw_source_type(
                        value.value_type
                    )
                ),
            )

        return value

    # --------------------------------------------------
    # Contextual literal typing
    # --------------------------------------------------

    def _apply_literal_context(
        self,
        bindings: dict[
            str,
            list[ResolvedBinding]
        ],
    ) -> None:

        from dataclasses import replace

        for port_id, values in bindings.items():

            candidates = [
                binding.data_type

                for binding in values

                if (
                    binding.data_type.name == "array"

                    and binding.data_type.element_type
                    is not None

                    and binding.data_type.element_type
                    .name != "unknown"
                )
            ]

            if not candidates:

                continue

            try:

                contextual_type = (
                    self.types.common_type(
                        candidates
                    )
                )

            except CompilationError:

                continue

            for index, binding in enumerate(
                values
            ):

                if (
                    isinstance(
                        binding.binding,
                        LiteralBinding,
                    )

                    and binding.binding.value == []

                    and binding.data_type.name
                    == "array"

                    and binding.data_type.element_type
                    .name == "unknown"
                ):

                    values[index] = replace(
                        binding,

                        data_type=(
                            contextual_type
                            .with_nullable(False)
                        ),
                    )

    # --------------------------------------------------
    # Constraint helpers
    # --------------------------------------------------

    def _one(
        self,
        bindings: dict[
            str,
            list[ResolvedBinding]
        ],
        port: str,
        node: PlannedNode,
    ) -> ResolvedBinding:

        values = bindings.get(
            port,
            [],
        )

        if len(values) != 1:

            raise self._error(
                f"Expected exactly one binding "
                f"for port {port!r}.",
                node=node,
            )

        return values[0]

    def _group_types(
        self,
        bindings: dict[
            str,
            list[ResolvedBinding]
        ],
        ports: list[str],
    ) -> list[LogicalType]:

        return [
            binding.data_type

            for port in ports

            for binding in bindings.get(
                port,
                [],
            )
        ]

    # --------------------------------------------------
    # Registry constraint dispatch
    # --------------------------------------------------

    def _validate_constraints(
        self,
        node: PlannedNode,
        definition: dict[str, Any],
        bindings: dict[
            str,
            list[ResolvedBinding]
        ],
        parameters: dict[str, Any],
        checks: list[RuntimeCheck],
    ) -> None:

        handlers = {
            "allowed_cast": (
                self._constraint_allowed_cast
            ),

            "literal_matches_type": (
                self._constraint_literal_matches_type
            ),

            "common_type": (
                self._constraint_common_type
            ),

            "typed_unique_mapping_entries": (
                self._constraint_mapping_entries
            ),

            "list_matches_input": (
                self._constraint_list_matches_input
            ),

            "equality_comparable_element": (
                self._constraint_comparable_element
            ),

            "orderable_element": (
                self._constraint_orderable_element
            ),

            "array_element_type": (
                self._constraint_array_element_type
            ),

            "element_compatible": (
                self._constraint_element_compatible
            ),

            "unique_binding_names": (
                self._constraint_unique_binding_names
            ),

            "equal_occurrences": (
                self._constraint_equal_occurrences
            ),

            "non_null_unique_map_keys": (
                self._constraint_map_keys
            ),

            "parameter_type_in": (
                self._constraint_parameter_type_in
            ),
        }

        for constraint in definition.get(
            "constraints",
            [],
        ):

            rule = constraint["rule"]

            handler = handlers.get(rule)

            if handler is None:

                raise self._error(
                    f"Unsupported constraint: "
                    f"{rule!r}.",
                    node=node,
                )

            handler(
                node,
                constraint,
                bindings,
                parameters,
                checks,
            )

    # --------------------------------------------------
    # Constraint 1: allowed_cast
    # --------------------------------------------------

    def _constraint_allowed_cast(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        source = self._one(
            bindings,
            constraint["input"],
            node,
        ).data_type

        target = self.types.from_descriptor(
            parameters[
                constraint["parameter"]
            ]
        )

        if not self.types.can_cast(
            source,
            target,
        ):

            raise self._error(
                "Explicit cast is not permitted "
                f"from {source.describe()} "
                f"to {target.describe()}.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 2: literal_matches_type
    # --------------------------------------------------

    def _constraint_literal_matches_type(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        value = parameters[
            constraint["value"]
        ]

        expected = self.types.from_descriptor(
            parameters[
                constraint["type"]
            ]
        )

        self._require_literal_type(
            value,
            expected,
            node=node,
            label=constraint["value"],
        )

    # --------------------------------------------------
    # Constraint 3: common_type
    # --------------------------------------------------

    def _constraint_common_type(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        values = self._group_types(
            bindings,
            constraint["inputs"],
        )

        self.types.common_type(values)

    # --------------------------------------------------
    # Constraint 4: typed_unique_mapping_entries
    # --------------------------------------------------

    def _constraint_mapping_entries(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        input_type = self._one(
            bindings,
            "value",
            node,
        ).data_type

        output_type = (
            self.types.from_descriptor(
                parameters["output_type"]
            )
        )

        if not self._is_equality_comparable(
            input_type
        ):

            raise self._error(
                "Value mapping requires an "
                "equality-comparable input.",
                node=node,
            )

        seen = set()

        for index, entry in enumerate(
            parameters["entries"]
        ):

            key = entry["key"]

            value = entry["value"]

            self._require_literal_type(
                key,
                input_type,
                node=node,
                label=f"entries[{index}].key",
            )

            self._require_literal_type(
                value,
                output_type,
                node=node,
                label=f"entries[{index}].value",
            )

            identity = self._literal_identity(
                key,
                input_type,
            )

            if identity in seen:

                raise self._error(
                    "Duplicate value mapping key "
                    f"at entry {index}.",
                    node=node,
                )

            seen.add(identity)

        if "fallback" in parameters:

            self._require_literal_type(
                parameters["fallback"],
                output_type,
                node=node,
                label="fallback",
            )

    # --------------------------------------------------
    # Constraint 5: list_matches_input
    # --------------------------------------------------

    def _constraint_list_matches_input(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        expected = self._one(
            bindings,
            constraint["input"],
            node,
        ).data_type

        parameter = constraint["parameter"]

        for index, value in enumerate(
            parameters[parameter]
        ):

            self._require_literal_type(
                value,
                expected,
                node=node,
                label=f"{parameter}[{index}]",
            )

    # --------------------------------------------------
    # Constraint 6: equality_comparable_element
    # --------------------------------------------------

    def _constraint_comparable_element(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        array_type = self._one(
            bindings,
            constraint["input"],
            node,
        ).data_type

        if (
            array_type.name != "array"

            or not self._is_equality_comparable(
                array_type.element_type
            )
        ):

            raise self._error(
                "Array operation requires "
                "equality-comparable elements.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 7: orderable_element
    # --------------------------------------------------

    def _constraint_orderable_element(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        array_type = self._one(
            bindings,
            constraint["input"],
            node,
        ).data_type

        if (
            array_type.name != "array"

            or not self.types.accepts(
                array_type.element_type,
                ["orderable_scalar"],
            )
        ):

            raise self._error(
                "Array sorting requires "
                "orderable scalar elements.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 8: array_element_type
    # --------------------------------------------------

    def _constraint_array_element_type(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        array_type = self._one(
            bindings,
            constraint["input"],
            node,
        ).data_type

        if (
            array_type.name != "array"

            or not self.types.accepts(
                array_type.element_type,
                constraint["accepted_types"],
            )
        ):

            raise self._error(
                "Array element type does not "
                "satisfy the operation constraint.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 9: element_compatible
    # --------------------------------------------------

    def _constraint_element_compatible(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        array_type = self._one(
            bindings,
            constraint["array"],
            node,
        ).data_type

        element_type = self._one(
            bindings,
            constraint["element"],
            node,
        ).data_type

        if array_type.name != "array":

            raise self._error(
                "Expected an array input.",
                node=node,
            )

        self.types.common_type([
            array_type.element_type,
            element_type,
        ])

        if not self._is_equality_comparable(
            array_type.element_type
        ):

            raise self._error(
                "Array membership requires "
                "equality-comparable elements.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 10: unique_binding_names
    # --------------------------------------------------

    def _constraint_unique_binding_names(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        port = constraint["input"]

        names = [
            binding.metadata["field_name"]

            for binding in bindings[port]
        ]

        if len(names) != len(set(names)):

            raise self._error(
                "Constructed object contains "
                "duplicate field names.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 11: equal_occurrences
    # --------------------------------------------------

    def _constraint_equal_occurrences(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        counts = {
            port: len(
                bindings.get(port, [])
            )

            for port in constraint["inputs"]
        }

        if len(set(counts.values())) != 1:

            raise self._error(
                "Input ports must have equal "
                f"binding occurrences: {counts}.",
                node=node,
            )

    # --------------------------------------------------
    # Constraint 12: non_null_unique_map_keys
    # --------------------------------------------------

    def _constraint_map_keys(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        port = constraint["input"]

        values = bindings[port]

        literal_keys = set()

        dynamic_keys = []

        dynamic_references = set()

        for binding in values:

            original = binding.binding

            if isinstance(
                original,
                LiteralBinding,
            ):

                if original.value is None:

                    raise self._error(
                        "Map keys cannot be null.",
                        node=node,
                    )

                if not isinstance(
                    original.value,
                    str,
                ):

                    raise self._error(
                        "Map keys must be strings.",
                        node=node,
                    )

                if original.value in literal_keys:

                    raise self._error(
                        "Duplicate literal map key.",
                        node=node,
                    )

                literal_keys.add(
                    original.value
                )

            else:

                reference = (
                    original.kind,
                    original.ref,
                )

                if reference in dynamic_references:

                    raise self._error(
                        "The same map key expression "
                        "is bound more than once.",
                        node=node,
                    )

                dynamic_references.add(
                    reference
                )

                dynamic_keys.append(
                    binding.occurrence
                )

        if dynamic_keys:

            checks.append(
                RuntimeCheck(
                    kind="non_null_unique_map_keys",

                    node_id=node.node_id,

                    operation=node.operation,

                    details=MappingProxyType({
                        "port": port,

                        "dynamic_occurrences": (
                            tuple(dynamic_keys)
                        ),
                    }),
                )
            )

    # --------------------------------------------------
    # Constraint 13: parameter_type_in
    # --------------------------------------------------

    def _constraint_parameter_type_in(
        self,
        node,
        constraint,
        bindings,
        parameters,
        checks,
    ) -> None:

        parameter = constraint["parameter"]

        data_type = self.types.from_descriptor(
            parameters[parameter]
        )

        if data_type.name not in constraint[
            "types"
        ]:

            raise self._error(
                f"Parameter {parameter!r} must "
                "describe one of the types "
                f"{constraint['types']}.",
                node=node,
            )

        self.types.require_executable(
            data_type
        )

    # --------------------------------------------------
    # Literal compatibility
    # --------------------------------------------------

    def _require_literal_type(
        self,
        value: Any,
        expected: LogicalType,
        *,
        node: PlannedNode,
        label: str,
    ) -> None:

        if not self._literal_matches_type(
            value,
            expected,
        ):

            raise self._error(
                f"Literal at {label!r} is not "
                "compatible with expected type "
                f"{expected.describe()}.",
                node=node,
            )

    def _literal_matches_type(
        self,
        value: Any,
        expected: LogicalType,
    ) -> bool:

        if value is None:

            return (
                expected.nullable

                or expected.name == "null"
            )

        name = expected.name

        if name == "null":

            return False

        if name == "string":

            return isinstance(value, str)

        if name == "boolean":

            return type(value) is bool

        if name in ("integer", "long"):

            if type(value) is not int:

                return False

            definition = (
                self.types.logical_types[name]
            )

            return (
                int(definition["minimum"])

                <= value

                <= int(definition["maximum"])
            )

        if name in ("float", "double"):

            if type(value) not in (
                int,
                float,
            ):

                return False

            try:

                converted = float(value)

            except (
                OverflowError,
                ValueError,
            ):

                return False

            if not math.isfinite(converted):

                return False

            if name == "float":

                import struct

                try:

                    converted = struct.unpack(
                        "!f",

                        struct.pack(
                            "!f",
                            converted,
                        ),
                    )[0]

                except (
                    OverflowError,
                    struct.error,
                ):

                    return False

            # Reject silently lossy integer
            # representation.

            if type(value) is int:

                return (
                    math.isfinite(converted)

                    and int(converted) == value
                )

            return (
                math.isfinite(converted)

                and converted == value
            )

        if name == "decimal":

            if type(value) not in (
                int,
                float,
            ):

                return False

            try:

                decimal_value = Decimal(
                    str(value)
                )

            except (
                ValueError,
                ArithmeticError,
            ):

                return False

            if not decimal_value.is_finite():

                return False

            _, digits, exponent = (
                decimal_value.as_tuple()
            )

            digits = list(digits)

            # Remove insignificant trailing zeros.

            while (
                digits
                and digits[-1] == 0
                and exponent < 0
            ):

                digits.pop()

                exponent += 1

            scale = max(
                0,
                -exponent,
            )

            integer_digits = max(
                0,
                len(digits) + exponent,
            )

            if decimal_value == 0:

                integer_digits = 0
                scale = 0

            return (
                scale <= expected.scale

                and integer_digits <= (
                    expected.precision
                    - expected.scale
                )
            )

        if name == "array":

            if not isinstance(value, list):

                return False

            return all(
                self._literal_matches_type(
                    item,
                    expected.element_type,
                )

                for item in value
            )

        if name == "object":

            if not isinstance(value, dict):

                return False

            fields = {
                field.name: field

                for field in expected.fields
            }

            if set(value).difference(fields):

                return False

            for field_name, field in (
                fields.items()
            ):

                if field_name not in value:

                    if field.required:

                        return False

                    continue

                if not self._literal_matches_type(
                    value[field_name],
                    field.data_type,
                ):

                    return False

            return True

        if name == "map":

            if not isinstance(value, dict):

                return False

            return all(
                isinstance(key, str)

                and self._literal_matches_type(
                    item,
                    expected.value_type,
                )

                for key, item in value.items()
            )

        if name in ("date", "timestamp"):

            # JSON literals have no native temporal
            # representation. Explicit parsing is
            # required before temporal execution.

            return False

        return False

    def _literal_identity(
        self,
        value: Any,
        expected: LogicalType,
    ) -> Any:

        if value is None:

            return ("null",)

        if expected.name in (
            "integer",
            "long",
            "float",
            "double",
            "decimal",
        ):

            return (
                expected.name,
                Decimal(str(value)),
            )

        if expected.name == "array":

            return (
                "array",

                tuple(
                    self._literal_identity(
                        item,
                        expected.element_type,
                    )

                    for item in value
                ),
            )

        if expected.name == "object":

            return (
                "object",

                tuple(
                    (
                        field.name,

                        self._literal_identity(
                            value.get(field.name),
                            field.data_type,
                        ),
                    )

                    for field in expected.fields
                ),
            )

        return (
            expected.name,

            json.dumps(
                value,
                sort_keys=True,
                ensure_ascii=False,
                allow_nan=False,
            ),
        )

    # --------------------------------------------------
    # Equality comparability
    # --------------------------------------------------

    def _is_equality_comparable(
        self,
        value: LogicalType,
    ) -> bool:

        if value.name in (
            "unknown",
            "map",
        ):

            return False

        if value.name == "array":

            return (
                self._is_equality_comparable(
                    value.element_type
                )
            )

        if value.name == "object":

            return all(
                self._is_equality_comparable(
                    field.data_type
                )

                for field in value.fields
            )

        return True

    # --------------------------------------------------
    # Output nullability refinement
    # --------------------------------------------------

    def _refine_output_nullability(
        self,
        node: PlannedNode,
        bindings: dict[
            str,
            list[ResolvedBinding]
        ],
        parameters: dict[str, Any],
        output: LogicalType,
    ) -> LogicalType:

        operation = node.operation

        if operation in (
            "basic.default",
            "basic.coalesce",
            "numeric.min",
            "numeric.max",
        ):

            all_inputs = [
                binding.data_type

                for values in bindings.values()

                for binding in values
            ]

            output = output.with_nullable(
                all(
                    value.nullable

                    for value in all_inputs
                )
            )

        elif operation == "logical.in":

            if any(
                value is None

                for value in parameters["values"]
            ):

                output = (
                    output.with_nullable(True)
                )

        elif operation == "array.contains":

            array_type = self._one(
                bindings,
                "value",
                node,
            ).data_type

            if array_type.element_type.nullable:

                output = (
                    output.with_nullable(True)
                )

        elif operation == "array.flatten":

            # A null nested array can make
            # the flattened result null.
            #
            # Nullability of the resulting array
            # is distinct from its element type.

            parent = self._one(
                bindings,
                "value",
                node,
            ).data_type

            output = output.with_nullable(
                parent.nullable

                or parent.element_type.nullable
            )

        elif operation == "logical.value_map":

            input_type = self._one(
                bindings,
                "value",
                node,
            ).data_type

            nullable = (
                input_type.nullable

                or parameters.get(
                    "fallback"
                ) is None

                or any(
                    entry["value"] is None

                    for entry in parameters[
                        "entries"
                    ]
                )
            )

            output = output.with_nullable(
                nullable
            )

        elif operation in (
            "numeric.sqrt",
            "numeric.power",
        ):

            # Spark can produce non-finite
            # floating-point values for some
            # validly typed inputs.
            #
            # Their runtime handling is the
            # responsibility of the handler.

            pass

        if node.node.error_policy == (
            "return_null"
        ):

            output = output.with_nullable(True)

        return output

    # --------------------------------------------------
    # Target assignment validation
    # --------------------------------------------------

    def _validate_target_assignment(
        self,
        node: PlannedNode,
        output_type: LogicalType,
        checks: list[RuntimeCheck],
    ) -> LogicalType:

        pointer = node.target

        field = self.target_resolver.resolve(
            pointer
        )

        target_type = self.types.from_field(
            field,
            source=False,
        )

        self.types.require_executable(
            target_type
        )

        # First validate structural and logical
        # compatibility without rejecting a
        # potentially nullable result.

        if not self.types.is_compatible(
            output_type,
            target_type,
            check_nullability=False,
        ):

            raise self._error(
                "Transformation output type "
                f"{output_type.describe()} "
                "is incompatible with target type "
                f"{target_type.describe()}.",
                node=node,
                field_pointer=pointer,
            )

        # A statically null-only output cannot
        # satisfy a non-nullable target.

        if (
            output_type.name == "null"

            and not target_type.nullable
        ):

            raise self._error(
                "A null-only transformation "
                "cannot populate a non-nullable "
                "target field.",
                node=node,
                field_pointer=pointer,
            )

        self._validate_nested_null_types(
            output_type,
            target_type,
            node=node,
            pointer=pointer,
        )

        # Potential nulls are not automatically
        # compilation failures.
        #
        # Actual null values must be rejected
        # during execution where required.

        if not self.types.is_compatible(
            output_type,
            target_type,
            check_nullability=True,
        ):

            checks.append(
                RuntimeCheck(
                    kind="target_nullability",

                    node_id=node.node_id,

                    operation=node.operation,

                    field_pointer=pointer,
                )
            )

        # Floating-point values must be valid
        # JSON numbers in the generated output.

        if self._contains_floating_point(
            output_type
        ):

            checks.append(
                RuntimeCheck(
                    kind="finite_json_numbers",

                    node_id=node.node_id,

                    operation=node.operation,

                    field_pointer=pointer,
                )
            )

        return target_type

    def _validate_nested_null_types(
        self,
        source: LogicalType,
        target: LogicalType,
        *,
        node: PlannedNode,
        pointer: str,
    ) -> None:

        if (
            source.name == "null"

            and not target.nullable
        ):

            raise self._error(
                "A null-only value is incompatible "
                "with a non-nullable target type.",
                node=node,
                field_pointer=pointer,
            )

        if (
            source.name == "array"

            and target.name == "array"
        ):

            self._validate_nested_null_types(
                source.element_type,
                target.element_type,
                node=node,
                pointer=pointer,
            )

        elif (
            source.name == "map"

            and target.name == "map"
        ):

            self._validate_nested_null_types(
                source.value_type,
                target.value_type,
                node=node,
                pointer=pointer,
            )

        elif (
            source.name == "object"

            and target.name == "object"
        ):

            target_fields = {
                field.name: field

                for field in target.fields
            }

            for source_field in source.fields:

                target_field = target_fields.get(
                    source_field.name
                )

                if target_field is not None:

                    self._validate_nested_null_types(
                        source_field.data_type,

                        target_field.data_type,

                        node=node,

                        pointer=pointer,
                    )

    def _contains_floating_point(
        self,
        value: LogicalType,
    ) -> bool:

        if value.name in (
            "float",
            "double",
        ):

            return True

        if value.name == "array":

            return (
                self._contains_floating_point(
                    value.element_type
                )
            )

        if value.name == "map":

            return (
                self._contains_floating_point(
                    value.value_type
                )
            )

        if value.name == "object":

            return any(
                self._contains_floating_point(
                    field.data_type
                )

                for field in value.fields
            )

        return False

    # --------------------------------------------------
    # Required target field coverage
    # --------------------------------------------------

    def _validate_target_coverage(
        self,
        plan: ExecutionPlan,
    ) -> None:

        assigned = {
            self.target_resolver.resolve(
                pointer
            ).path

            for pointer in (
                plan.target_assignments
            )
        }

        missing: list[str] = []

        def has_descendant(
            path: tuple[str, ...],
        ) -> bool:

            return any(
                len(candidate) > len(path)

                and candidate[:len(path)]
                == path

                for candidate in assigned
            )

        def visit(
            schema: dict[str, Any],
            path: tuple[str, ...],
        ) -> None:

            if path in assigned:

                # Whole-object assignments are
                # checked through recursive
                # type compatibility.

                return

            properties = get_properties(
                schema
            )

            required = get_required_fields(
                schema
            )

            undefined = required.difference(
                properties
            )

            if undefined:

                raise self._error(
                    "Required target fields are "
                    "not defined in properties: "
                    + ", ".join(
                        sorted(undefined)
                    ),

                    field_pointer=(
                        path_to_pointer(path)
                    ),
                )

            for name, child_schema in (
                properties.items()
            ):

                child_path = (
                    *path,
                    name,
                )

                if child_path in assigned:

                    continue

                descendants = has_descendant(
                    child_path
                )

                if descendants:

                    visit(
                        child_schema,
                        child_path,
                    )

                elif name in required:

                    missing.append(
                        path_to_pointer(
                            child_path
                        )
                    )

        visit(
            self.context.target_schema,
            (),
        )

        if missing:

            raise self._error(
                "Required target fields are "
                "not mapped: "
                + ", ".join(missing),

                field_pointer=missing[0],
            )
