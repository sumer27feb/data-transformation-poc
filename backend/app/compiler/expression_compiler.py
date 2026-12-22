from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.execution_planner import ExecutionPlanner

from app.compiler.semantic_validator import (
    ResolvedBinding,
    RuntimeCheck,
    SemanticValidator,
    ValidatedExecutionPlan,
    ValidatedNode,
)

from app.compiler.type_system import LogicalType, TypeSystem

from app.compiler import expressions as ir

from app.compiler.handlers.base import (
    HandlerContext,
    HandlerInput,
    HandlerResult,
    mutable_value,
)

from app.compiler.handlers.dispatcher import HandlerDispatcher

from app.compiler.handlers.basic import BASIC_HANDLERS
from app.compiler.handlers.string import STRING_HANDLERS
from app.compiler.handlers.datetime import DATETIME_HANDLERS
from app.compiler.handlers.numeric import NUMERIC_HANDLERS
from app.compiler.handlers.logical import LOGICAL_HANDLERS
from app.compiler.handlers.array import ARRAY_HANDLERS
from app.compiler.handlers.structural import STRUCTURAL_HANDLERS


EXPRESSION_COMPILER_STAGE = "expression_compilation"


# ==================================================
# ERROR HANDLING
# ==================================================


def compiler_error(
    message: str,
    *,
    node: ValidatedNode | None = None,
    field_pointer: str | None = None,
) -> CompilationError:
    return CompilationError(
        message,
        stage=EXPRESSION_COMPILER_STAGE,
        node_id=node.node_id if node else None,
        operation=node.operation if node else None,
        field_pointer=(
            field_pointer
            if field_pointer is not None
            else node.target if node else None
        ),
    )


# ==================================================
# DEFAULT PRODUCTION DISPATCHER
# ==================================================


def create_production_dispatcher(
    context: CompilationContext,
) -> HandlerDispatcher:
    """
    Register every production transformation handler.

    Compilation must not proceed with missing,
    duplicate or unrecognized handler registrations.
    """

    dispatcher = HandlerDispatcher()

    handler_groups = (
        BASIC_HANDLERS,
        STRING_HANDLERS,
        DATETIME_HANDLERS,
        NUMERIC_HANDLERS,
        LOGICAL_HANDLERS,
        ARRAY_HANDLERS,
        STRUCTURAL_HANDLERS,
    )

    for handlers in handler_groups:
        dispatcher.register_many(handlers)

    dispatcher.seal(
        context,
        reject_extra=True,
    )

    return dispatcher


# ==================================================
# RUNTIME CHECK SERIALIZATION
# ==================================================


def serialize_runtime_check(
    check: RuntimeCheck,
) -> dict[str, Any]:
    return {
        "kind": check.kind,
        "node_id": check.node_id,
        "operation": check.operation,
        "field_pointer": check.field_pointer,
        "details": (
            mutable_value(check.details)
            if check.details is not None
            else None
        ),
    }


def freeze_runtime_check(
    check: RuntimeCheck,
) -> RuntimeCheck:
    if not isinstance(check, RuntimeCheck):
        raise compiler_error(
            "Invalid runtime check."
        )

    return RuntimeCheck(
        kind=check.kind,
        node_id=check.node_id,
        operation=check.operation,
        field_pointer=check.field_pointer,
        details=(
            ir.freeze_value(check.details)
            if check.details is not None
            else None
        ),
    )


# ==================================================
# COMPILED NODE
# ==================================================


