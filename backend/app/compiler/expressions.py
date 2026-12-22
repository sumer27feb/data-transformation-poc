
from __future__ import annotations

import math

from dataclasses import dataclass, fields
from decimal import Decimal
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping

from app.compiler.context import CompilationError

from app.compiler.schema_resolver import (
    quote_spark_path,
    path_to_pointer,
)

from app.compiler.type_system import LogicalType


# ==================================================
# EXPRESSION ERRORS
# ==================================================


def expression_error(message: str) -> CompilationError:
    return CompilationError(
        message,
        stage="expression_construction",
    )


# ==================================================
# SUPPORTED EXPRESSION KINDS
# ==================================================


class ExpressionKind(str, Enum):

    COLUMN = "column"
    LITERAL = "literal"
    NODE_REFERENCE = "node_reference"
    FUNCTION = "function"
    CAST = "cast"
    BINARY = "binary"
    UNARY = "unary"
    CONDITIONAL = "conditional"
    FIELD = "field"
    ARRAY = "array"
    STRUCT = "struct"
    MAP = "map"
    ALIAS = "alias"
    FAILURE = "failure"


class CastMode(str, Enum):

    STRICT = "strict"
    SAFE = "safe"


class BinaryOperator(str, Enum):

    ADD = "+"
    SUBTRACT = "-"
    MULTIPLY = "*"
    DIVIDE = "/"
    MODULO = "%"

    EQUAL = "=="
    NOT_EQUAL = "!="

    GREATER_THAN = ">"
    LESS_THAN = "<"

    GREATER_THAN_OR_EQUAL = ">="
    LESS_THAN_OR_EQUAL = "<="

    AND = "&"
    OR = "|"


class UnaryOperator(str, Enum):

    NOT = "~"
    NEGATE = "-"


# ==================================================
# TRUSTED SPARK FUNCTION VOCABULARY
# ==================================================


ALLOWED_SPARK_FUNCTIONS = frozenset({

    # Basic

    "coalesce",

    # String

    "concat_ws",
    "split",
    "upper",
    "lower",
    "initcap",
    "trim",
    "ltrim",
    "rtrim",
    "replace",
    "substring",
    "lpad",
    "rpad",
    "length",
    "regexp_extract",
    "regexp_replace",
    "reverse",

    # Date and time

    "to_date",
    "to_timestamp",
    "try_to_timestamp",
    "date_format",
    "year",
    "month",
    "dayofmonth",
    "date_add",
    "date_sub",
    "datediff",
    "current_date",
    "current_timestamp",

    # Numerical

    "try_divide",
    "try_add",
    "try_subtract",
    "try_multiply",
    "try_mod",
    "try_element_at",
    "round",
    "abs",
    "ceil",
    "floor",
    "pow",
    "sqrt",
    "least",
    "greatest",

    # Conditional and logical

    "contains",
    "startswith",
    "endswith",
    "rlike",
    "isnull",
    "isnotnull",
    "isnan",

    # Array

    "get",
    "size",
    "array_size",
    "concat",
    "array_distinct",
    "array_join",
    "array_sort",
    "sort_array",
    "flatten",
    "array_contains",

    # Structural

    "element_at",
    "from_json",
    "to_json",
    "map_keys",
    "map_values",
    "map_from_arrays",

})


ALLOWED_COLUMN_METHODS = frozenset({

    "contains",
    "startswith",
    "endswith",
    "rlike",
    "isin",
    "between",
    "isNull",
    "isNotNull",
    "eqNullSafe",

})


# ==================================================
# IMMUTABLE VALUE UTILITIES
# ==================================================


def freeze_value(value: Any) -> Any:
    """
    Convert supported literal and native argument
    values into recursively immutable structures.

    Arbitrary Python objects and executable values
    are not permitted.
    """

    if value is None:
        return None

    if type(value) in (
        bool,
        int,
        str,
    ):
        return value

    if type(value) is float:

        if not math.isfinite(value):

            raise expression_error(
                "Non-finite floating-point values "
                "are not supported."
            )

        return value

    if isinstance(value, Decimal):

        if not value.is_finite():

            raise expression_error(
                "Non-finite decimal values "
                "are not supported."
            )

        return value

    if isinstance(value, (list, tuple)):

        return tuple(
            freeze_value(item)
            for item in value
        )

    if isinstance(value, Mapping):

        result = {}

        for key, item in value.items():

            if not isinstance(key, str):

                raise expression_error(
                    "Object and map literal keys "
                    "must be strings."
                )

            result[key] = freeze_value(item)

        return MappingProxyType(result)

    raise expression_error(
        "Unsupported expression value type: "
        f"{type(value).__name__}."
    )


def thaw_value(value: Any) -> Any:
    """
    Convert immutable expression values into
    JSON-compatible diagnostic values.

    Decimal values are represented as strings
    to preserve precision.
    """

    if isinstance(value, Decimal):
        return str(value)

    if isinstance(value, Mapping):

        return {
            key: thaw_value(item)
            for key, item in value.items()
        }

    if isinstance(value, tuple):

        return [
            thaw_value(item)
            for item in value
        ]

    return value


# ==================================================
# LOGICAL TYPE UTILITIES
# ==================================================


EXECUTABLE_TYPE_NAMES = frozenset({

    "string",
    "integer",
    "long",
    "float",
    "double",
    "decimal",
    "boolean",
    "date",
    "timestamp",
    "array",
    "object",
    "map",
    "null",

})


NUMERIC_TYPE_NAMES = frozenset({

    "integer",
    "long",
    "float",
    "double",
    "decimal",

})


