
from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Callable, Mapping, Sequence

from app.compiler.context import CompilationError

from app.compiler.semantic_validator import (
    ResolvedBinding,
    RuntimeCheck,
    ValidatedNode,
)

from app.compiler.type_system import (
    LogicalType,
    TypeSystem,
)

from app.compiler.expressions import (
    Expression,
    LiteralExpression,
    CastMode,
    cast,
    literal,
    freeze_value,
    same_type_shape,
    validate_expression_type,
    FailurePredicate,
    FailureStage,
    SafeExpressionResult,
    failure_predicate,
)


# ==================================================
# HANDLER ERRORS
# ==================================================


HANDLER_STAGE = "expression_compilation"


def handler_error(
    node: ValidatedNode,
    message: str,
) -> CompilationError:

    return CompilationError(
        message,
        stage=HANDLER_STAGE,
        node_id=node.node_id,
        operation=node.operation,
        field_pointer=node.target,
    )


# ==================================================
# PARAMETER SENTINEL
# ==================================================


_MISSING = object()


# ==================================================
# RESOLVED HANDLER INPUT
# ==================================================


@dataclass(frozen=True)
class HandlerInput:
    """
    Associates a validated mapping binding with
    its corresponding symbolic expression.

    The binding contains semantic information
    resolved during Stage 1.

    The expression contains the executable
    symbolic representation constructed during
    Stage 2.
    """

    binding: ResolvedBinding

    expression: Expression

    def __post_init__(self) -> None:

        if not isinstance(
            self.binding,
            ResolvedBinding,
        ):

            raise CompilationError(
                "Handler input requires "
                "a ResolvedBinding instance.",
                stage=HANDLER_STAGE,
            )

        if not isinstance(
            self.expression,
            Expression,
        ):

            raise CompilationError(
                "Handler input requires "
                "an Expression instance.",
                stage=HANDLER_STAGE,
            )

        if (
            self.binding.data_type
            != self.expression.data_type
        ):

            raise CompilationError(
                "Handler input expression type "
                "does not match its validated "
                "binding type.",
                stage=HANDLER_STAGE,
            )

    @property
    def port_id(self) -> str:

        return self.binding.port_id

    @property
    def occurrence(self) -> int:

        return self.binding.occurrence

    @property
    def kind(self) -> str:

        return self.binding.kind

    @property
    def data_type(self) -> LogicalType:

        return self.expression.data_type

    @property
    def metadata(self) -> Mapping[str, Any]:

        return freeze_value(
            self.binding.metadata
        )

    @property
    def reference(self) -> str | None:

        return self.binding.reference

    @property
    def is_source(self) -> bool:

        return self.kind == "source"

    @property
    def is_node(self) -> bool:

        return self.kind == "node"

    @property
    def is_literal(self) -> bool:

        return self.kind == "literal"


# ==================================================
# HANDLER CONTEXT
# ==================================================


