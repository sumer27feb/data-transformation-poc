
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.schema_resolver import (
    SchemaResolver,
    ResolvedField,
    pointer_to_path,
    path_to_pointer,
)

from app.compiler.type_system import (
    LogicalType,
    FieldType,
    TypeSystem,
)

from app.compiler.semantic_validator import RuntimeCheck

from app.compiler.expression_compiler import (
    CompiledNode,
    CompiledExpressionPlan,
    compile_expressions,
    freeze_runtime_check,
    serialize_runtime_check,
)

from app.compiler import expressions as ir


TARGET_BUILDER_STAGE = "target_construction"


# ==================================================
# ERROR HANDLING
# ==================================================


def target_error(
    message: str,
    *,
    field_pointer: str | None = None,
    node: CompiledNode | None = None,
) -> CompilationError:
    return CompilationError(
        message,
        stage=TARGET_BUILDER_STAGE,
        node_id=node.node_id if node else None,
        operation=node.operation if node else None,
        field_pointer=(
            field_pointer
            if field_pointer is not None
            else node.target if node else None
        ),
    )


# ==================================================
# TARGET RUNTIME OBLIGATION
# ==================================================


@dataclass(frozen=True)
class TargetRuntimeCheck:
    """
    Runtime validation associated with the final
    target document rather than a transformation node.

    A check may apply to a recursively constructed
    object that has no individual transformation node.
    """

    kind: str

    field_pointer: str

    data_type: LogicalType

    node_id: str | None = None

    details: Mapping[str, Any] = field(
        default_factory=dict
    )

    def __post_init__(self) -> None:
        if (
            not isinstance(self.kind, str)
            or not self.kind.strip()
        ):
            raise target_error(
                "Target runtime check requires a kind."
            )

        pointer_to_path(self.field_pointer)

        ir.validate_expression_type(
            self.data_type
        )

        if (
            self.node_id is not None
            and (
                not isinstance(self.node_id, str)
                or not self.node_id
            )
        ):
            raise target_error(
                "Invalid target runtime check node ID.",
                field_pointer=self.field_pointer,
            )

        if not isinstance(self.details, Mapping):
            raise target_error(
                "Runtime check details must be a mapping.",
                field_pointer=self.field_pointer,
            )

        object.__setattr__(
            self,
            "details",
            ir.freeze_value(self.details),
        )

    @property
    def path(self) -> tuple[str, ...]:
        return pointer_to_path(
            self.field_pointer
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "field_pointer": self.field_pointer,
            "path": list(self.path),
            "node_id": self.node_id,
            "data_type": ir.logical_type_to_dict(
                self.data_type
            ),
            "details": ir.thaw_value(self.details),
        }


# ==================================================
# TARGET FIELD
# ==================================================