def validate_expression_type(
    data_type: LogicalType,
) -> None:
    """
    Validate that an expression has a structurally
    executable LogicalType.

    Registry-level compatibility remains the
    responsibility of the existing TypeSystem.
    """

    if not isinstance(data_type, LogicalType):

        raise expression_error(
            "Expression data type must be "
            "a LogicalType instance."
        )

    if data_type.name not in EXECUTABLE_TYPE_NAMES:

        raise expression_error(
            "Unsupported expression data type: "
            f"{data_type.name}."
        )

    if data_type.name == "decimal":

        precision = data_type.precision
        scale = data_type.scale

        if (
            type(precision) is not int
            or type(scale) is not int
            or not 1 <= precision <= 38
            or not 0 <= scale <= precision
        ):

            raise expression_error(
                "Invalid decimal expression type."
            )

    elif data_type.name == "array":

        if data_type.element_type is None:

            raise expression_error(
                "Array expression type requires "
                "an element type."
            )

        validate_expression_type(
            data_type.element_type
        )

    elif data_type.name == "object":

        names = set()

        for field in data_type.fields:

            if field.name in names:

                raise expression_error(
                    "Duplicate object field: "
                    f"{field.name}."
                )

            names.add(field.name)

            validate_expression_type(
                field.data_type
            )

    elif data_type.name == "map":

        if (
            data_type.key_type is None
            or data_type.value_type is None
        ):

            raise expression_error(
                "Map expression type requires "
                "key and value types."
            )

        if (
            data_type.key_type.name != "string"
            or data_type.key_type.nullable
        ):

            raise expression_error(
                "Map expression keys must be "
                "non-nullable strings."
            )

        validate_expression_type(
            data_type.key_type
        )

        validate_expression_type(
            data_type.value_type
        )


def logical_type_to_dict(
    data_type: LogicalType,
) -> dict[str, Any]:
    """
    Serialize a LogicalType for expression
    diagnostics without losing nested type
    information.
    """

    result = {
        "type": data_type.name,
        "nullable": data_type.nullable,
    }

    if data_type.name == "decimal":

        result["precision"] = (
            data_type.precision
        )

        result["scale"] = (
            data_type.scale
        )

    elif data_type.name == "array":

        result["element_type"] = (
            logical_type_to_dict(
                data_type.element_type
            )
        )

    elif data_type.name == "object":

        result["fields"] = [
            {
                "name": field.name,

                "required": field.required,

                "data_type": logical_type_to_dict(
                    field.data_type
                ),
            }
            for field in data_type.fields
        ]

    elif data_type.name == "map":

        result["key_type"] = (
            logical_type_to_dict(
                data_type.key_type
            )
        )

        result["value_type"] = (
            logical_type_to_dict(
                data_type.value_type
            )
        )

    return result


def same_type_shape(
    left: LogicalType,
    right: LogicalType,
) -> bool:
    """
    Compare logical type structures while ignoring
    nullability and field requiredness.

    This does not perform widening or casting.
    """

    if left.name != right.name:
        return False

    if left.name == "decimal":

        return (
            left.precision == right.precision
            and left.scale == right.scale
        )

    if left.name == "array":

        return (
            left.element_type is not None
            and right.element_type is not None
            and same_type_shape(
                left.element_type,
                right.element_type,
            )
        )

    if left.name == "object":

        if len(left.fields) != len(right.fields):
            return False

        return all(
            left_field.name == right_field.name
            and same_type_shape(
                left_field.data_type,
                right_field.data_type,
            )
            for left_field, right_field in zip(
                left.fields,
                right.fields,
            )
        )

    if left.name == "map":

        return (
            left.key_type is not None
            and right.key_type is not None
            and left.value_type is not None
            and right.value_type is not None
            and same_type_shape(
                left.key_type,
                right.key_type,
            )
            and same_type_shape(
                left.value_type,
                right.value_type,
            )
        )

    return True


# ==================================================
# BASE EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class Expression:
    """
    Base class for typed symbolic Spark expressions.

    Expression objects contain no executable Python
    code and no live Spark Column objects.
    """

    data_type: LogicalType

    def __post_init__(self) -> None:

        if type(self) is Expression:

            raise expression_error(
                "The base Expression class "
                "cannot be instantiated directly."
            )

        validate_expression_type(
            self.data_type
        )

    @property
    def kind(self) -> ExpressionKind:

        raise NotImplementedError

    @property
    def children(self) -> tuple[Expression, ...]:

        return ()

    def to_dict(self) -> dict[str, Any]:

        return expression_to_dict(self)


def require_expression(
    value: Any,
    *,
    label: str = "Value",
) -> None:

    if not isinstance(value, Expression):

        raise expression_error(
            f"{label} must be an Expression."
        )


def require_non_empty_string(
    value: Any,
    *,
    label: str,
) -> None:

    if (
        not isinstance(value, str)
        or not value
    ):

        raise expression_error(
            f"{label} must be a non-empty string."
        )


# ==================================================
# NATIVE FUNCTION ARGUMENT
# ==================================================


@dataclass(frozen=True)
class NativeArgument:
    """
    Represents a native Python argument passed to
    a Spark function rather than a Spark Column.

    Examples:

        substring(column, 1, 10)

        split(column, ",", -1)

        concat_ws(" ", column1, column2)
    """

    value: Any

    def __post_init__(self) -> None:

        object.__setattr__(
            self,
            "value",
            freeze_value(self.value),
        )

    def to_dict(self) -> dict[str, Any]:

        return {
            "kind": "native_argument",
            "value": thaw_value(self.value),
        }


# ==================================================
# SCHEMA FUNCTION ARGUMENT
# ==================================================


@dataclass(frozen=True)
class SchemaArgument:
    """
    Represents a Spark schema argument derived
    from an existing LogicalType.

    The script generator will convert it into
    the appropriate Spark DataType.

    This is required for operations such as
    from_json.
    """

    data_type: LogicalType

    def __post_init__(self) -> None:

        validate_expression_type(
            self.data_type
        )

        if self.data_type.name not in {
            "object",
            "array",
            "map",
        }:

            raise expression_error(
                "Schema arguments require "
                "an object, array or map type."
            )

    def to_dict(self) -> dict[str, Any]:

        return {
            "kind": "schema_argument",

            "data_type": logical_type_to_dict(
                self.data_type
            ),
        }