@dataclass(frozen=True)
class HandlerContext:
    """
    Complete compilation context for one
    validated transformation node.

    A handler must consume only the information
    provided through this context.

    Handlers must not load configurations,
    access storage or independently resolve
    mapping dependencies.
    """

    node: ValidatedNode

    inputs: Mapping[
        str,
        tuple[HandlerInput, ...],
    ]

    types: TypeSystem

    _parameters: Mapping[str, Any] = field(
        init=False,
        repr=False,
    )

    def __post_init__(self) -> None:

        if not isinstance(
            self.node,
            ValidatedNode,
        ):

            raise CompilationError(
                "Handler context requires "
                "a ValidatedNode instance.",
                stage=HANDLER_STAGE,
            )

        if not isinstance(
            self.types,
            TypeSystem,
        ):

            raise self.error(
                "Handler context requires "
                "a TypeSystem instance."
            )

        if not isinstance(
            self.inputs,
            Mapping,
        ):

            raise self.error(
                "Handler inputs must be "
                "provided as a mapping."
            )

        normalized_inputs = (
            self._normalize_inputs()
        )

        object.__setattr__(
            self,
            "inputs",
            MappingProxyType(
                normalized_inputs
            ),
        )

        try:

            parameters = freeze_value(
                self.node.parameters
            )

        except CompilationError as error:

            raise self.error(
                "Unable to normalize handler "
                f"parameters: {error}"
            ) from error

        object.__setattr__(
            self,
            "_parameters",
            parameters,
        )

        try:

            validate_expression_type(
                self.output_type
            )

        except CompilationError as error:

            raise self.error(
                "Invalid handler output type: "
                f"{error}"
            ) from error

    # ==============================================
    # INPUT NORMALIZATION
    # ==============================================

    def _normalize_inputs(
        self,
    ) -> dict[
        str,
        tuple[HandlerInput, ...],
    ]:

        expected_ports = set(
            self.node.bindings
        )

        actual_ports = set(
            self.inputs
        )

        unknown_ports = (
            actual_ports - expected_ports
        )

        if unknown_ports:

            raise self.error(
                "Unexpected handler input ports: "
                + ", ".join(
                    sorted(
                        str(port)
                        for port in unknown_ports
                    )
                )
            )

        result = {}

        for port_id, expected_bindings in (
            self.node.bindings.items()
        ):

            provided = self.inputs.get(
                port_id,
                (),
            )

            if not isinstance(
                provided,
                (tuple, list),
            ):

                raise self.error(
                    f"Input port '{port_id}' "
                    "must contain an ordered "
                    "sequence of HandlerInput "
                    "instances."
                )

            provided = tuple(provided)

            if len(provided) != len(
                expected_bindings
            ):

                raise self.error(
                    f"Input port '{port_id}' "
                    "does not match the validated "
                    "binding cardinality. "
                    f"Expected "
                    f"{len(expected_bindings)}, "
                    f"received {len(provided)}."
                )

            for expected, actual in zip(
                expected_bindings,
                provided,
            ):

                if not isinstance(
                    actual,
                    HandlerInput,
                ):

                    raise self.error(
                        f"Input port '{port_id}' "
                        "contains an invalid "
                        "handler input."
                    )

                if actual.binding != expected:

                    raise self.error(
                        f"Input port '{port_id}' "
                        "contains a binding that "
                        "does not match the "
                        "validated execution plan."
                    )

                if actual.port_id != port_id:

                    raise self.error(
                        "Handler input is assigned "
                        "to an incorrect port."
                    )

                if (
                    actual.data_type
                    != expected.data_type
                ):

                    raise self.error(
                        f"Input port '{port_id}' "
                        "contains an expression "
                        "with an incorrect "
                        "logical type."
                    )

            result[port_id] = provided

        return result

    # ==============================================
    # NODE INFORMATION
    # ==============================================

    @property
    def node_id(self) -> str:

        return self.node.node_id

    @property
    def operation(self) -> str:

        return self.node.operation

    @property
    def handler_id(self) -> str:

        return self.node.handler_id

    @property
    def operation_version(self) -> int:

        return (
            self.node.planned_node
            .operation_version
        )

    @property
    def target(self) -> str | None:

        return self.node.target

    @property
    def output_type(self) -> LogicalType:

        return self.node.output_type

    @property
    def target_type(
        self,
    ) -> LogicalType | None:

        return self.node.target_type

    @property
    def null_policy(self) -> str:

        return self.node.null_policy

    @property
    def error_policy(self) -> str:

        return self.node.error_policy

    @property
    def parameters(
        self,
    ) -> Mapping[str, Any]:

        return self._parameters

    @property
    def is_intermediate(self) -> bool:

        return self.target is None

    @property
    def is_terminal(self) -> bool:

        return self.target is not None

    # ==============================================
    # POLICY INFORMATION
    # ==============================================

    @property
    def uses_native_null_policy(self) -> bool:

        return self.null_policy == "native"

    @property
    def skips_nulls(self) -> bool:

        return self.null_policy == "skip"

    @property
    def uses_first_non_null(self) -> bool:

        return (
            self.null_policy
            == "first_non_null"
        )

    @property
    def fails_on_error(self) -> bool:

        return self.error_policy == "fail"

    @property
    def returns_null_on_error(self) -> bool:

        return (
            self.error_policy
            == "return_null"
        )

    # ==============================================
    # ERROR UTILITIES
    # ==============================================

    def error(
        self,
        message: str,
    ) -> CompilationError:

        return handler_error(
            self.node,
            message,
        )

    def require(
        self,
        condition: bool,
        message: str,
    ) -> None:

        if not condition:

            raise self.error(message)

    # ==============================================
    # PORT ACCESS
    # ==============================================

    def has_port(
        self,
        port_id: str,
    ) -> bool:

        return port_id in self.inputs

    def has_input(
        self,
        port_id: str,
    ) -> bool:

        return bool(
            self.get_inputs(port_id)
        )

    def get_inputs(
        self,
        port_id: str,
    ) -> tuple[HandlerInput, ...]:

        if port_id not in self.inputs:

            raise self.error(
                f"Unknown handler input port: "
                f"'{port_id}'."
            )

        return self.inputs[port_id]

    def input_count(
        self,
        port_id: str,
    ) -> int:

        return len(
            self.get_inputs(port_id)
        )

    def get_input(
        self,
        port_id: str,
    ) -> HandlerInput:
        """
        Retrieve a port containing exactly
        one binding.
        """

        inputs = self.get_inputs(
            port_id
        )

        if len(inputs) != 1:

            raise self.error(
                f"Input port '{port_id}' "
                "requires exactly one input. "
                f"Received {len(inputs)}."
            )

        return inputs[0]

    def get_optional_input(
        self,
        port_id: str,
    ) -> HandlerInput | None:
        """
        Retrieve a port containing zero
        or one binding.
        """

        inputs = self.get_inputs(
            port_id
        )

        if len(inputs) > 1:

            raise self.error(
                f"Optional input port '{port_id}' "
                "cannot contain multiple inputs."
            )

        if not inputs:
            return None

        return inputs[0]

    def get_input_at(
        self,
        port_id: str,
        index: int,
    ) -> HandlerInput:
        """
        Retrieve an input by its zero-based
        position within an ordered port.
        """

        inputs = self.get_inputs(
            port_id
        )

        if (
            type(index) is not int
            or index < 0
            or index >= len(inputs)
        ):

            raise self.error(
                f"Invalid input index {index} "
                f"for port '{port_id}'."
            )

        return inputs[index]

    # ==============================================
    # EXPRESSION ACCESS
    # ==============================================

    def get_expression(
        self,
        port_id: str,
    ) -> Expression:

        return self.get_input(
            port_id
        ).expression

    def get_expressions(
        self,
        port_id: str,
    ) -> tuple[Expression, ...]:

        return tuple(
            item.expression
            for item in self.get_inputs(
                port_id
            )
        )

    def get_optional_expression(
        self,
        port_id: str,
    ) -> Expression | None:

        item = self.get_optional_input(
            port_id
        )

        if item is None:
            return None

        return item.expression

    def get_expression_at(
        self,
        port_id: str,
        index: int,
    ) -> Expression:

        return self.get_input_at(
            port_id,
            index,
        ).expression

    # ==============================================
    # INPUT TYPE ACCESS
    # ==============================================

    def get_input_type(
        self,
        port_id: str,
    ) -> LogicalType:

        return self.get_input(
            port_id
        ).data_type

    def get_input_types(
        self,
        port_id: str,
    ) -> tuple[LogicalType, ...]:

        return tuple(
            item.data_type
            for item in self.get_inputs(
                port_id
            )
        )

    # ==============================================
    # BINDING METADATA ACCESS
    # ==============================================

    def get_binding_metadata(
        self,
        port_id: str,
        index: int = 0,
    ) -> Mapping[str, Any]:

        return self.get_input_at(
            port_id,
            index,
        ).metadata

    def get_metadata_value(
        self,
        port_id: str,
        name: str,
        *,
        index: int = 0,
        default: Any = _MISSING,
    ) -> Any:

        metadata = self.get_binding_metadata(
            port_id,
            index,
        )

        if name in metadata:

            return metadata[name]

        if default is not _MISSING:

            return default

        raise self.error(
            f"Missing binding metadata '{name}' "
            f"for port '{port_id}' "
            f"at index {index}."
        )

    # ==============================================
    # PARAMETER ACCESS
    # ==============================================

    def has_parameter(
        self,
        name: str,
    ) -> bool:

        return name in self.parameters

    def get_parameter(
        self,
        name: str,
        default: Any = _MISSING,
    ) -> Any:

        if name in self.parameters:

            return self.parameters[name]

        if default is not _MISSING:

            return default

        raise self.error(
            f"Missing transformation "
            f"parameter: '{name}'."
        )

    def get_string_parameter(
        self,
        name: str,
        default: Any = _MISSING,
    ) -> str:

        value = self.get_parameter(
            name,
            default,
        )

        if not isinstance(value, str):

            raise self.error(
                f"Parameter '{name}' "
                "must be a string."
            )

        return value

    def get_integer_parameter(
        self,
        name: str,
        default: Any = _MISSING,
    ) -> int:

        value = self.get_parameter(
            name,
            default,
        )

        if type(value) is not int:

            raise self.error(
                f"Parameter '{name}' "
                "must be an integer."
            )

        return value

    def get_boolean_parameter(
        self,
        name: str,
        default: Any = _MISSING,
    ) -> bool:

        value = self.get_parameter(
            name,
            default,
        )

        if type(value) is not bool:

            raise self.error(
                f"Parameter '{name}' "
                "must be a Boolean."
            )

        return value

    def get_sequence_parameter(
        self,
        name: str,
        default: Any = _MISSING,
    ) -> tuple[Any, ...]:

        value = self.get_parameter(
            name,
            default,
        )

        if not isinstance(
            value,
            (list, tuple),
        ):

            raise self.error(
                f"Parameter '{name}' "
                "must be an array."
            )

        return tuple(value)

    def get_mapping_parameter(
        self,
        name: str,
        default: Any = _MISSING,
    ) -> Mapping[str, Any]:

        value = self.get_parameter(
            name,
            default,
        )

        if not isinstance(
            value,
            Mapping,
        ):

            raise self.error(
                f"Parameter '{name}' "
                "must be an object."
            )

        return value

    def get_type_parameter(
        self,
        name: str,
    ) -> LogicalType:
        """
        Resolve a logical type descriptor
        using the existing TypeSystem.

        Immutable parameter structures are
        converted back into ordinary Python
        dictionaries and lists before being
        passed to the Stage 1 type resolver.
        """

        descriptor = self.get_mapping_parameter(
            name
        )

        try:

            data_type = (
                self.types.from_descriptor(
                    mutable_value(descriptor)
                )
            )

            self.types.require_executable(
                data_type
            )

            return data_type

        except (
            CompilationError,
            ValueError,
            TypeError,
            KeyError,
        ) as error:

            raise self.error(
                f"Unable to resolve type "
                f"parameter '{name}': {error}"
            ) from error

    # ==============================================
    # LOGICAL TYPE CONSTRUCTION
    # ==============================================

    def primitive_type(
        self,
        name: str,
        *,
        nullable: bool = False,
    ) -> LogicalType:

        try:

            data_type = self.types.primitive(
                name,
                nullable=nullable,
            )

            self.types.require_executable(
                data_type
            )

            return data_type

        except (
            CompilationError,
            ValueError,
            TypeError,
        ) as error:

            raise self.error(
                "Unable to construct primitive "
                f"type '{name}': {error}"
            ) from error

    def common_type(
        self,
        expressions: Sequence[Expression],
    ) -> LogicalType:
        """
        Resolve a common logical type for
        a collection of expressions.

        No additional widening rules are
        introduced at the handler layer.
        """

        expressions = tuple(expressions)

        if not expressions:

            raise self.error(
                "Cannot resolve a common type "
                "for an empty expression sequence."
            )

        for expression in expressions:

            if not isinstance(
                expression,
                Expression,
            ):

                raise self.error(
                    "Common type resolution "
                    "requires expressions."
                )

        try:

            data_type = self.types.common_type(
                [
                    expression.data_type
                    for expression in expressions
                ]
            )

            self.types.require_executable(
                data_type
            )

            return data_type

        except (
            CompilationError,
            ValueError,
            TypeError,
        ) as error:

            raise self.error(
                "Unable to resolve common "
                f"expression type: {error}"
            ) from error

    # ==============================================
    # LITERAL CONSTRUCTION
    # ==============================================

    def make_literal(
        self,
        value: Any,
        data_type: LogicalType | None = None,
    ) -> LiteralExpression:
        """
        Construct a typed literal.

        When no explicit type is supplied,
        use the existing TypeSystem to infer
        the literal type.
        """

        try:

            if data_type is None:

                data_type = (
                    self.types.from_literal(
                        mutable_value(value)
                    )
                )

            self.types.require_executable(
                data_type
            )

            return literal(
                value,
                data_type,
            )

        except (
            CompilationError,
            ValueError,
            TypeError,
        ) as error:

            raise self.error(
                "Unable to construct "
                f"typed literal: {error}"
            ) from error

    def make_null(
        self,
        data_type: LogicalType | None = None,
    ) -> LiteralExpression:
        """
        Construct a typed null literal.

        The returned type is always nullable.
        """

        if data_type is None:

            data_type = self.output_type

        return self.make_literal(
            None,
            data_type.with_nullable(True),
        )

    # ==============================================
    # TYPE COERCION
    # ==============================================

    def coerce(
        self,
        expression: Expression,
        target_type: LogicalType,
    ) -> Expression:
        """
        Apply a compatible implicit conversion.

        This method does not permit arbitrary
        explicit casts or nullability narrowing.

        The existing TypeSystem determines
        compatibility.

        Complex structural conversions are
        deliberately not lowered into a generic
        Spark cast here.
        """

        if not isinstance(
            expression,
            Expression,
        ):

            raise self.error(
                "Type coercion requires "
                "an Expression instance."
            )

        try:

            validate_expression_type(
                target_type
            )

        except CompilationError as error:

            raise self.error(
                "Invalid coercion target type: "
                f"{error}"
            ) from error

        source_type = expression.data_type

        if source_type == target_type:

            return expression

        try:

            compatible = (
                self.types.is_compatible(
                    source_type,
                    target_type,
                    check_nullability=True,
                )
            )

        except (
            CompilationError,
            ValueError,
            TypeError,
        ) as error:

            raise self.error(
                "Unable to evaluate "
                f"type compatibility: {error}"
            ) from error

        if not compatible:

            raise self.error(
                "Implicit coercion is not allowed "
                f"from {source_type.describe()} "
                f"to {target_type.describe()}."
            )

        if source_type.name == "null":

            return self.make_null(
                target_type
            )

        # Identical physical type shapes do
        # not require an actual Spark cast.
        #
        # Retain the expression's original
        # nullability information.

        if same_type_shape(
            source_type,
            target_type,
        ):

            return expression

        complex_types = {
            "array",
            "object",
            "map",
        }

        if (
            source_type.name in complex_types
            or target_type.name in complex_types
        ):

            raise self.error(
                "Complex structural coercion "
                "requires an operation-specific "
                "implementation."
            )

        try:

            return cast(
                expression,
                target_type.with_nullable(
                    source_type.nullable
                ),
                mode=CastMode.STRICT,
            )

        except CompilationError as error:

            raise self.error(
                "Unable to construct implicit "
                f"cast expression: {error}"
            ) from error

    def coerce_many(
        self,
        expressions: Sequence[Expression],
        target_type: LogicalType,
    ) -> tuple[Expression, ...]:

        return tuple(
            self.coerce(
                expression,
                target_type,
            )
            for expression in expressions
        )

    def coerce_to_common_type(
        self,
        expressions: Sequence[Expression],
    ) -> tuple[
        LogicalType,
        tuple[Expression, ...],
    ]:

        expressions = tuple(expressions)

        common = self.common_type(
            expressions
        )

        coerced = self.coerce_many(
            expressions,
            common,
        )

        return common, coerced

    # ==============================================
    # EXPLICIT CASTING
    # ==============================================

    def explicit_cast(
        self,
        expression: Expression,
        target_type: LogicalType,
        *,
        mode: CastMode | None = None,
    ) -> Expression:
        """
        Construct an explicit type conversion.

        Unlike implicit coercion, this method
        permits conversions allowed by the
        registry's explicit cast rules.

        It does not bypass the existing
        TypeSystem.
        """

        if not isinstance(
            expression,
            Expression,
        ):

            raise self.error(
                "Explicit casting requires "
                "an Expression instance."
            )

        try:

            validate_expression_type(
                target_type
            )

            # A null-only source always produces a nullable result.
            # Normalize before checking the registry cast rules.
            if expression.data_type.name == "null":
                target_type = target_type.with_nullable(True)

            allowed = self.types.can_cast(
                expression.data_type,
                target_type,
            )

        except (
            CompilationError,
            ValueError,
            TypeError,
        ) as error:

            raise self.error(
                "Unable to evaluate explicit "
                f"cast compatibility: {error}"
            ) from error

        if not allowed:

            raise self.error(
                "Explicit cast is not allowed "
                f"from "
                f"{expression.data_type.describe()} "
                f"to {target_type.describe()}."
            )

        if mode is None:

            if self.returns_null_on_error:

                mode = CastMode.SAFE

            else:

                mode = CastMode.STRICT

        try:

            mode = CastMode(mode)

        except (ValueError, TypeError) as error:

            raise self.error(
                f"Unsupported cast mode: {mode}."
            ) from error

        nullable = (
            target_type.nullable
            or expression.data_type.nullable
            or expression.data_type.name == "null"
            or mode == CastMode.SAFE
        )

        result_type = (
            target_type.with_nullable(nullable)
        )

        try:

            return cast(
                expression,
                result_type,
                mode=mode,
            )

        except CompilationError as error:

            raise self.error(
                "Unable to construct explicit "
                f"cast expression: {error}"
            ) from error

    # ==============================================
    # RUNTIME OBLIGATIONS
    # ==============================================

    def runtime_check(
        self,
        kind: str,
        *,
        field_pointer: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> RuntimeCheck:
        """
        Construct an additional runtime
        obligation associated with this node.

        Creating a RuntimeCheck does not
        enforce it.

        Enforcement belongs to later
        compiler stages.
        """

        if (
            not isinstance(kind, str)
            or not kind.strip()
        ):

            raise self.error(
                "Runtime check kind must be "
                "a non-empty string."
            )

        if details is None:

            normalized_details = (
                MappingProxyType({})
            )

        else:

            if not isinstance(
                details,
                Mapping,
            ):

                raise self.error(
                    "Runtime check details "
                    "must be a mapping."
                )

            try:

                normalized_details = (
                    freeze_value(details)
                )

            except CompilationError as error:

                raise self.error(
                    "Invalid runtime check "
                    f"details: {error}"
                ) from error

        return RuntimeCheck(
            kind=kind,
            node_id=self.node_id,
            operation=self.operation,
            field_pointer=field_pointer,
            details=normalized_details,
        )

    # ==============================================
    # RESULT CONSTRUCTION
    # ==============================================

    def record_failure(
        self,
        predicate: Expression,
        *,
        code: str,
        message: str,
    ) -> FailurePredicate:
        """Create a rejection predicate owned by this transformation node."""
        if not self.fails_on_error:
            raise self.error(
                "Rejection predicates require the fail error policy."
            )
        return failure_predicate(
            predicate,
            code=code,
            message=message,
            stage=FailureStage.TRANSFORMATION,
            node_id=self.node_id,
            operation=self.operation,
            field_pointer=self.target,
        )

    def safe_result(
        self,
        value: Expression,
        *,
        failures: Sequence[FailurePredicate] = (),
        runtime_checks: Sequence[RuntimeCheck] = (),
    ) -> HandlerResult:
        """Return a non-throwing IR value and its rejection conditions.

        Native Spark operation safety must still be established by the handler.
        """
        safe = SafeExpressionResult(value=value, failures=tuple(failures))
        return self.result(
            safe.value,
            runtime_checks=runtime_checks,
            failures=safe.failures,
        )

    def result(
        self,
        expression: Expression,
        *,
        runtime_checks: Sequence[
            RuntimeCheck
        ] = (),
        failures: Sequence[FailurePredicate] = (),
    ) -> HandlerResult:
        """
        Construct and validate the final
        result returned by a handler.
        """

        try:

            result = HandlerResult(
                expression=expression,
                runtime_checks=tuple(
                    runtime_checks
                ),
                failures=tuple(failures),
            )

        except CompilationError as error:

            raise self.error(
                "Invalid transformation handler "
                f"result: {error}"
            ) from error

        validate_handler_result(
            self,
            result,
        )

        return result


# ==================================================
# HANDLER RESULT
# ==================================================


@dataclass(frozen=True)
class HandlerResult:
    """
    Output of a transformation handler.

    expression:
        The symbolic expression implementing
        the transformation.

    runtime_checks:
        Additional runtime obligations introduced
        by the handler.

        Stage 1 runtime checks are maintained
        separately by the validated execution
        plan and must not be duplicated here.
    """

    expression: Expression

    runtime_checks: tuple[
        RuntimeCheck,
        ...
    ] = ()

    failures: tuple[FailurePredicate, ...] = ()

    def __post_init__(self) -> None:

        if not isinstance(
            self.expression,
            Expression,
        ):

            raise CompilationError(
                "Handler result requires "
                "an Expression instance.",
                stage=HANDLER_STAGE,
            )

        if not isinstance(self.failures, (tuple, list)):
            raise CompilationError(
                "Handler failures must be a sequence.", stage=HANDLER_STAGE
            )
        failures = tuple(self.failures)
        if failures:
            SafeExpressionResult(value=self.expression, failures=failures)
        object.__setattr__(self, "failures", failures)

        checks = tuple(
            self.runtime_checks
        )

        normalized_checks = []

        for check in checks:

            if not isinstance(
                check,
                RuntimeCheck,
            ):

                raise CompilationError(
                    "Handler runtime obligations "
                    "must be RuntimeCheck instances.",
                    stage=HANDLER_STAGE,
                )

            if (
                not isinstance(check.kind, str)
                or not check.kind.strip()
            ):

                raise CompilationError(
                    "Runtime check kind must be "
                    "a non-empty string.",
                    stage=HANDLER_STAGE,
                )

            details = freeze_value(
                check.details
                if check.details is not None
                else {}
            )

            if not isinstance(
                details,
                Mapping,
            ):

                raise CompilationError(
                    "Runtime check details "
                    "must be a mapping.",
                    stage=HANDLER_STAGE,
                )

            normalized_checks.append(
                RuntimeCheck(
                    kind=check.kind,
                    node_id=check.node_id,
                    operation=check.operation,
                    field_pointer=check.field_pointer,
                    details=details,
                )
            )

        object.__setattr__(
            self,
            "runtime_checks",
            tuple(normalized_checks),
        )

    @property
    def data_type(self) -> LogicalType:

        return self.expression.data_type

    @property
    def failure_count(self) -> int:
        return len(self.failures)

    @property
    def runtime_check_count(self) -> int:

        return len(
            self.runtime_checks
        )

    def to_dict(self) -> dict[str, Any]:

        result = {
            "expression": (
                self.expression.to_dict()
            ),

            "runtime_checks": [
                {
                    "kind": check.kind,

                    "node_id": check.node_id,

                    "operation": check.operation,

                    "field_pointer": (
                        check.field_pointer
                    ),

                    "details": mutable_value(
                        check.details
                        if check.details is not None
                        else {}
                    ),
                }

                for check in self.runtime_checks
            ],
        }
        if self.failures:
            result["failures"] = [item.to_dict() for item in self.failures]
        return result


# ==================================================
# HANDLER CONTRACT
# ==================================================


TransformationHandler = Callable[
    [HandlerContext],
    HandlerResult,
]


# ==================================================
# RESULT VALIDATION
# ==================================================


def validate_handler_result(
    context: HandlerContext,
    result: HandlerResult,
) -> None:
    """
    Verify that a handler respects the semantic
    contract established during Stage 1.

    A handler may return a more precise
    nullability description, but it must not
    change the validated physical type shape
    or introduce additional nullability.
    """

    if not isinstance(
        result,
        HandlerResult,
    ):

        raise context.error(
            "Transformation handler must "
            "return a HandlerResult instance."
        )

    actual_type = result.data_type

    expected_type = context.output_type

    if not same_type_shape(
        actual_type,
        expected_type,
    ):

        raise context.error(
            "Handler output type does not "
            "match the validated output type. "
            f"Expected "
            f"{expected_type.describe()}, "
            f"received "
            f"{actual_type.describe()}."
        )

    try:

        compatible = (
            context.types.is_compatible(
                actual_type,
                expected_type,
                check_nullability=True,
            )
        )

    except (
        CompilationError,
        ValueError,
        TypeError,
    ) as error:

        raise context.error(
            "Unable to validate handler "
            f"output compatibility: {error}"
        ) from error

    # A rejected row may carry a null placeholder. Accepted rows must
    # still satisfy the original validated logical contract. Only top-level
    # nullability may differ, and only with explicit rejection predicates.
    if not compatible and result.failures and context.fails_on_error:
        compatible = context.types.is_compatible(
            actual_type.with_nullable(False),
            expected_type,
            check_nullability=True,
        )

    if not compatible:

        raise context.error(
            "Handler output violates the "
            "validated type or nullability "
            "contract. "
            f"Expected "
            f"{expected_type.describe()}, "
            f"received "
            f"{actual_type.describe()}."
        )

    for item in result.failures:
        if not context.fails_on_error:
            raise context.error("Rejection predicates require the fail error policy.")
        if item.stage != FailureStage.TRANSFORMATION:
            raise context.error("Handler failures must belong to the transformation stage.")
        if item.node_id != context.node_id or item.operation != context.operation:
            raise context.error("Handler failure references an incorrect node or operation.")
        if item.field_pointer != context.target:
            raise context.error("Handler failure references an incorrect target field.")

    for check in result.runtime_checks:

        if check.node_id != context.node_id:

            raise context.error(
                "Handler runtime obligation "
                "references an incorrect node."
            )

        if check.operation != context.operation:

            raise context.error(
                "Handler runtime obligation "
                "references an incorrect "
                "transformation operation."
            )


# ==================================================
# MUTABLE VALUE CONVERSION
# ==================================================


def mutable_value(
    value: Any,
) -> Any:
    """
    Convert immutable handler values into
    ordinary Python collections.

    Unlike diagnostic serialization, this
    function preserves scalar Python types,
    including Decimal values.
    """

    if isinstance(value, Mapping):

        return {
            key: mutable_value(item)
            for key, item in value.items()
        }

    if isinstance(value, (tuple, list)):

        return [
            mutable_value(item)
            for item in value
        ]

    return value