@dataclass(frozen=True)
class TargetField:
    """
    A target field populated by a transformation
    expression or a recursively constructed object.

    declared_type:
        Type required by the target schema.

    expression:
        Symbolic expression that produces the value.

    These are intentionally separate because
    runtime validation may still be necessary.
    """

    pointer: str

    path: tuple[str, ...]

    declared_type: LogicalType

    expression: ir.Expression

    required: bool

    node_id: str | None = None

    children: tuple[TargetField, ...] = ()

    def __post_init__(self) -> None:
        path = tuple(self.path)

        if not path:
            raise target_error(
                "TargetField cannot represent the root."
            )

        if path_to_pointer(path) != self.pointer:
            raise target_error(
                "Target field path and pointer disagree.",
                field_pointer=self.pointer,
            )

        if type(self.required) is not bool:
            raise target_error(
                "Target field required flag must be Boolean.",
                field_pointer=self.pointer,
            )

        ir.validate_expression_type(
            self.declared_type
        )

        if not isinstance(
            self.expression,
            ir.Expression,
        ):
            raise target_error(
                "Target field requires an expression.",
                field_pointer=self.pointer,
            )

        children = tuple(self.children)

        for child in children:
            if not isinstance(child, TargetField):
                raise target_error(
                    "Invalid target child field.",
                    field_pointer=self.pointer,
                )

            if child.path[:-1] != path:
                raise target_error(
                    "Target child does not belong "
                    "to its parent.",
                    field_pointer=child.pointer,
                )

        child_names = [
            child.name
            for child in children
        ]

        if len(child_names) != len(set(child_names)):
            raise target_error(
                "Duplicate target child names.",
                field_pointer=self.pointer,
            )

        if self.node_id is not None:
            if (
                not isinstance(self.node_id, str)
                or not self.node_id
            ):
                raise target_error(
                    "Invalid target field node ID.",
                    field_pointer=self.pointer,
                )

            if children:
                raise target_error(
                    "A directly assigned target cannot "
                    "also contain constructed children.",
                    field_pointer=self.pointer,
                )

            references = ir.get_node_references(
                self.expression
            )

            if references != (self.node_id,):
                raise target_error(
                    "Target expression must reference "
                    "its assigned transformation node.",
                    field_pointer=self.pointer,
                )

        else:
            if self.declared_type.name != "object":
                raise target_error(
                    "Only objects may be constructed "
                    "without a transformation assignment.",
                    field_pointer=self.pointer,
                )

            if not isinstance(
                self.expression,
                ir.StructExpression,
            ):
                raise target_error(
                    "Constructed target object requires "
                    "a StructExpression.",
                    field_pointer=self.pointer,
                )

            expected_names = tuple(
                child.name
                for child in children
            )

            expression_names = tuple(
                item.name
                for item in self.expression.fields
            )

            if expected_names != expression_names:
                raise target_error(
                    "Constructed object fields do not "
                    "match its child fields.",
                    field_pointer=self.pointer,
                )

            for child, item in zip(
                children,
                self.expression.fields,
            ):
                if child.expression != item.value:
                    raise target_error(
                        "Constructed object expression "
                        "does not match its child expression.",
                        field_pointer=child.pointer,
                    )

        object.__setattr__(
            self,
            "path",
            path,
        )

        object.__setattr__(
            self,
            "children",
            children,
        )

    @property
    def name(self) -> str:
        return self.path[-1]

    @property
    def parent_path(self) -> tuple[str, ...]:
        return self.path[:-1]

    @property
    def expression_type(self) -> LogicalType:
        return self.expression.data_type

    @property
    def nullable(self) -> bool:
        return self.declared_type.nullable

    @property
    def is_assigned(self) -> bool:
        return self.node_id is not None

    @property
    def is_constructed(self) -> bool:
        return self.node_id is None

    @property
    def is_object(self) -> bool:
        return self.declared_type.name == "object"

    @property
    def is_array(self) -> bool:
        return self.declared_type.name == "array"

    @property
    def is_map(self) -> bool:
        return self.declared_type.name == "map"

    @property
    def is_whole_object_assignment(self) -> bool:
        return self.is_assigned and self.is_object

    @property
    def child_count(self) -> int:
        return len(self.children)

    def get_child(self, name: str) -> TargetField:
        for child in self.children:
            if child.name == name:
                return child

        raise target_error(
            f"Unknown target child '{name}'.",
            field_pointer=self.pointer,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "pointer": self.pointer,
            "path": list(self.path),
            "required": self.required,
            "nullable": self.nullable,
            "node_id": self.node_id,
            "is_assigned": self.is_assigned,
            "is_constructed": self.is_constructed,
            "is_whole_object_assignment": (
                self.is_whole_object_assignment
            ),
            "declared_type": ir.logical_type_to_dict(
                self.declared_type
            ),
            "expression_type": ir.logical_type_to_dict(
                self.expression_type
            ),
            "expression": self.expression.to_dict(),
            "children": [
                child.to_dict()
                for child in self.children
            ],
        }


# ==================================================
# ROOT TARGET OBJECT
# ==================================================


@dataclass(frozen=True)
class TargetObject:
    """
    Root of the target document.

    The root is not rendered as a single struct
    column. Its children become the final select
    projection.
    """

    fields: tuple[TargetField, ...]

    declared_type: LogicalType

    expression_type: LogicalType

    def __post_init__(self) -> None:
        fields = tuple(self.fields)

        ir.validate_expression_type(
            self.declared_type
        )

        ir.validate_expression_type(
            self.expression_type
        )

        if self.declared_type.name != "object":
            raise target_error(
                "Target root must be an object.",
                field_pointer="#",
            )

        if self.expression_type.name != "object":
            raise target_error(
                "Target projection type must be an object.",
                field_pointer="#",
            )

        if self.expression_type.nullable:
            raise target_error(
                "Target root cannot be nullable.",
                field_pointer="#",
            )

        if not fields:
            raise target_error(
                "Target root contains no projected fields.",
                field_pointer="#",
            )

        for item in fields:
            if not isinstance(item, TargetField):
                raise target_error(
                    "Invalid root target field."
                )

            if len(item.path) != 1:
                raise target_error(
                    "Root target field must have "
                    "exactly one path segment.",
                    field_pointer=item.pointer,
                )

        names = tuple(
            item.name
            for item in fields
        )

        if len(names) != len(set(names)):
            raise target_error(
                "Duplicate root target fields.",
                field_pointer="#",
            )

        type_names = tuple(
            item.name
            for item in self.expression_type.fields
        )

        if names != type_names:
            raise target_error(
                "Root projection type does not match "
                "the projected fields.",
                field_pointer="#",
            )

        for item, field_type in zip(
            fields,
            self.expression_type.fields,
        ):
            if item.expression_type != field_type.data_type:
                raise target_error(
                    "Root projection field type mismatch.",
                    field_pointer=item.pointer,
                )

        object.__setattr__(
            self,
            "fields",
            fields,
        )

    @property
    def pointer(self) -> str:
        return "#"

    @property
    def field_count(self) -> int:
        return len(self.fields)

    def get_field(self, name: str) -> TargetField:
        for item in self.fields:
            if item.name == name:
                return item

        raise target_error(
            f"Unknown root target field '{name}'.",
            field_pointer="#",
        )

    def get_projection(
        self,
    ) -> tuple[ir.AliasExpression, ...]:
        return tuple(
            ir.alias(
                item.expression,
                item.name,
            )
            for item in self.fields
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "pointer": "#",
            "declared_type": ir.logical_type_to_dict(
                self.declared_type
            ),
            "expression_type": ir.logical_type_to_dict(
                self.expression_type
            ),
            "field_count": self.field_count,
            "fields": [
                item.to_dict()
                for item in self.fields
            ],
        }