FunctionArgument = (
    Expression
    | NativeArgument
    | SchemaArgument
)


# ==================================================
# COLUMN EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class ColumnExpression(Expression):
    """
    Reference to a source field.

    Paths remain structured rather than being
    represented as executable Spark code.
    """

    path: tuple[str, ...]

    def __post_init__(self) -> None:

        super().__post_init__()

        if not isinstance(
            self.path,
            (list, tuple),
        ):

            raise expression_error(
                "Column path must be a sequence "
                "of field names."
            )

        path = tuple(self.path)

        if not path:

            raise expression_error(
                "Column path cannot be empty."
            )

        for segment in path:

            if not isinstance(segment, str):

                raise expression_error(
                    "Column path segments "
                    "must be strings."
                )

        object.__setattr__(
            self,
            "path",
            path,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.COLUMN

    @property
    def pointer(self) -> str:

        return path_to_pointer(
            self.path
        )

    @property
    def spark_path(self) -> str:

        return quote_spark_path(
            self.path
        )


# ==================================================
# LITERAL EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class LiteralExpression(Expression):
    """
    Typed literal value.

    Complex values are retained as immutable
    data structures.

    The renderer must construct complex Spark
    literals recursively rather than assuming
    F.lit supports every Python value.
    """

    value: Any

    def __post_init__(self) -> None:

        super().__post_init__()

        frozen = freeze_value(
            self.value
        )

        validate_literal_value(
            frozen,
            self.data_type,
        )

        object.__setattr__(
            self,
            "value",
            frozen,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.LITERAL


def validate_literal_value(
    value: Any,
    data_type: LogicalType,
) -> None:
    """
    Perform structural literal validation.

    Full literal compatibility and conversion
    rules remain owned by Stage 1.
    """

    if value is None:

        if (
            data_type.name != "null"
            and not data_type.nullable
        ):

            raise expression_error(
                "Null literal requires "
                "a nullable logical type."
            )

        return

    name = data_type.name

    if name == "null":

        raise expression_error(
            "A null logical type cannot contain "
            "a non-null literal."
        )

    if name == "string":

        valid = isinstance(value, str)

    elif name == "boolean":

        valid = type(value) is bool

    elif name == "integer":

        valid = (
            type(value) is int
            and -(2 ** 31) <= value < 2 ** 31
        )

    elif name == "long":

        valid = (
            type(value) is int
            and -(2 ** 63) <= value < 2 ** 63
        )

    elif name in {"float", "double"}:

        valid = type(value) in {
            int,
            float,
        }

    elif name == "decimal":

        valid = (
            type(value) in {int, float}
            or isinstance(value, Decimal)
        )

        if valid:

            decimal_value = Decimal(
                str(value)
            )

            digits = decimal_value.as_tuple().digits
            exponent = decimal_value.as_tuple().exponent

            fractional_digits = max(
                -exponent,
                0,
            )

            integer_digits = max(
                len(digits) + exponent,
                0,
            )

            if decimal_value == 0:

                integer_digits = 0

            valid = (
                fractional_digits <= data_type.scale
                and integer_digits <= (
                    data_type.precision
                    - data_type.scale
                )
            )

    elif name in {"date", "timestamp"}:

        raise expression_error(
            "Temporal literals require explicit "
            "parsing or casting from a string."
        )

    elif name == "array":

        valid = isinstance(value, tuple)

        if valid:

            for item in value:

                validate_literal_value(
                    item,
                    data_type.element_type,
                )

    elif name == "object":

        valid = isinstance(value, Mapping)

        if valid:

            declared_fields = {
                field.name: field
                for field in data_type.fields
            }

            for key in value:

                if key not in declared_fields:

                    raise expression_error(
                        "Unexpected object literal "
                        f"field: {key}."
                    )

            for field in data_type.fields:

                if field.name not in value:

                    if field.required:

                        raise expression_error(
                            "Missing required object "
                            f"literal field: {field.name}."
                        )

                    continue

                validate_literal_value(
                    value[field.name],
                    field.data_type,
                )

    elif name == "map":

        valid = isinstance(value, Mapping)

        if valid:

            for item in value.values():

                validate_literal_value(
                    item,
                    data_type.value_type,
                )

    else:

        valid = False

    if not valid:

        raise expression_error(
            "Literal value is incompatible with "
            f"logical type {data_type.describe()}."
        )


# ==================================================
# NODE REFERENCE EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class NodeReferenceExpression(Expression):
    """
    Symbolic reference to a previously compiled
    transformation node.

    The expression compiler owns resolution of
    these references.

    This allows shared intermediate expressions
    to remain represented as a graph.
    """

    node_id: str

    def __post_init__(self) -> None:

        super().__post_init__()

        require_non_empty_string(
            self.node_id,
            label="Referenced node ID",
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.NODE_REFERENCE


# ==================================================
# FUNCTION EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class FunctionExpression(Expression):
    """
    Represents either:

        F.function_name(arguments...)

    or:

        receiver.method_name(arguments...)

    Only explicitly allowlisted functions and
    methods are permitted.
    """

    function: str

    arguments: tuple[FunctionArgument, ...] = ()

    keyword_arguments: tuple[
        tuple[str, FunctionArgument],
        ...
    ] = ()

    receiver: Expression | None = None

    def __post_init__(self) -> None:

        super().__post_init__()

        if self.receiver is None:

            if self.function not in (
                ALLOWED_SPARK_FUNCTIONS
            ):

                raise expression_error(
                    "Unsupported Spark function: "
                    f"{self.function}."
                )

        else:

            require_expression(
                self.receiver,
                label="Function receiver",
            )

            if self.function not in (
                ALLOWED_COLUMN_METHODS
            ):

                raise expression_error(
                    "Unsupported Spark Column method: "
                    f"{self.function}."
                )

        arguments = tuple(
            self.arguments
        )

        for argument in arguments:

            self._validate_argument(
                argument
            )

        keyword_arguments = []

        seen_names = set()

        for name, argument in self.keyword_arguments:

            if (
                not isinstance(name, str)
                or not name.isidentifier()
                or name.startswith("_")
            ):

                raise expression_error(
                    "Invalid function keyword "
                    "argument name."
                )

            if name in seen_names:

                raise expression_error(
                    "Duplicate function keyword "
                    f"argument: {name}."
                )

            seen_names.add(name)

            self._validate_argument(
                argument
            )

            keyword_arguments.append(
                (name, argument)
            )

        object.__setattr__(
            self,
            "arguments",
            arguments,
        )

        object.__setattr__(
            self,
            "keyword_arguments",
            tuple(keyword_arguments),
        )

    @staticmethod
    def _validate_argument(
        argument: FunctionArgument,
    ) -> None:

        if not isinstance(
            argument,
            (
                Expression,
                NativeArgument,
                SchemaArgument,
            ),
        ):

            raise expression_error(
                "Function arguments must be "
                "expressions, native arguments "
                "or schema arguments."
            )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.FUNCTION

    @property
    def children(self) -> tuple[Expression, ...]:

        result = []

        if self.receiver is not None:

            result.append(
                self.receiver
            )

        result.extend(
            argument
            for argument in self.arguments
            if isinstance(
                argument,
                Expression,
            )
        )

        result.extend(
            argument
            for _, argument in self.keyword_arguments
            if isinstance(
                argument,
                Expression,
            )
        )

        return tuple(result)


# ==================================================
# CAST EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class CastExpression(Expression):
    """
    Explicit logical type conversion.

    STRICT:
        Invalid conversion must fail.

    SAFE:
        Invalid conversion returns null.

    Rendering of safe casts must remain compatible
    with the Spark 3.5 baseline.
    """

    value: Expression

    mode: CastMode = CastMode.STRICT

    def __post_init__(self) -> None:

        super().__post_init__()

        require_expression(
            self.value,
            label="Cast operand",
        )

        try:

            mode = CastMode(
                self.mode
            )

        except (ValueError, TypeError) as error:

            raise expression_error(
                f"Unsupported cast mode: {self.mode}."
            ) from error

        if (
            mode == CastMode.SAFE
            and not self.data_type.nullable
        ):

            raise expression_error(
                "Safe cast output type "
                "must be nullable."
            )

        object.__setattr__(
            self,
            "mode",
            mode,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.CAST

    @property
    def children(self) -> tuple[Expression, ...]:

        return (
            self.value,
        )


# ==================================================
# BINARY EXPRESSION
# ==================================================


ARITHMETIC_OPERATORS = frozenset({

    BinaryOperator.ADD,
    BinaryOperator.SUBTRACT,
    BinaryOperator.MULTIPLY,
    BinaryOperator.DIVIDE,
    BinaryOperator.MODULO,

})


COMPARISON_OPERATORS = frozenset({

    BinaryOperator.EQUAL,
    BinaryOperator.NOT_EQUAL,
    BinaryOperator.GREATER_THAN,
    BinaryOperator.LESS_THAN,
    BinaryOperator.GREATER_THAN_OR_EQUAL,
    BinaryOperator.LESS_THAN_OR_EQUAL,

})


BOOLEAN_OPERATORS = frozenset({

    BinaryOperator.AND,
    BinaryOperator.OR,

})


@dataclass(frozen=True, kw_only=True)
class BinaryExpression(Expression):
    """
    Typed arithmetic, comparison or Boolean
    operation involving two expressions.
    """

    operator: BinaryOperator

    left: Expression

    right: Expression

    def __post_init__(self) -> None:

        super().__post_init__()

        require_expression(
            self.left,
            label="Left operand",
        )

        require_expression(
            self.right,
            label="Right operand",
        )

        try:

            operator = BinaryOperator(
                self.operator
            )

        except (ValueError, TypeError) as error:

            raise expression_error(
                "Unsupported binary operator: "
                f"{self.operator}."
            ) from error

        if operator in ARITHMETIC_OPERATORS:

            for operand in (
                self.left,
                self.right,
            ):

                if operand.data_type.name not in (
                    NUMERIC_TYPE_NAMES
                ):

                    raise expression_error(
                        "Arithmetic operands "
                        "must be numeric."
                    )

            if self.data_type.name not in (
                NUMERIC_TYPE_NAMES
            ):

                raise expression_error(
                    "Arithmetic output "
                    "must be numeric."
                )

        elif operator in BOOLEAN_OPERATORS:

            if (
                self.left.data_type.name != "boolean"
                or self.right.data_type.name != "boolean"
                or self.data_type.name != "boolean"
            ):

                raise expression_error(
                    "Boolean operators require "
                    "Boolean operands and output."
                )

        elif operator in COMPARISON_OPERATORS:

            if self.data_type.name != "boolean":

                raise expression_error(
                    "Comparison output "
                    "must be Boolean."
                )

        object.__setattr__(
            self,
            "operator",
            operator,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.BINARY

    @property
    def children(self) -> tuple[Expression, ...]:

        return (
            self.left,
            self.right,
        )


# ==================================================
# UNARY EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class UnaryExpression(Expression):

    operator: UnaryOperator

    value: Expression

    def __post_init__(self) -> None:

        super().__post_init__()

        require_expression(
            self.value,
            label="Unary operand",
        )

        try:

            operator = UnaryOperator(
                self.operator
            )

        except (ValueError, TypeError) as error:

            raise expression_error(
                "Unsupported unary operator: "
                f"{self.operator}."
            ) from error

        if operator == UnaryOperator.NOT:

            if (
                self.value.data_type.name != "boolean"
                or self.data_type.name != "boolean"
            ):

                raise expression_error(
                    "NOT requires a Boolean "
                    "operand and output."
                )

        elif operator == UnaryOperator.NEGATE:

            if (
                self.value.data_type.name
                not in NUMERIC_TYPE_NAMES

                or self.data_type.name
                not in NUMERIC_TYPE_NAMES
            ):

                raise expression_error(
                    "Negation requires a numeric "
                    "operand and output."
                )

        object.__setattr__(
            self,
            "operator",
            operator,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.UNARY

    @property
    def children(self) -> tuple[Expression, ...]:

        return (
            self.value,
        )


# ==================================================
# CONDITIONAL BRANCH
# ==================================================


@dataclass(frozen=True)
class ConditionalBranch:

    condition: Expression

    value: Expression

    def __post_init__(self) -> None:

        require_expression(
            self.condition,
            label="Branch condition",
        )

        require_expression(
            self.value,
            label="Branch value",
        )

        if self.condition.data_type.name != "boolean":

            raise expression_error(
                "Conditional branch condition "
                "must be Boolean."
            )

    def to_dict(self) -> dict[str, Any]:

        return {
            "condition": self.condition.to_dict(),
            "value": self.value.to_dict(),
        }


# ==================================================
# CONDITIONAL EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class ConditionalExpression(Expression):
    """
    Ordered conditional branches followed by
    an explicit fallback expression.

    Supports if-else, value mapping and
    operation-specific runtime guards.
    """

    branches: tuple[ConditionalBranch, ...]

    otherwise: Expression

    def __post_init__(self) -> None:

        super().__post_init__()

        branches = tuple(
            self.branches
        )

        if not branches:

            raise expression_error(
                "Conditional expression requires "
                "at least one branch."
            )

        for branch in branches:

            if not isinstance(
                branch,
                ConditionalBranch,
            ):

                raise expression_error(
                    "Invalid conditional branch."
                )

            self._validate_result(
                branch.value
            )

        require_expression(
            self.otherwise,
            label="Conditional fallback",
        )

        self._validate_result(
            self.otherwise
        )

        object.__setattr__(
            self,
            "branches",
            branches,
        )

    def _validate_result(
        self,
        expression: Expression,
    ) -> None:

        if isinstance(
            expression,
            FailureExpression,
        ):

            return

        if expression.data_type.name == "null":

            if not self.data_type.nullable:

                raise expression_error(
                    "Null conditional result "
                    "requires nullable output."
                )

            return

        if not same_type_shape(
            expression.data_type,
            self.data_type,
        ):

            raise expression_error(
                "Conditional result type does "
                "not match the output type. "
                "Apply explicit coercion first."
            )

        if (
            expression.data_type.nullable
            and not self.data_type.nullable
        ):

            raise expression_error(
                "Nullable conditional result "
                "requires nullable output."
            )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.CONDITIONAL

    @property
    def children(self) -> tuple[Expression, ...]:

        result = []

        for branch in self.branches:

            result.extend(
                (
                    branch.condition,
                    branch.value,
                )
            )

        result.append(
            self.otherwise
        )

        return tuple(result)


# ==================================================
# NESTED FIELD EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class FieldExpression(Expression):
    """
    Extract a named field from an object expression.

    Multiple FieldExpressions can be chained for
    nested object traversal.
    """

    value: Expression

    field_name: str

    def __post_init__(self) -> None:

        super().__post_init__()

        require_expression(
            self.value,
            label="Field extraction operand",
        )

        if not isinstance(
            self.field_name,
            str,
        ):

            raise expression_error(
                "Field name must be a string."
            )

        if self.value.data_type.name != "object":

            raise expression_error(
                "Field extraction requires "
                "an object expression."
            )

        field = next(
            (
                field
                for field in self.value.data_type.fields
                if field.name == self.field_name
            ),
            None,
        )

        if field is None:

            raise expression_error(
                "Unknown object field: "
                f"{self.field_name}."
            )

        if not same_type_shape(
            field.data_type,
            self.data_type,
        ):

            raise expression_error(
                "Extracted field type does not "
                "match the declared output type."
            )

        effective_nullable = (
            self.value.data_type.nullable
            or field.data_type.nullable
            or not field.required
        )

        if (
            effective_nullable
            and not self.data_type.nullable
        ):

            raise expression_error(
                "Nullable field extraction "
                "requires nullable output."
            )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.FIELD

    @property
    def children(self) -> tuple[Expression, ...]:

        return (
            self.value,
        )


# ==================================================
# ARRAY EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class ArrayExpression(Expression):
    """
    Construct an array from typed expressions.

    Elements must already have been coerced to
    the declared common element type.
    """

    elements: tuple[Expression, ...]

    def __post_init__(self) -> None:

        super().__post_init__()

        if self.data_type.name != "array":

            raise expression_error(
                "ArrayExpression requires "
                "an array logical type."
            )

        elements = tuple(
            self.elements
        )

        element_type = (
            self.data_type.element_type
        )

        for element in elements:

            require_expression(
                element,
                label="Array element",
            )

            if element.data_type.name == "null":

                if not element_type.nullable:

                    raise expression_error(
                        "Null array element requires "
                        "a nullable element type."
                    )

                continue

            if not same_type_shape(
                element.data_type,
                element_type,
            ):

                raise expression_error(
                    "Array element type mismatch. "
                    "Apply explicit coercion first."
                )

            if (
                element.data_type.nullable
                and not element_type.nullable
            ):

                raise expression_error(
                    "Nullable array element requires "
                    "a nullable element type."
                )

        object.__setattr__(
            self,
            "elements",
            elements,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.ARRAY

    @property
    def children(self) -> tuple[Expression, ...]:

        return self.elements


# ==================================================
# NAMED STRUCT FIELD
# ==================================================


@dataclass(frozen=True)
class NamedExpression:

    name: str

    value: Expression

    def __post_init__(self) -> None:

        if not isinstance(
            self.name,
            str,
        ):

            raise expression_error(
                "Struct field name "
                "must be a string."
            )

        require_expression(
            self.value,
            label="Struct field value",
        )

    def to_dict(self) -> dict[str, Any]:

        return {
            "name": self.name,
            "value": self.value.to_dict(),
        }


# ==================================================
# STRUCT EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class StructExpression(Expression):
    """
    Construct a typed object from named expressions.

    Field order is retained for deterministic
    target construction.
    """

    fields: tuple[NamedExpression, ...]

    def __post_init__(self) -> None:

        super().__post_init__()

        if self.data_type.name != "object":

            raise expression_error(
                "StructExpression requires "
                "an object logical type."
            )

        struct_fields = tuple(
            self.fields
        )

        seen_names = set()

        for field in struct_fields:

            if not isinstance(
                field,
                NamedExpression,
            ):

                raise expression_error(
                    "Struct fields must be "
                    "NamedExpression instances."
                )

            if field.name in seen_names:

                raise expression_error(
                    "Duplicate struct field: "
                    f"{field.name}."
                )

            seen_names.add(
                field.name
            )

        actual_names = tuple(
            field.name
            for field in struct_fields
        )

        expected_names = tuple(
            field.name
            for field in self.data_type.fields
        )

        if actual_names != expected_names:

            raise expression_error(
                "Struct fields do not match "
                "the declared object type "
                "and field order."
            )

        for actual, expected in zip(
            struct_fields,
            self.data_type.fields,
        ):

            actual_type = actual.value.data_type
            expected_type = expected.data_type

            if actual_type.name == "null":

                if not expected_type.nullable:

                    raise expression_error(
                        "Null struct field requires "
                        "a nullable field type."
                    )

                continue

            if not same_type_shape(
                actual_type,
                expected_type,
            ):

                raise expression_error(
                    "Struct field type mismatch: "
                    f"{actual.name}."
                )

            if (
                actual_type.nullable
                and not expected_type.nullable
            ):

                raise expression_error(
                    "Nullable struct field requires "
                    "a nullable field type: "
                    f"{actual.name}."
                )

        object.__setattr__(
            self,
            "fields",
            struct_fields,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.STRUCT

    @property
    def children(self) -> tuple[Expression, ...]:

        return tuple(
            field.value
            for field in self.fields
        )


# ==================================================
# MAP ENTRY
# ==================================================


@dataclass(frozen=True)
class MapEntry:

    key: Expression

    value: Expression

    def __post_init__(self) -> None:

        require_expression(
            self.key,
            label="Map key",
        )

        require_expression(
            self.value,
            label="Map value",
        )

        if self.key.data_type.name != "string":

            raise expression_error(
                "Map key expressions "
                "must be strings."
            )

    def to_dict(self) -> dict[str, Any]:

        return {
            "key": self.key.to_dict(),
            "value": self.value.to_dict(),
        }


# ==================================================
# MAP EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class MapExpression(Expression):
    """
    Construct a typed map from key-value expressions.

    Dynamic key nullability and uniqueness must
    be enforced through runtime obligations.
    """

    entries: tuple[MapEntry, ...]

    def __post_init__(self) -> None:

        super().__post_init__()

        if self.data_type.name != "map":

            raise expression_error(
                "MapExpression requires "
                "a map logical type."
            )

        entries = tuple(
            self.entries
        )

        value_type = (
            self.data_type.value_type
        )

        literal_keys = set()

        for entry in entries:

            if not isinstance(
                entry,
                MapEntry,
            ):

                raise expression_error(
                    "Map entries must be "
                    "MapEntry instances."
                )

            if isinstance(
                entry.key,
                LiteralExpression,
            ):

                key = entry.key.value

                if key is None:

                    raise expression_error(
                        "Map literal keys "
                        "cannot be null."
                    )

                if key in literal_keys:

                    raise expression_error(
                        "Duplicate literal map key: "
                        f"{key}."
                    )

                literal_keys.add(key)

            actual_type = (
                entry.value.data_type
            )

            if actual_type.name == "null":

                if not value_type.nullable:

                    raise expression_error(
                        "Null map value requires "
                        "a nullable value type."
                    )

                continue

            if not same_type_shape(
                actual_type,
                value_type,
            ):

                raise expression_error(
                    "Map value type mismatch. "
                    "Apply explicit coercion first."
                )

            if (
                actual_type.nullable
                and not value_type.nullable
            ):

                raise expression_error(
                    "Nullable map value requires "
                    "a nullable value type."
                )

        object.__setattr__(
            self,
            "entries",
            entries,
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.MAP

    @property
    def children(self) -> tuple[Expression, ...]:

        result = []

        for entry in self.entries:

            result.extend(
                (
                    entry.key,
                    entry.value,
                )
            )

        return tuple(result)


# ==================================================
# ALIAS EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class AliasExpression(Expression):
    """
    Assign a field name to an expression.

    Primarily consumed by the target builder
    and script generator.
    """

    value: Expression

    name: str

    def __post_init__(self) -> None:

        super().__post_init__()

        require_expression(
            self.value,
            label="Alias operand",
        )

        if not isinstance(
            self.name,
            str,
        ):

            raise expression_error(
                "Alias name must be a string."
            )

        if self.value.data_type != self.data_type:

            raise expression_error(
                "An alias cannot change "
                "the logical type of an expression."
            )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.ALIAS

    @property
    def children(self) -> tuple[Expression, ...]:

        return (
            self.value,
        )


# ==================================================
# FAILURE EXPRESSION
# ==================================================


@dataclass(frozen=True, kw_only=True)
class FailureExpression(Expression):
    """
    Symbolic runtime failure.

    The script generator will lower this into
    a trusted Spark failure expression such as
    raise_error, with the required result type.

    This allows conditional failure guards
    without embedding executable code in the IR.
    """

    message: str

    def __post_init__(self) -> None:

        super().__post_init__()

        require_non_empty_string(
            self.message,
            label="Runtime failure message",
        )

    @property
    def kind(self) -> ExpressionKind:

        return ExpressionKind.FAILURE


# ==================================================
# EXPRESSION SERIALIZATION
# ==================================================


def serialize_expression_value(
    value: Any,
) -> Any:

    if isinstance(value, Expression):

        return expression_to_dict(
            value
        )

    if isinstance(
        value,
        (
            NativeArgument,
            SchemaArgument,
            ConditionalBranch,
            NamedExpression,
            MapEntry,
        ),
    ):

        return value.to_dict()

    if isinstance(value, LogicalType):

        return logical_type_to_dict(
            value
        )

    if isinstance(value, Enum):

        return value.value

    if isinstance(value, Mapping):

        return {
            key: serialize_expression_value(item)
            for key, item in value.items()
        }

    if isinstance(value, (tuple, list)):

        return [
            serialize_expression_value(item)
            for item in value
        ]

    if isinstance(value, Decimal):

        return str(value)

    return value


def expression_to_dict(
    expression: Expression,
) -> dict[str, Any]:
    """
    Produce a deterministic diagnostic representation
    of an expression tree.

    This representation is not executable code.
    """

    require_expression(
        expression
    )

    result = {
        "kind": expression.kind.value,

        "data_type": logical_type_to_dict(
            expression.data_type
        ),
    }

    for field in fields(expression):

        if field.name == "data_type":
            continue

        result[field.name] = (
            serialize_expression_value(
                getattr(
                    expression,
                    field.name,
                )
            )
        )

    return result


# ==================================================
# EXPRESSION GRAPH TRAVERSAL
# ==================================================


def walk_expression(
    expression: Expression,
    *,
    unique: bool = False,
) -> tuple[Expression, ...]:
    """
    Traverse an expression tree in deterministic
    depth-first pre-order.

    When unique=True, shared expression objects
    are visited only once by object identity.

    Node references remain symbolic leaves.
    """

    require_expression(
        expression
    )

    result = []

    visited = set()

    stack = [
        expression,
    ]

    while stack:

        current = stack.pop()

        if unique:

            identity = id(current)

            if identity in visited:
                continue

            visited.add(identity)

        result.append(
            current
        )

        stack.extend(
            reversed(
                current.children
            )
        )

    return tuple(result)


def get_node_references(
    expression: Expression,
) -> tuple[str, ...]:
    """
    Return unique referenced node IDs in their
    first-occurrence order.
    """

    references = []

    seen = set()

    for current in walk_expression(
        expression,
        unique=True,
    ):

        if isinstance(
            current,
            NodeReferenceExpression,
        ):

            if current.node_id not in seen:

                references.append(
                    current.node_id
                )

                seen.add(
                    current.node_id
                )

    return tuple(references)


def get_source_paths(
    expression: Expression,
) -> tuple[tuple[str, ...], ...]:
    """
    Return unique source column paths in their
    first-occurrence order.

    Does not expand symbolic node references.
    """

    paths = []

    seen = set()

    for current in walk_expression(
        expression,
        unique=True,
    ):

        if isinstance(
            current,
            ColumnExpression,
        ):

            if current.path not in seen:

                paths.append(
                    current.path
                )

                seen.add(
                    current.path
                )

    return tuple(paths)


def get_expression_depth(
    expression: Expression,
) -> int:
    """
    Return maximum expression tree depth.

    A leaf expression has depth 1.

    Symbolic node references are not expanded.
    """

    require_expression(
        expression
    )

    maximum = 0

    stack = [
        (expression, 1),
    ]

    while stack:

        current, depth = stack.pop()

        maximum = max(
            maximum,
            depth,
        )

        stack.extend(
            (
                child,
                depth + 1,
            )
            for child in current.children
        )

    return maximum


def get_expression_count(
    expression: Expression,
    *,
    unique: bool = False,
) -> int:

    return len(
        walk_expression(
            expression,
            unique=unique,
        )
    )


# ==================================================
# EXPRESSION CONSTRUCTION UTILITIES
# ==================================================


def column(
    path: tuple[str, ...],
    data_type: LogicalType,
) -> ColumnExpression:

    return ColumnExpression(
        path=path,
        data_type=data_type,
    )


def literal(
    value: Any,
    data_type: LogicalType,
) -> LiteralExpression:

    return LiteralExpression(
        value=value,
        data_type=data_type,
    )


def native(
    value: Any,
) -> NativeArgument:

    return NativeArgument(
        value=value,
    )


def schema_argument(
    data_type: LogicalType,
) -> SchemaArgument:

    return SchemaArgument(
        data_type=data_type,
    )


def node_reference(
    node_id: str,
    data_type: LogicalType,
) -> NodeReferenceExpression:

    return NodeReferenceExpression(
        node_id=node_id,
        data_type=data_type,
    )


def function(
    name: str,
    *arguments: FunctionArgument,
    data_type: LogicalType,
    keyword_arguments: Mapping[
        str,
        FunctionArgument,
    ] | None = None,
) -> FunctionExpression:

    return FunctionExpression(
        function=name,

        arguments=arguments,

        keyword_arguments=tuple(
            (
                keyword_arguments
                or {}
            ).items()
        ),

        data_type=data_type,
    )


def column_method(
    receiver: Expression,
    name: str,
    *arguments: FunctionArgument,
    data_type: LogicalType,
) -> FunctionExpression:

    return FunctionExpression(
        function=name,
        receiver=receiver,
        arguments=arguments,
        data_type=data_type,
    )


def cast(
    value: Expression,
    data_type: LogicalType,
    *,
    mode: CastMode = CastMode.STRICT,
) -> CastExpression:

    return CastExpression(
        value=value,
        data_type=data_type,
        mode=mode,
    )


def binary(
    operator: BinaryOperator,
    left: Expression,
    right: Expression,
    data_type: LogicalType,
) -> BinaryExpression:

    return BinaryExpression(
        operator=operator,
        left=left,
        right=right,
        data_type=data_type,
    )


def unary(
    operator: UnaryOperator,
    value: Expression,
    data_type: LogicalType,
) -> UnaryExpression:

    return UnaryExpression(
        operator=operator,
        value=value,
        data_type=data_type,
    )


def conditional(
    condition: Expression,
    true_value: Expression,
    false_value: Expression,
    data_type: LogicalType,
) -> ConditionalExpression:

    return ConditionalExpression(
        branches=(
            ConditionalBranch(
                condition=condition,
                value=true_value,
            ),
        ),

        otherwise=false_value,

        data_type=data_type,
    )


def alias(
    value: Expression,
    name: str,
) -> AliasExpression:

    return AliasExpression(
        value=value,
        name=name,
        data_type=value.data_type,
    )


def failure(
    message: str,
    data_type: LogicalType,
) -> FailureExpression:

    return FailureExpression(
        message=message,
        data_type=data_type,
    )


# ==================================================
# RECORD-LEVEL FAILURE REPRESENTATION
# ==================================================


class FailureStage(str, Enum):
    SOURCE = "SOURCE"
    TRANSFORMATION = "TRANSFORMATION"
    TARGET = "TARGET"


def _require_non_throwing_ir(expression: Expression) -> None:
    """Reject explicit failure nodes; native operation safety is audited separately."""
    require_expression(expression)
    if any(isinstance(item, FailureExpression)
           for item in walk_expression(expression, unique=True)):
        raise expression_error("Safe expressions cannot contain FailureExpression.")


@dataclass(frozen=True, kw_only=True)
class FailurePredicate:
    """TRUE rejects the record; FALSE or NULL does not indicate failure."""

    code: str
    message: str
    predicate: Expression
    stage: FailureStage = FailureStage.TRANSFORMATION
    node_id: str | None = None
    operation: str | None = None
    field_pointer: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_string(self.code, label="Failure code")
        require_non_empty_string(self.message, label="Failure message")
        require_expression(self.predicate, label="Failure predicate")
        if self.predicate.data_type.name != "boolean":
            raise expression_error("Failure predicate must have a boolean logical type.")
        if not isinstance(self.stage, FailureStage):
            raise expression_error("Invalid failure stage.")
        for name in ("node_id", "operation", "field_pointer"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_string(value, label=name)
        _require_non_throwing_ir(self.predicate)

    @property
    def node_references(self) -> tuple[str, ...]:
        return get_node_references(self.predicate)

    @property
    def source_paths(self) -> tuple[tuple[str, ...], ...]:
        return get_source_paths(self.predicate)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "stage": self.stage.value,
            "node_id": self.node_id,
            "operation": self.operation,
            "field_pointer": self.field_pointer,
            "predicate": expression_to_dict(self.predicate),
        }


@dataclass(frozen=True, kw_only=True)
class SafeExpressionResult:
    """Value and failure predicates, lowered independently by the renderer.

    The container does not prove that native Spark operations are safe.
    The logical type describes the value; rejection predicates are separate.
    """

    value: Expression
    failures: tuple[FailurePredicate, ...] = ()

    def __post_init__(self) -> None:
        _require_non_throwing_ir(self.value)
        if not isinstance(self.failures, (tuple, list)):
            raise expression_error("Failures must be a sequence of FailurePredicate instances.")
        failures = tuple(self.failures)
        if any(not isinstance(item, FailurePredicate) for item in failures):
            raise expression_error("Failures must contain FailurePredicate instances.")
        object.__setattr__(self, "failures", failures)

    @property
    def data_type(self) -> LogicalType:
        return self.value.data_type

    @property
    def failure_count(self) -> int:
        return len(self.failures)

    @property
    def has_failures(self) -> bool:
        return bool(self.failures)

    @property
    def node_references(self) -> tuple[str, ...]:
        references = list(get_node_references(self.value))
        for item in self.failures:
            references.extend(item.node_references)
        return tuple(dict.fromkeys(references))

    @property
    def source_paths(self) -> tuple[tuple[str, ...], ...]:
        paths = list(get_source_paths(self.value))
        for item in self.failures:
            paths.extend(item.source_paths)
        return tuple(dict.fromkeys(paths))

    def to_dict(self) -> dict[str, Any]:
        return {
            "value": expression_to_dict(self.value),
            "failure_count": self.failure_count,
            "failures": [item.to_dict() for item in self.failures],
        }


def failure_predicate(
    predicate: Expression,
    *,
    code: str,
    message: str,
    stage: FailureStage = FailureStage.TRANSFORMATION,
    node_id: str | None = None,
    operation: str | None = None,
    field_pointer: str | None = None,
) -> FailurePredicate:
    return FailurePredicate(
        predicate=predicate,
        code=code,
        message=message,
        stage=stage,
        node_id=node_id,
        operation=operation,
        field_pointer=field_pointer,
    )


def safe_result(
    value: Expression,
    *,
    failures: tuple[FailurePredicate, ...] = (),
) -> SafeExpressionResult:
    return SafeExpressionResult(value=value, failures=failures)