@dataclass(frozen=True)
class CompiledNode:
    """
    Symbolic representation of one compiled
    transformation node.
    """

    validated_node: ValidatedNode

    expression: ir.Expression

    handler_runtime_checks: tuple[RuntimeCheck, ...] = ()

    failures: tuple[ir.FailurePredicate, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(
            self.validated_node,
            ValidatedNode,
        ):
            raise compiler_error(
                "CompiledNode requires a ValidatedNode."
            )

        if not isinstance(
            self.expression,
            ir.Expression,
        ):
            raise compiler_error(
                "CompiledNode requires an Expression.",
                node=self.validated_node,
            )

        if not ir.same_type_shape(
            self.expression.data_type,
            self.validated_node.output_type,
        ):
            raise compiler_error(
                "Compiled expression type does not match "
                "the validated output type.",
                node=self.validated_node,
            )

        if not isinstance(self.failures, (tuple, list)):
            raise compiler_error("Failures must be a sequence.", node=self.validated_node)
        failures = tuple(self.failures)
        if failures:
            ir.SafeExpressionResult(value=self.expression, failures=failures)
        for failure in failures:
            if (self.validated_node.error_policy != "fail"
                or failure.stage != ir.FailureStage.TRANSFORMATION
                or failure.node_id != self.node_id
                or failure.operation != self.operation
                or failure.field_pointer != self.target):
                raise compiler_error("Invalid record failure ownership or policy.", node=self.validated_node)
        object.__setattr__(self, "failures", failures)

        if (
            self.expression.data_type.nullable
            and not self.validated_node.output_type.nullable
            and not self.failures
        ):
            raise compiler_error(
                "Compiled expression introduces "
                "unexpected nullability.",
                node=self.validated_node,
            )

        checks = tuple(
            freeze_runtime_check(check)
            for check in self.handler_runtime_checks
        )

        for check in checks:
            if (
                check.node_id != self.node_id
                or check.operation != self.operation
            ):
                raise compiler_error(
                    "Runtime check belongs to another node.",
                    node=self.validated_node,
                )

        object.__setattr__(
            self,
            "handler_runtime_checks",
            checks,
        )

    @property
    def node_id(self) -> str:
        return self.validated_node.node_id

    @property
    def operation(self) -> str:
        return self.validated_node.operation

    @property
    def operation_version(self) -> int:
        return (
            self.validated_node
            .planned_node.operation_version
        )

    @property
    def handler_id(self) -> str:
        return self.validated_node.handler_id

    @property
    def target(self) -> str | None:
        return self.validated_node.target

    @property
    def output_type(self) -> LogicalType:
        return self.validated_node.output_type

    @property
    def expression_type(self) -> LogicalType:
        return self.expression.data_type

    @property
    def target_type(self) -> LogicalType | None:
        return self.validated_node.target_type

    @property
    def execution_index(self) -> int:
        return (
            self.validated_node
            .planned_node.execution_index
        )

    @property
    def dependency_level(self) -> int:
        return (
            self.validated_node
            .planned_node.dependency_level
        )

    @property
    def dependencies(self) -> tuple[str, ...]:
        return tuple(
            self.validated_node
            .planned_node.dependencies
        )

    @property
    def dependents(self) -> tuple[str, ...]:
        return tuple(
            self.validated_node
            .planned_node.dependents
        )

    @property
    def is_intermediate(self) -> bool:
        return self.target is None

    @property
    def is_terminal(self) -> bool:
        return (
            self.validated_node
            .planned_node.is_terminal
        )

    @property
    def is_shared(self) -> bool:
        return (
            self.validated_node
            .planned_node.is_shared
        )

    @property
    def source_paths(self) -> tuple[tuple[str, ...], ...]:
        return tuple(dict.fromkeys(ir.get_source_paths(self.expression) + tuple(path for f in self.failures for path in f.source_paths)))

    @property
    def node_references(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(ir.get_node_references(self.expression) + tuple(ref for f in self.failures for ref in f.node_references)))

    @property
    def semantic_runtime_checks(
        self,
    ) -> tuple[RuntimeCheck, ...]:
        return tuple(
            self.validated_node.runtime_checks
        )

    @property
    def runtime_checks(self) -> tuple[RuntimeCheck, ...]:
        return (
            self.semantic_runtime_checks
            + self.handler_runtime_checks
        )

    @property
    def runtime_check_count(self) -> int:
        return len(self.runtime_checks)

    @property
    def expression_count(self) -> int:
        return ir.get_expression_count(
            self.expression,
            unique=True,
        )

    @property
    def expression_depth(self) -> int:
        return ir.get_expression_depth(
            self.expression
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "operation": self.operation,
            "operation_version": self.operation_version,
            "handler_id": self.handler_id,
            "target": self.target,
            "execution_index": self.execution_index,
            "dependency_level": self.dependency_level,
            "dependencies": list(self.dependencies),
            "dependents": list(self.dependents),
            "node_references": list(self.node_references),
            "source_paths": [
                list(path)
                for path in self.source_paths
            ],
            "output_type": ir.logical_type_to_dict(
                self.output_type
            ),
            "expression_type": ir.logical_type_to_dict(
                self.expression_type
            ),
            "target_type": (
                ir.logical_type_to_dict(self.target_type)
                if self.target_type is not None
                else None
            ),
            "is_intermediate": self.is_intermediate,
            "is_terminal": self.is_terminal,
            "is_shared": self.is_shared,
            "expression_count": self.expression_count,
            "expression_depth": self.expression_depth,
            "expression": self.expression.to_dict(),
            "semantic_runtime_checks": [
                serialize_runtime_check(check)
                for check in self.semantic_runtime_checks
            ],
            **({"failures": [f.to_dict() for f in self.failures]} if self.failures else {}),
            "handler_runtime_checks": [
                serialize_runtime_check(check)
                for check in self.handler_runtime_checks
            ],
        }


# ==================================================
# COMPILED EXPRESSION PLAN
# ==================================================


@dataclass(frozen=True)
class CompiledExpressionPlan:
    """
    Complete symbolic transformation graph.

    Contains no executable PySpark source code,
    Spark session or physical DataFrame operations.
    """

    validated_plan: ValidatedExecutionPlan

    nodes: tuple[CompiledNode, ...]

    node_index: Mapping[str, CompiledNode] = field(
        init=False,
        repr=False,
    )

    target_assignments: Mapping[str, str] = field(
        init=False,
    )

    runtime_checks: tuple[RuntimeCheck, ...] = field(
        init=False,
    )

    def __post_init__(self) -> None:
        if not isinstance(
            self.validated_plan,
            ValidatedExecutionPlan,
        ):
            raise compiler_error(
                "A validated execution plan is required."
            )

        nodes = tuple(self.nodes)

        expected_nodes = self.validated_plan.nodes

        if len(nodes) != len(expected_nodes):
            raise compiler_error(
                "Compiled node count does not match "
                "the validated execution plan."
            )

        index: dict[str, CompiledNode] = {}
        targets: dict[str, str] = {}
        checks: list[RuntimeCheck] = []

        for compiled, expected in zip(
            nodes,
            expected_nodes,
        ):
            if not isinstance(compiled, CompiledNode):
                raise compiler_error(
                    "Invalid compiled node."
                )

            if compiled.validated_node != expected:
                raise compiler_error(
                    "Compiled node does not match "
                    "the validated execution order.",
                    node=expected,
                )

            if compiled.node_id in index:
                raise compiler_error(
                    f"Duplicate compiled node: "
                    f"{compiled.node_id}",
                    node=expected,
                )

            for dependency in compiled.dependencies:
                if dependency not in index:
                    raise compiler_error(
                        f"Dependency '{dependency}' has "
                        "not been compiled.",
                        node=expected,
                    )

            for expression in (
                item
                for root in (compiled.expression, *(f.predicate for f in compiled.failures))
                for item in ir.walk_expression(root, unique=True)
            ):
                if not isinstance(
                    expression,
                    ir.NodeReferenceExpression,
                ):
                    continue

                if expression.node_id not in index:
                    raise compiler_error(
                        f"Unresolved expression reference: "
                        f"{expression.node_id}",
                        node=expected,
                    )

                if expression.node_id not in compiled.dependencies:
                    raise compiler_error(
                        f"Undeclared expression dependency: "
                        f"{expression.node_id}",
                        node=expected,
                    )

                referenced = index[expression.node_id]

                if expression.data_type != referenced.output_type:
                    raise compiler_error(
                        "Node reference type does not match "
                        "the referenced validated output.",
                        node=expected,
                    )

            index[compiled.node_id] = compiled

            if compiled.target is not None:
                if compiled.target in targets:
                    raise compiler_error(
                        f"Duplicate target assignment: "
                        f"{compiled.target}",
                        node=expected,
                    )

                targets[compiled.target] = (
                    compiled.node_id
                )

            checks.extend(
                freeze_runtime_check(check)
                for check in compiled.runtime_checks
            )

        if not targets:
            raise compiler_error(
                "Compiled plan has no target assignments."
            )

        object.__setattr__(
            self,
            "nodes",
            nodes,
        )

        object.__setattr__(
            self,
            "node_index",
            MappingProxyType(index),
        )

        object.__setattr__(
            self,
            "target_assignments",
            MappingProxyType(targets),
        )

        object.__setattr__(
            self,
            "runtime_checks",
            tuple(checks),
        )

    @property
    def node_count(self) -> int:
        return len(self.nodes)

    @property
    def target_count(self) -> int:
        return len(self.target_assignments)

    @property
    def intermediate_count(self) -> int:
        return sum(
            node.is_intermediate
            for node in self.nodes
        )

    @property
    def shared_node_count(self) -> int:
        return sum(
            node.is_shared
            for node in self.nodes
        )

    @property
    def runtime_check_count(self) -> int:
        return len(self.runtime_checks)

    @property
    def semantic_runtime_check_count(self) -> int:
        return sum(
            len(node.semantic_runtime_checks)
            for node in self.nodes
        )

    @property
    def handler_runtime_check_count(self) -> int:
        return sum(
            len(node.handler_runtime_checks)
            for node in self.nodes
        )

    @property
    def expression_count(self) -> int:
        return sum(
            node.expression_count
            for node in self.nodes
        )

    @property
    def max_expression_depth(self) -> int:
        return max(
            (
                node.expression_depth
                for node in self.nodes
            ),
            default=0,
        )

    @property
    def source_types(self) -> Mapping[str, LogicalType]:
        return self.validated_plan.source_types

    @property
    def target_types(self) -> Mapping[str, LogicalType]:
        return self.validated_plan.target_types

    def get_node(self, node_id: str) -> CompiledNode:
        if node_id not in self.node_index:
            raise compiler_error(
                f"Unknown compiled node: {node_id}"
            )

        return self.node_index[node_id]

    def get_expression(
        self,
        node_id: str,
    ) -> ir.Expression:
        return self.get_node(node_id).expression

    def get_output_type(
        self,
        node_id: str,
    ) -> LogicalType:
        return self.get_node(node_id).output_type

    def get_target_node(
        self,
        field_pointer: str,
    ) -> CompiledNode:
        if field_pointer not in self.target_assignments:
            raise compiler_error(
                f"No compiled assignment for target "
                f"'{field_pointer}'.",
                field_pointer=field_pointer,
            )

        return self.get_node(
            self.target_assignments[field_pointer]
        )

    def get_target_expression(
        self,
        field_pointer: str,
    ) -> ir.Expression:
        return self.get_target_node(
            field_pointer
        ).expression

    def get_target_reference(
        self,
        field_pointer: str,
    ) -> ir.NodeReferenceExpression:
        node = self.get_target_node(field_pointer)

        return ir.node_reference(
            node.node_id,
            node.output_type,
        )

    def get_execution_order(self) -> tuple[str, ...]:
        return tuple(
            node.node_id
            for node in self.nodes
        )

    def get_intermediate_nodes(
        self,
    ) -> tuple[CompiledNode, ...]:
        return tuple(
            node
            for node in self.nodes
            if node.is_intermediate
        )

    def get_target_nodes(
        self,
    ) -> tuple[CompiledNode, ...]:
        return tuple(
            node
            for node in self.nodes
            if node.target is not None
        )

    def get_shared_nodes(
        self,
    ) -> tuple[CompiledNode, ...]:
        return tuple(
            node
            for node in self.nodes
            if node.is_shared
        )

    @property
    def failures(self) -> tuple[ir.FailurePredicate, ...]:
        return tuple(f for node in self.nodes for f in node.failures)

    @property
    def failure_count(self) -> int:
        return len(self.failures)

    def get_failures(self, node_id: str | None = None) -> tuple[ir.FailurePredicate, ...]:
        return self.failures if node_id is None else self.get_node(node_id).failures

    def get_runtime_checks(
        self,
        node_id: str | None = None,
    ) -> tuple[RuntimeCheck, ...]:
        if node_id is None:
            return self.runtime_checks

        self.get_node(node_id)

        return tuple(
            check
            for check in self.runtime_checks
            if check.node_id == node_id
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_count": self.node_count,
            "target_count": self.target_count,
            "intermediate_count": self.intermediate_count,
            "shared_node_count": self.shared_node_count,
            "runtime_check_count": self.runtime_check_count,
            "semantic_runtime_check_count": (
                self.semantic_runtime_check_count
            ),
            "handler_runtime_check_count": (
                self.handler_runtime_check_count
            ),
            "expression_count": self.expression_count,
            "max_expression_depth": (
                self.max_expression_depth
            ),
            "execution_order": list(
                self.get_execution_order()
            ),
            "target_assignments": dict(
                self.target_assignments
            ),
            "source_types": {
                pointer: ir.logical_type_to_dict(data_type)
                for pointer, data_type
                in self.source_types.items()
            },
            "target_types": {
                pointer: ir.logical_type_to_dict(data_type)
                for pointer, data_type
                in self.target_types.items()
            },
            **({"failure_count": self.failure_count, "failures": [f.to_dict() for f in self.failures]} if self.failures else {}),
            "nodes": [
                node.to_dict()
                for node in self.nodes
            ],
            "runtime_checks": [
                serialize_runtime_check(check)
                for check in self.runtime_checks
            ],
        }


# ==================================================
# EXPRESSION COMPILER
# ==================================================


class ExpressionCompiler:
    """
    Converts a validated transformation graph into
    typed symbolic expressions.

    Responsibilities:
        - Resolve validated bindings.
        - Preserve symbolic dependencies.
        - Invoke trusted transformation handlers.
        - Validate handler output contracts.
        - Collect runtime obligations.

    Does not perform Spark execution, target
    construction or source code generation.
    """

    def __init__(
        self,
        context: CompilationContext,
        *,
        dispatcher: HandlerDispatcher | None = None,
    ) -> None:
        if not isinstance(
            context,
            CompilationContext,
        ):
            raise compiler_error(
                "ExpressionCompiler requires "
                "a CompilationContext."
            )

        self.context = context

        self.types = TypeSystem(
            context.data_type_registry
        )

        if dispatcher is None:
            dispatcher = create_production_dispatcher(
                context
            )

        elif not isinstance(
            dispatcher,
            HandlerDispatcher,
        ):
            raise compiler_error(
                "Invalid handler dispatcher."
            )

        # Always validate against the active context.
        # A previously sealed dispatcher may have
        # been created for another registry.
        dispatcher.seal(
            context,
            reject_extra=True,
        )

        self.dispatcher = dispatcher

    # ==============================================
    # PUBLIC COMPILATION ENTRY POINT
    # ==============================================

    def compile(
        self,
        validated_plan: ValidatedExecutionPlan | None = None,
    ) -> CompiledExpressionPlan:
        """
        Compile an existing validated plan.

        When no plan is supplied, build and validate
        one using the active CompilationContext.
        """

        if validated_plan is None:
            execution_plan = ExecutionPlanner(
                self.context
            ).build()

            validated_plan = SemanticValidator(
                self.context
            ).validate(execution_plan)

        else:
            self._validate_plan_identity(
                validated_plan
            )

        # Recheck registry coverage before compilation.
        self.dispatcher.validate_coverage(
            self.context,
            reject_extra=True,
        )

        compiled_nodes: list[CompiledNode] = []

        compiled_index: dict[str, CompiledNode] = {}

        for validated_node in validated_plan.nodes:
            compiled = self._compile_node(
                validated_node,
                compiled_index,
            )

            if compiled.node_id in compiled_index:
                raise compiler_error(
                    f"Duplicate compiled node: "
                    f"{compiled.node_id}",
                    node=validated_node,
                )

            compiled_nodes.append(compiled)

            compiled_index[compiled.node_id] = compiled

        return CompiledExpressionPlan(
            validated_plan=validated_plan,
            nodes=tuple(compiled_nodes),
        )

    # ==============================================
    # VALIDATED PLAN IDENTITY
    # ==============================================

    def _validate_plan_identity(
        self,
        plan: ValidatedExecutionPlan,
    ) -> None:
        if not isinstance(
            plan,
            ValidatedExecutionPlan,
        ):
            raise compiler_error(
                "Expected a ValidatedExecutionPlan."
            )

        configured_nodes = tuple(
            self.context.mapping_config.nodes
        )

        planned_nodes = tuple(
            item.node
            for item in plan.execution_plan.nodes
        )

        if configured_nodes != planned_nodes:
            raise compiler_error(
                "Validated plan does not belong to "
                "the active mapping configuration."
            )

        # Revalidate using the active schemas and
        # registries. Matching mapping nodes alone
        # does not establish schema identity.
        expected_execution_plan = ExecutionPlanner(
            self.context
        ).build()

        expected_plan = SemanticValidator(
            self.context
        ).validate(expected_execution_plan)

        if plan.nodes != expected_plan.nodes:
            raise compiler_error(
                "Validated node metadata does not match "
                "the active compilation context."
            )

        if plan.source_types != expected_plan.source_types:
            raise compiler_error(
                "Validated source types do not match "
                "the active compilation context."
            )

        if plan.target_types != expected_plan.target_types:
            raise compiler_error(
                "Validated target types do not match "
                "the active compilation context."
            )

        if plan.runtime_checks != expected_plan.runtime_checks:
            raise compiler_error(
                "Validated runtime obligations do not "
                "match the active compilation context."
            )

        if (
            plan.execution_plan.target_assignments
            != expected_execution_plan.target_assignments
        ):
            raise compiler_error(
                "Validated target assignments do not "
                "match the active compilation context."
            )

    # ==============================================
    # INDIVIDUAL NODE COMPILATION
    # ==============================================

    def _compile_node(
        self,
        node: ValidatedNode,
        compiled_index: Mapping[str, CompiledNode],
    ) -> CompiledNode:
        try:
            self._validate_dependencies(
                node,
                compiled_index,
            )

            inputs = self._resolve_inputs(
                node,
                compiled_index,
            )

            handler_context = HandlerContext(
                node=node,
                inputs=inputs,
                types=self.types,
            )

            result = self.dispatcher.dispatch(
                handler_context
            )

            self._validate_expression_references(
                node,
                result.expression,
                compiled_index,
            )

            for failure in result.failures:
                self._validate_expression_references(
                    node, failure.predicate, compiled_index
                )

            return self._build_compiled_node(
                node,
                result,
            )

        except CompilationError as error:
            if (
                error.node_id == node.node_id
                and error.operation == node.operation
            ):
                raise

            raise CompilationError(
                str(error),
                stage=error.stage,
                node_id=node.node_id,
                operation=node.operation,
                field_pointer=(
                    error.field_pointer
                    if error.field_pointer is not None
                    else node.target
                ),
            ) from error

        except Exception as error:
            raise compiler_error(
                f"Unexpected expression compilation "
                f"failure: {type(error).__name__}: "
                f"{error}",
                node=node,
            ) from error

    # ==============================================
    # DEPENDENCY VALIDATION
    # ==============================================

    def _validate_dependencies(
        self,
        node: ValidatedNode,
        compiled_index: Mapping[str, CompiledNode],
    ) -> None:
        for dependency in node.planned_node.dependencies:
            if dependency not in compiled_index:
                raise compiler_error(
                    f"Node dependency '{dependency}' "
                    "has not been compiled.",
                    node=node,
                )

    # ==============================================
    # INPUT RESOLUTION
    # ==============================================

    def _resolve_inputs(
        self,
        node: ValidatedNode,
        compiled_index: Mapping[str, CompiledNode],
    ) -> Mapping[str, tuple[HandlerInput, ...]]:
        inputs: dict[str, tuple[HandlerInput, ...]] = {}

        for port_id, bindings in node.bindings.items():
            resolved: list[HandlerInput] = []

            for binding in bindings:
                expression = self._resolve_binding(
                    node,
                    binding,
                    compiled_index,
                )

                resolved.append(
                    HandlerInput(
                        binding=binding,
                        expression=expression,
                    )
                )

            inputs[port_id] = tuple(resolved)

        return MappingProxyType(inputs)

    def _resolve_binding(
        self,
        node: ValidatedNode,
        binding: ResolvedBinding,
        compiled_index: Mapping[str, CompiledNode],
    ) -> ir.Expression:
        if binding.kind == "source":
            return self._resolve_source_binding(
                node,
                binding,
            )

        if binding.kind == "literal":
            return self._resolve_literal_binding(
                node,
                binding,
            )

        if binding.kind == "node":
            return self._resolve_node_binding(
                node,
                binding,
                compiled_index,
            )

        raise compiler_error(
            f"Unsupported binding kind: {binding.kind}",
            node=node,
        )

    # ==============================================
    # SOURCE BINDINGS
    # ==============================================

    def _resolve_source_binding(
        self,
        node: ValidatedNode,
        binding: ResolvedBinding,
    ) -> ir.ColumnExpression:
        source_field = binding.source_field

        if source_field is None:
            raise compiler_error(
                "Source binding has no resolved field.",
                node=node,
            )

        if binding.reference != source_field.pointer:
            raise compiler_error(
                "Source binding reference does not "
                "match its resolved field.",
                node=node,
                field_pointer=source_field.pointer,
            )

        return ir.column(
            source_field.path,
            binding.data_type,
        )

    # ==============================================
    # LITERAL BINDINGS
    # ==============================================

    def _resolve_literal_binding(
        self,
        node: ValidatedNode,
        binding: ResolvedBinding,
    ) -> ir.LiteralExpression:
        if binding.kind != "literal":
            raise compiler_error(
                "Expected a literal binding.",
                node=node,
            )

        return ir.literal(
            binding.binding.value,
            binding.data_type,
        )

    # ==============================================
    # NODE BINDINGS
    # ==============================================

    def _resolve_node_binding(
        self,
        node: ValidatedNode,
        binding: ResolvedBinding,
        compiled_index: Mapping[str, CompiledNode],
    ) -> ir.NodeReferenceExpression:
        reference = binding.reference

        if reference is None:
            raise compiler_error(
                "Node binding has no reference.",
                node=node,
            )

        if reference not in compiled_index:
            raise compiler_error(
                f"Referenced node '{reference}' "
                "has not been compiled.",
                node=node,
            )

        if reference not in node.planned_node.dependencies:
            raise compiler_error(
                f"Undeclared node dependency: {reference}",
                node=node,
            )

        referenced_node = compiled_index[reference]

        if binding.data_type != referenced_node.output_type:
            raise compiler_error(
                f"Binding type for node '{reference}' "
                "does not match its validated output type.",
                node=node,
            )

        if not self.types.is_compatible(
            (referenced_node.expression_type.with_nullable(False)
             if referenced_node.failures and not binding.data_type.nullable
             else referenced_node.expression_type),
            binding.data_type,
            check_nullability=True,
        ):
            raise compiler_error(
                f"Compiled output of node '{reference}' "
                "is incompatible with its binding type.",
                node=node,
            )

        # Do not inline the referenced expression.
        # Preserve the validated type contract.
        return ir.node_reference(
            reference,
            binding.data_type,
        )

    # ==============================================
    # HANDLER EXPRESSION INTEGRITY
    # ==============================================

    def _validate_expression_references(
        self,
        node: ValidatedNode,
        expression: ir.Expression,
        compiled_index: Mapping[str, CompiledNode],
    ) -> None:
        allowed_dependencies = set(
            node.planned_node.dependencies
        )

        allowed_sources: dict[
            tuple[str, ...],
            LogicalType,
        ] = {}

        for bindings in node.bindings.values():
            for binding in bindings:
                if (
                    binding.kind == "source"
                    and binding.source_field is not None
                ):
                    path = binding.source_field.path

                    existing = allowed_sources.get(path)

                    if (
                        existing is not None
                        and existing != binding.data_type
                    ):
                        raise compiler_error(
                            "Conflicting source binding types.",
                            node=node,
                        )

                    allowed_sources[path] = (
                        binding.data_type
                    )

        for item in ir.walk_expression(
            expression,
            unique=True,
        ):
            if isinstance(
                item,
                ir.NodeReferenceExpression,
            ):
                reference = item.node_id

                if reference not in allowed_dependencies:
                    raise compiler_error(
                        f"Handler emitted undeclared "
                        f"node reference '{reference}'.",
                        node=node,
                    )

                if reference not in compiled_index:
                    raise compiler_error(
                        f"Handler emitted unresolved "
                        f"node reference '{reference}'.",
                        node=node,
                    )

                referenced = compiled_index[reference]

                if item.data_type != referenced.output_type:
                    raise compiler_error(
                        f"Handler emitted an invalid type "
                        f"for node reference '{reference}'.",
                        node=node,
                    )

            elif isinstance(
                item,
                ir.ColumnExpression,
            ):
                if item.path not in allowed_sources:
                    raise compiler_error(
                        f"Handler emitted undeclared "
                        f"source column '{item.pointer}'.",
                        node=node,
                        field_pointer=item.pointer,
                    )

                if item.data_type != allowed_sources[item.path]:
                    raise compiler_error(
                        f"Handler emitted an invalid type "
                        f"for source column '{item.pointer}'.",
                        node=node,
                        field_pointer=item.pointer,
                    )

    # ==============================================
    # COMPILED NODE CONSTRUCTION
    # ==============================================

    def _build_compiled_node(
        self,
        node: ValidatedNode,
        result: HandlerResult,
    ) -> CompiledNode:
        if not isinstance(result, HandlerResult):
            raise compiler_error(
                "Handler returned an invalid result.",
                node=node,
            )

        if not ir.same_type_shape(
            result.data_type,
            node.output_type,
        ):
            raise compiler_error(
                "Handler output shape does not match "
                "the validated output shape.",
                node=node,
            )

        if not self.types.is_compatible(
            (result.data_type.with_nullable(False)
             if result.failures and node.error_policy == "fail" and not node.output_type.nullable
             else result.data_type),
            node.output_type,
            check_nullability=True,
        ):
            raise compiler_error(
                "Handler output violates the validated "
                "type or nullability contract.",
                node=node,
            )

        return CompiledNode(
            validated_node=node,
            expression=result.expression,
            handler_runtime_checks=result.runtime_checks,
            failures=result.failures,
        )


# ==================================================
# PUBLIC CONVENIENCE FUNCTION
# ==================================================


def compile_expressions(
    context: CompilationContext,
    validated_plan: ValidatedExecutionPlan | None = None,
    *,
    dispatcher: HandlerDispatcher | None = None,
) -> CompiledExpressionPlan:
    """
    Compile the active mapping configuration into
    a complete symbolic expression plan.
    """

    compiler = ExpressionCompiler(
        context,
        dispatcher=dispatcher,
    )

    return compiler.compile(validated_plan)