# ==================================================
# TARGET PROJECTION
# ==================================================


@dataclass(frozen=True)
class TargetProjection:
    """
    Final symbolic target projection.

    This is the principal input to Stage 4.
    """

    compiled_plan: CompiledExpressionPlan

    root: TargetObject

    target_runtime_checks: tuple[
        TargetRuntimeCheck, ...
    ] = ()

    omitted_fields: tuple[str, ...] = ()

    field_index: Mapping[str, TargetField] = field(
        init=False,
        repr=False,
    )

    transformation_runtime_checks: tuple[
        RuntimeCheck, ...
    ] = field(
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:
        if not isinstance(
            self.compiled_plan,
            CompiledExpressionPlan,
        ):
            raise target_error(
                "TargetProjection requires "
                "a CompiledExpressionPlan."
            )

        if not isinstance(
            self.root,
            TargetObject,
        ):
            raise target_error(
                "TargetProjection requires "
                "a TargetObject."
            )

        index: dict[str, TargetField] = {}

        assigned: dict[str, str] = {}

        stack = list(
            reversed(self.root.fields)
        )

        while stack:
            item = stack.pop()

            if item.pointer in index:
                raise target_error(
                    "Duplicate target field pointer.",
                    field_pointer=item.pointer,
                )

            index[item.pointer] = item

            if item.is_assigned:
                assigned[item.pointer] = item.node_id

            stack.extend(
                reversed(item.children)
            )

        expected_assignments = dict(
            self.compiled_plan.target_assignments
        )

        if assigned != expected_assignments:
            raise target_error(
                "Target projection does not preserve "
                "all compiled target assignments."
            )

        for pointer, node_id in assigned.items():
            item = index[pointer]

            compiled_node = (
                self.compiled_plan.get_node(node_id)
            )

            if item.declared_type != compiled_node.target_type:
                raise target_error(
                    "Target field declared type does not "
                    "match the compiled assignment.",
                    field_pointer=pointer,
                )

            for expression in ir.walk_expression(
                item.expression,
                unique=True,
            ):
                if isinstance(
                    expression,
                    ir.NodeReferenceExpression,
                ):
                    if (
                        expression.data_type
                        != compiled_node.output_type
                    ):
                        raise target_error(
                            "Target node reference type mismatch.",
                            field_pointer=pointer,
                        )

        omitted = tuple(self.omitted_fields)

        if len(omitted) != len(set(omitted)):
            raise target_error(
                "Duplicate omitted target fields."
            )

        for pointer in omitted:
            pointer_to_path(pointer)

            if pointer == "#":
                raise target_error(
                    "Target root cannot be omitted."
                )

            if pointer in index:
                raise target_error(
                    "Projected target field cannot "
                    "also be omitted.",
                    field_pointer=pointer,
                )

        checks = tuple(
            self.target_runtime_checks
        )

        for check in checks:
            if not isinstance(
                check,
                TargetRuntimeCheck,
            ):
                raise target_error(
                    "Invalid target runtime obligation."
                )

            if check.field_pointer not in index:
                raise target_error(
                    "Runtime obligation refers to "
                    "an unprojected field.",
                    field_pointer=check.field_pointer,
                )

            if check.node_id is not None:
                if (
                    index[check.field_pointer].node_id
                    != check.node_id
                ):
                    raise target_error(
                        "Runtime obligation node does "
                        "not match its target assignment.",
                        field_pointer=check.field_pointer,
                    )

        transformation_checks = tuple(
            freeze_runtime_check(check)
            for check in self.compiled_plan.runtime_checks
        )

        object.__setattr__(
            self,
            "field_index",
            MappingProxyType(index),
        )

        object.__setattr__(
            self,
            "omitted_fields",
            omitted,
        )

        object.__setattr__(
            self,
            "target_runtime_checks",
            checks,
        )

        object.__setattr__(
            self,
            "transformation_runtime_checks",
            transformation_checks,
        )

    @property
    def projection(
        self,
    ) -> tuple[ir.AliasExpression, ...]:
        return self.root.get_projection()

    @property
    def output_type(self) -> LogicalType:
        return self.root.expression_type

    @property
    def declared_target_type(self) -> LogicalType:
        return self.root.declared_type

    @property
    def root_field_count(self) -> int:
        return self.root.field_count

    @property
    def field_count(self) -> int:
        return len(self.field_index)

    @property
    def assigned_field_count(self) -> int:
        return sum(
            item.is_assigned
            for item in self.field_index.values()
        )

    @property
    def constructed_object_count(self) -> int:
        return sum(
            item.is_constructed
            for item in self.field_index.values()
        )

    @property
    def whole_object_assignment_count(self) -> int:
        return sum(
            item.is_whole_object_assignment
            for item in self.field_index.values()
        )

    @property
    def omitted_field_count(self) -> int:
        return len(self.omitted_fields)

    @property
    def target_runtime_check_count(self) -> int:
        return len(self.target_runtime_checks)

    @property
    def transformation_runtime_check_count(self) -> int:
        return len(
            self.transformation_runtime_checks
        )

    @property
    def runtime_check_count(self) -> int:
        return (
            self.target_runtime_check_count
            + self.transformation_runtime_check_count
        )

    @property
    def max_target_depth(self) -> int:
        return max(
            (
                len(item.path)
                for item in self.field_index.values()
            ),
            default=0,
        )

    def get_field(
        self,
        pointer: str,
    ) -> TargetField:
        if pointer not in self.field_index:
            raise target_error(
                f"Unknown projected target field "
                f"'{pointer}'.",
                field_pointer=pointer,
            )

        return self.field_index[pointer]

    def get_fields(self) -> tuple[TargetField, ...]:
        return tuple(
            self.field_index.values()
        )

    def get_assigned_fields(
        self,
    ) -> tuple[TargetField, ...]:
        return tuple(
            item
            for item in self.field_index.values()
            if item.is_assigned
        )

    def get_constructed_objects(
        self,
    ) -> tuple[TargetField, ...]:
        return tuple(
            item
            for item in self.field_index.values()
            if item.is_constructed
        )

    def get_target_runtime_checks(
        self,
        pointer: str | None = None,
    ) -> tuple[TargetRuntimeCheck, ...]:
        if pointer is None:
            return self.target_runtime_checks

        self.get_field(pointer)

        return tuple(
            check
            for check in self.target_runtime_checks
            if check.field_pointer == pointer
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "root_field_count": self.root_field_count,
            "field_count": self.field_count,
            "assigned_field_count": (
                self.assigned_field_count
            ),
            "constructed_object_count": (
                self.constructed_object_count
            ),
            "whole_object_assignment_count": (
                self.whole_object_assignment_count
            ),
            "omitted_field_count": (
                self.omitted_field_count
            ),
            "max_target_depth": self.max_target_depth,
            "runtime_check_count": (
                self.runtime_check_count
            ),
            "target_runtime_check_count": (
                self.target_runtime_check_count
            ),
            "transformation_runtime_check_count": (
                self.transformation_runtime_check_count
            ),
            "output_type": ir.logical_type_to_dict(
                self.output_type
            ),
            "declared_target_type": (
                ir.logical_type_to_dict(
                    self.declared_target_type
                )
            ),
            "root": self.root.to_dict(),
            "projection": [
                expression.to_dict()
                for expression in self.projection
            ],
            "omitted_fields": list(
                self.omitted_fields
            ),
            "target_runtime_checks": [
                check.to_dict()
                for check in self.target_runtime_checks
            ],
            "transformation_runtime_checks": [
                serialize_runtime_check(check)
                for check in self.transformation_runtime_checks
            ],
        }


# ==================================================
# TARGET BUILDER
# ==================================================


class TargetBuilder:
    """
    Builds a hierarchical target projection from
    a compiled transformation expression graph.

    No Spark execution or code rendering occurs here.
    """

    # JSON Schema validation keywords that require
    # additional runtime support beyond structural
    # typing and nullability.

    ADDITIONAL_CONSTRAINT_KEYWORDS = frozenset({
        "const",
        "enum",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "minItems",
        "maxItems",
        "uniqueItems",
        "contains",
        "minContains",
        "maxContains",
        "minProperties",
        "maxProperties",
        "propertyNames",
        "contentEncoding",
        "contentMediaType",
        "contentSchema",
    })

    def __init__(
        self,
        context: CompilationContext,
    ) -> None:
        if not isinstance(
            context,
            CompilationContext,
        ):
            raise target_error(
                "TargetBuilder requires "
                "a CompilationContext."
            )

        self.context = context

        self.types = TypeSystem(
            context.data_type_registry
        )

        self.schema = SchemaResolver(
            context.target_schema,
            schema_name="target",
        )

    # ==============================================
    # PUBLIC ENTRY POINT
    # ==============================================

    def build(
        self,
        compiled_plan: CompiledExpressionPlan | None = None,
    ) -> TargetProjection:
        if compiled_plan is None:
            compiled_plan = compile_expressions(
                self.context
            )

        self._validate_plan(compiled_plan)

        assignments = dict(
            compiled_plan.target_assignments
        )

        assigned_paths = {
            pointer_to_path(pointer)
            for pointer in assignments
        }

        self._validate_assignment_paths(
            assigned_paths
        )

        # Build a prefix index so that nested object
        # construction does not repeatedly scan all
        # target assignments.

        populated_paths: set[tuple[str, ...]] = set()

        for path in assigned_paths:
            for length in range(
                1,
                len(path) + 1,
            ):
                populated_paths.add(
                    path[:length]
                )

        omitted: list[str] = []

        runtime_checks: list[
            TargetRuntimeCheck
        ] = []

        root_fields = self._build_children(
            parent_pointer="#",
            compiled_plan=compiled_plan,
            assignments=assignments,
            populated_paths=populated_paths,
            omitted=omitted,
            runtime_checks=runtime_checks,
        )

        root_type = self.types.from_schema(
            self.context.target_schema,
            source=False,
        )

        self.types.require_executable(
            root_type
        )

        if root_type.name != "object":
            raise target_error(
                "Target schema must describe a "
                "named root object.",
                field_pointer="#",
            )

        expression_type = self._object_expression_type(
            root_fields
        )

        if not self.types.is_compatible(
            expression_type,
            root_type,
            check_nullability=False,
        ):
            raise target_error(
                "Final target projection is incompatible "
                "with the declared target schema.",
                field_pointer="#",
            )

        self._validate_supported_constraints(
            self.context.target_schema,
            pointer="#",
        )

        root = TargetObject(
            fields=root_fields,
            declared_type=root_type,
            expression_type=expression_type,
        )

        return TargetProjection(
            compiled_plan=compiled_plan,
            root=root,
            target_runtime_checks=tuple(
                runtime_checks
            ),
            omitted_fields=tuple(omitted),
        )

    # ==============================================
    # COMPILED PLAN VALIDATION
    # ==============================================

    def _validate_plan(
        self,
        plan: CompiledExpressionPlan,
    ) -> None:
        if not isinstance(
            plan,
            CompiledExpressionPlan,
        ):
            raise target_error(
                "Expected a CompiledExpressionPlan."
            )

        configured_nodes = tuple(
            self.context.mapping_config.nodes
        )

        planned_nodes = tuple(
            node.node
            for node in (
                plan.validated_plan
                .execution_plan.nodes
            )
        )

        if configured_nodes != planned_nodes:
            raise target_error(
                "Compiled plan does not belong to "
                "the active mapping configuration."
            )

        # Verify the compiled plan against the active
        # schemas, registry and mapping configuration.
        #
        # Recompilation is deterministic and avoids
        # accepting a stale or externally altered plan.

        expected = compile_expressions(
            self.context
        )

        if plan.to_dict() != expected.to_dict():
            raise target_error(
                "Compiled expression plan does not "
                "match the active compilation context."
            )

        if not plan.target_assignments:
            raise target_error(
                "Compiled plan has no target assignments."
            )

    # ==============================================
    # TARGET ASSIGNMENT PATH VALIDATION
    # ==============================================

    def _validate_assignment_paths(
        self,
        paths: set[tuple[str, ...]],
    ) -> None:
        for path in sorted(paths):
            pointer = path_to_pointer(path)

            if not path:
                raise target_error(
                    "Root-level target assignment "
                    "is not supported.",
                    field_pointer=pointer,
                )

            self.schema.resolve(pointer)

            for length in range(
                1,
                len(path),
            ):
                ancestor = path[:length]

                if ancestor in paths:
                    raise target_error(
                        "Overlapping whole-object and "
                        "descendant target assignments.",
                        field_pointer=pointer,
                    )

    # ==============================================
    # RECURSIVE TARGET CONSTRUCTION
    # ==============================================

    def _build_children(
        self,
        *,
        parent_pointer: str,
        compiled_plan: CompiledExpressionPlan,
        assignments: Mapping[str, str],
        populated_paths: set[tuple[str, ...]],
        omitted: list[str],
        runtime_checks: list[TargetRuntimeCheck],
    ) -> tuple[TargetField, ...]:
        children: list[TargetField] = []

        # SchemaResolver preserves property order.
        # The output order follows the target schema,
        # not the order in which mappings were created.

        for resolved in self.schema.get_children(
            parent_pointer
        ):
            if resolved.pointer in assignments:
                item = self._build_assigned_field(
                    resolved=resolved,
                    compiled_plan=compiled_plan,
                    runtime_checks=runtime_checks,
                )

                children.append(item)

                continue

            if resolved.path in populated_paths:
                item = self._build_constructed_object(
                    resolved=resolved,
                    compiled_plan=compiled_plan,
                    assignments=assignments,
                    populated_paths=populated_paths,
                    omitted=omitted,
                    runtime_checks=runtime_checks,
                )

                children.append(item)

                continue

            if resolved.required:
                raise target_error(
                    "Required target field has "
                    "no transformation assignment.",
                    field_pointer=resolved.pointer,
                )

            # An unmapped optional object is omitted
            # as a complete subtree.

            omitted.append(
                resolved.pointer
            )

        return tuple(children)

    # ==============================================
    # DIRECT TARGET ASSIGNMENT
    # ==============================================

    def _build_assigned_field(
        self,
        *,
        resolved: ResolvedField,
        compiled_plan: CompiledExpressionPlan,
        runtime_checks: list[TargetRuntimeCheck],
    ) -> TargetField:
        node = compiled_plan.get_target_node(
            resolved.pointer
        )

        declared_type = self.types.from_field(
            resolved,
            source=False,
        )

        self.types.require_executable(
            declared_type
        )

        if node.target_type != declared_type:
            raise target_error(
                "Compiled target type does not match "
                "the active target schema.",
                field_pointer=resolved.pointer,
                node=node,
            )

        self._validate_supported_constraints(
            resolved.schema,
            pointer=resolved.pointer,
        )

        expression = (
            compiled_plan.get_target_reference(
                resolved.pointer
            )
        )

        expression = self._align_expression(
            expression=expression,
            target_type=declared_type,
            pointer=resolved.pointer,
        )

        item = TargetField(
            pointer=resolved.pointer,
            path=resolved.path,
            declared_type=declared_type,
            expression=expression,
            required=resolved.required,
            node_id=node.node_id,
        )

        self._plan_runtime_checks(
            item,
            runtime_checks,
        )

        self._plan_string_constraints(
            item=item,
            schema=resolved.schema,
            checks=runtime_checks,
        )

        return item

    # ==============================================
    # CONSTRUCTED TARGET OBJECT
    # ==============================================

    def _build_constructed_object(
        self,
        *,
        resolved: ResolvedField,
        compiled_plan: CompiledExpressionPlan,
        assignments: Mapping[str, str],
        populated_paths: set[tuple[str, ...]],
        omitted: list[str],
        runtime_checks: list[TargetRuntimeCheck],
    ) -> TargetField:
        declared_type = self.types.from_field(
            resolved,
            source=False,
        )

        self.types.require_executable(
            declared_type
        )

        if declared_type.name != "object":
            raise target_error(
                "Descendant mappings require a "
                "named target object.",
                field_pointer=resolved.pointer,
            )

        self._validate_supported_constraints(
            resolved.schema,
            pointer=resolved.pointer,
        )

        children = self._build_children(
            parent_pointer=resolved.pointer,
            compiled_plan=compiled_plan,
            assignments=assignments,
            populated_paths=populated_paths,
            omitted=omitted,
            runtime_checks=runtime_checks,
        )

        if not children:
            raise target_error(
                "Constructed target object contains "
                "no populated fields.",
                field_pointer=resolved.pointer,
            )

        expression_type = self._object_expression_type(
            children
        )

        if not self.types.is_compatible(
            expression_type,
            declared_type,
            check_nullability=False,
        ):
            raise target_error(
                "Constructed object does not match "
                "its target schema.",
                field_pointer=resolved.pointer,
            )

        expression = ir.StructExpression(
            data_type=expression_type,
            fields=tuple(
                ir.NamedExpression(
                    child.name,
                    child.expression,
                )
                for child in children
            ),
        )

        item = TargetField(
            pointer=resolved.pointer,
            path=resolved.path,
            declared_type=declared_type,
            expression=expression,
            required=resolved.required,
            children=children,
        )

        # Constructed structs are always present.
        # Child nullability is checked separately.

        return item

    # ==============================================
    # OBJECT EXPRESSION TYPE
    # ==============================================

    def _object_expression_type(
        self,
        fields: tuple[TargetField, ...],
    ) -> LogicalType:
        return LogicalType(
            name="object",
            nullable=False,
            fields=tuple(
                FieldType(
                    name=item.name,
                    data_type=item.expression_type,

                    # Every projected field is present
                    # in the output document, even if
                    # optional in the declared schema.

                    required=True,
                )
                for item in fields
            ),
        )

    # ==============================================
    # TARGET TYPE ALIGNMENT
    # ==============================================

    def _align_expression(
        self,
        *,
        expression: ir.Expression,
        target_type: LogicalType,
        pointer: str,
    ) -> ir.Expression:
        source_type = expression.data_type

        if not self.types.is_compatible(
            source_type,
            target_type,
            check_nullability=False,
        ):
            raise target_error(
                "Transformation output cannot be "
                "assigned to the target field.",
                field_pointer=pointer,
            )

        # Preserve actual expression nullability.
        # Do not pretend that a nullable expression
        # becomes nonnullable simply because the
        # target schema requires a nonnull value.

        aligned_type = target_type.with_nullable(
            source_type.nullable
            or source_type.name == "null"
        )

        if source_type.name == "null":
            if not target_type.nullable:
                raise target_error(
                    "Null-only expression cannot populate "
                    "a nonnullable target.",
                    field_pointer=pointer,
                )

            # Preserve the original node reference.
            # A typed null cast establishes the target
            # Spark data type.

            return ir.cast(
                expression,
                aligned_type,
                mode=ir.CastMode.STRICT,
            )

        if ir.same_type_shape(
            source_type,
            target_type,
        ):
            return expression

        if (
            source_type.name in {
                "array",
                "object",
                "map",
            }
            or target_type.name in {
                "array",
                "object",
                "map",
            }
        ):
            # V1 does not implicitly rewrite complex
            # values, reorder struct fields, or cast
            # array elements.

            raise target_error(
                "Complex target assignment requires "
                "an identical type shape. Use explicit "
                "structural transformations.",
                field_pointer=pointer,
            )

        # Semantic validation has already established
        # compatibility. Only an allowed widening
        # conversion can reach this point.

        return ir.cast(
            expression,
            aligned_type,
            mode=ir.CastMode.STRICT,
        )

    # ==============================================
    # TARGET RUNTIME VALIDATION PLANNING
    # ==============================================

    def _plan_runtime_checks(
        self,
        item: TargetField,
        checks: list[TargetRuntimeCheck],
    ) -> None:
        declared = item.declared_type

        # Check every assigned nonnullable target,
        # even when its source expression is
        # statically nonnullable.
        #
        # Spark JSON input can contain missing fields
        # or nulls despite the declared source schema.

        if not declared.nullable:
            checks.append(
                TargetRuntimeCheck(
                    kind="target_non_null",
                    field_pointer=item.pointer,
                    data_type=declared,
                    node_id=item.node_id,
                    details={
                        "required": item.required,
                        "check_even_if_statically_nonnullable": True,
                    },
                )
            )

        # Validate nested values in whole-object,
        # array and map assignments.
        #
        # This obligation is recursive and applies
        # only when the containing value is nonnull.

        if declared.name in {
            "object",
            "array",
            "map",
        }:
            checks.append(
                TargetRuntimeCheck(
                    kind="target_recursive_type",
                    field_pointer=item.pointer,
                    data_type=declared,
                    node_id=item.node_id,
                    details={
                        "validate_nested_nullability": True,
                        "validate_required_object_fields": True,
                        "validate_array_elements": True,
                        "validate_map_values": True,
                        "validate_finite_numbers": True,
                        "skip_null_container": True,
                    },
                )
            )

        elif declared.name in {
            "float",
            "double",
        }:
            checks.append(
                TargetRuntimeCheck(
                    kind="target_finite_number",
                    field_pointer=item.pointer,
                    data_type=declared,
                    node_id=item.node_id,
                    details={
                        "allow_null": declared.nullable,
                        "reject_nan": True,
                        "reject_positive_infinity": True,
                        "reject_negative_infinity": True,
                    },
                )
            )

    # ==============================================
    # JSON SCHEMA CONSTRAINT BOUNDARY
    # ==============================================

    def _collect_string_constraints(
        self,
        schema: Mapping[str, Any],
    ) -> dict:
        """
        Collect supported string constraints recursively.

        The resulting structure preserves the relative
        location of constraints inside objects, arrays
        and maps.
        """

        result = {}

        for keyword in ("minLength", "maxLength"):

            if keyword in schema:
                result[keyword] = schema[keyword]

        properties = schema.get("properties")

        if isinstance(properties, Mapping):

            children = {}

            for name, child in properties.items():

                if not isinstance(child, Mapping):
                    continue

                constraints = (
                    self._collect_string_constraints(child)
                )

                if constraints:
                    children[name] = constraints

            if children:
                result["properties"] = children

        items = schema.get("items")

        if isinstance(items, Mapping):

            constraints = (
                self._collect_string_constraints(items)
            )

            if constraints:
                result["items"] = constraints

        additional = schema.get("additionalProperties")

        if isinstance(additional, Mapping):

            constraints = (
                self._collect_string_constraints(additional)
            )

            if constraints:
                result["additionalProperties"] = constraints

        return result

    def _plan_string_constraints(
        self,
        *,
        item: TargetField,
        schema: Mapping[str, Any],
        checks: list[TargetRuntimeCheck],
    ) -> None:
        """
        Plan string-length validation for a populated
        target field.

        Unmapped optional fields do not generate
        runtime obligations.
        """

        constraints = (
            self._collect_string_constraints(schema)
        )

        if not constraints:
            return

        checks.append(
            TargetRuntimeCheck(
                kind="target_string_constraints",
                field_pointer=item.pointer,
                data_type=item.declared_type,
                node_id=item.node_id,
                details={
                    "constraints": constraints,
                },
            )
        )

    def _validate_supported_constraints(
        self,
        schema: Mapping[str, Any],
        *,
        pointer: str,
    ) -> None:
        """
        Fail closed for additional JSON Schema
        constraints that V1 cannot enforce.

        Structural typing and nullability are
        supported. Arbitrary JSON Schema validation
        is not silently claimed.
        """

        stack: list[
            tuple[Mapping[str, Any], str]
        ] = [
            (schema, pointer)
        ]

        while stack:
            current, location = stack.pop()

            unsupported = sorted(
                self.ADDITIONAL_CONSTRAINT_KEYWORDS
                .intersection(current.keys())
                .difference({"minLength", "maxLength"})
            )

            if unsupported:
                raise target_error(
                    "Target schema contains unsupported "
                    "runtime validation constraints: "
                    + ", ".join(unsupported),
                    field_pointer=location,
                )

            for keyword in ("minLength", "maxLength"):

                if keyword not in current:
                    continue

                limit = current[keyword]

                if type(limit) is not int or limit < 0:
                    raise target_error(
                        f"Invalid {keyword}: expected "
                        "a nonnegative integer.",
                        field_pointer=location,
                    )

            if (
                "minLength" in current
                and "maxLength" in current
                and current["minLength"] > current["maxLength"]
            ):
                raise target_error(
                    "minLength cannot exceed maxLength.",
                    field_pointer=location,
                )

            format_name = current.get("format")

            if format_name is not None:
                if format_name not in {
                    "date",
                    "date-time",
                }:
                    raise target_error(
                        f"Unsupported target format: "
                        f"{format_name}",
                        field_pointer=location,
                    )

            properties = current.get("properties")

            if isinstance(properties, Mapping):
                parent_path = pointer_to_path(
                    location
                )

                for name, child in reversed(
                    tuple(properties.items())
                ):
                    if isinstance(child, Mapping):
                        child_pointer = path_to_pointer(
                            parent_path + (name,)
                        )

                        stack.append(
                            (child, child_pointer)
                        )

            items = current.get("items")

            if isinstance(items, Mapping):
                stack.append(
                    (items, location)
                )

            additional = current.get(
                "additionalProperties"
            )

            if isinstance(additional, Mapping):
                stack.append(
                    (additional, location)
                )


# ==================================================
# PUBLIC CONVENIENCE FUNCTION
# ==================================================


def build_target(
    context: CompilationContext,
    compiled_plan: CompiledExpressionPlan | None = None,
) -> TargetProjection:
    """
    Build the final hierarchical target projection.

    If no compiled plan is supplied, execute the
    complete preceding compilation pipeline.
    """

    builder = TargetBuilder(context)

    return builder.build(
        compiled_plan
    )
