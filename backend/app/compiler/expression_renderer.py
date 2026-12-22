
from __future__ import annotations

import math

from decimal import Decimal
from types import MappingProxyType
from typing import Any, Mapping

from app.compiler.context import CompilationError
from app.compiler.type_system import LogicalType
from app.compiler import expressions as ir


EXPRESSION_RENDERER_STAGE = "expression_rendering"


def renderer_error(message: str) -> CompilationError:
    return CompilationError(
        message,
        stage=EXPRESSION_RENDERER_STAGE,
    )


# ==================================================
# SQL IDENTIFIER AND LITERAL ENCODING
# ==================================================


def quote_identifier(name: str) -> str:
    """
    Quote a single Spark SQL identifier.

    Dots inside a field name remain literal dots.
    Embedded backticks are escaped.
    """

    if not isinstance(name, str):
        raise renderer_error(
            "SQL identifier must be a string."
        )

    return "`" + name.replace("`", "``") + "`"


def quote_path(path: tuple[str, ...]) -> str:
    if not path:
        raise renderer_error(
            "SQL column path cannot be empty."
        )

    return ".".join(
        quote_identifier(segment)
        for segment in path
    )


def sql_string(value: str) -> str:
    """
    Encode a string as a safe Spark SQL expression.

    Ordinary printable strings remain readable.
    Strings containing SQL-sensitive characters,
    backslashes or Unicode are UTF-8 hex encoded.
    """

    if not isinstance(value, str):
        raise renderer_error(
            "SQL string literal must be a string."
        )

    safe = all(
        32 <= ord(character) <= 126
        and character not in {"'", "\\", "$"}
        for character in value
    )

    if safe:
        return "'" + value + "'"

    try:
        encoded = value.encode("utf-8").hex()

    except UnicodeEncodeError as error:
        raise renderer_error(
            "Unable to encode SQL string literal."
        ) from error

    return (
        f"decode(unhex('{encoded}'), 'UTF-8')"
    )


# ==================================================
# SPARK SQL TYPE RENDERING
# ==================================================


PRIMITIVE_SQL_TYPES = MappingProxyType({
    "string": "STRING",
    "integer": "INT",
    "long": "BIGINT",
    "float": "FLOAT",
    "double": "DOUBLE",
    "boolean": "BOOLEAN",
    "date": "DATE",
    "timestamp": "TIMESTAMP",
    "null": "VOID",
})


def render_sql_type(data_type: LogicalType) -> str:
    """
    Convert a logical type into Spark SQL DDL.

    Nullability is intentionally handled separately
    through schema metadata and runtime obligations.
    """

    ir.validate_expression_type(data_type)

    name = data_type.name

    if name in PRIMITIVE_SQL_TYPES:
        return PRIMITIVE_SQL_TYPES[name]

    if name == "decimal":
        return (
            f"DECIMAL("
            f"{data_type.precision}, "
            f"{data_type.scale})"
        )

    if name == "array":
        element = render_sql_type(
            data_type.element_type
        )

        return f"ARRAY<{element}>"

    if name == "map":
        key = render_sql_type(data_type.key_type)
        value = render_sql_type(data_type.value_type)

        return f"MAP<{key}, {value}>"

    if name == "object":
        fields = ", ".join(
            f"{quote_identifier(field.name)}: "
            f"{render_sql_type(field.data_type)}"
            for field in data_type.fields
        )

        return f"STRUCT<{fields}>"

    raise renderer_error(
        f"Unsupported Spark SQL type: {name}."
    )


# ==================================================
# NATIVE FUNCTION ARGUMENTS
# ==================================================


def render_native_value(value: Any) -> str:
    """
    Render a trusted, validated native argument.

    No arbitrary SQL fragments are accepted.
    """

    if value is None:
        return "NULL"

    if type(value) is bool:
        return "TRUE" if value else "FALSE"

    if type(value) is int:
        return str(value)

    if type(value) is float:
        if not math.isfinite(value):
            raise renderer_error(
                "Non-finite native numeric argument."
            )

        return repr(value)

    if isinstance(value, Decimal):
        if not value.is_finite():
            raise renderer_error(
                "Non-finite native decimal argument."
            )

        return format(value, "f")

    if isinstance(value, str):
        return sql_string(value)

    if isinstance(value, (tuple, list)):
        arguments = ", ".join(
            render_native_value(item)
            for item in value
        )

        return f"array({arguments})"

    if isinstance(value, Mapping):
        arguments = []

        for key, item in value.items():
            arguments.append(sql_string(key))
            arguments.append(
                render_native_value(item)
            )

        return "map(" + ", ".join(arguments) + ")"

    raise renderer_error(
        "Unsupported native argument type: "
        f"{type(value).__name__}."
    )


# ==================================================
# TYPED LITERAL RENDERING
# ==================================================


def render_typed_literal(
    value: Any,
    data_type: LogicalType,
) -> str:
    """
    Render a literal with an explicit Spark type.

    Supports scalar, decimal, array, struct, map
    and typed null literals.
    """

    ir.validate_expression_type(data_type)

    if value is None:
        if data_type.name == "null":
            return "NULL"

        return (
            "CAST(NULL AS "
            f"{render_sql_type(data_type)})"
        )

    name = data_type.name

    if name == "string":
        return sql_string(value)

    if name == "boolean":
        return "TRUE" if value else "FALSE"

    if name in {
        "integer",
        "long",
        "float",
        "double",
        "decimal",
    }:
        if type(value) is float:
            if not math.isfinite(value):
                raise renderer_error(
                    "Non-finite numeric literal."
                )

        if isinstance(value, Decimal):
            if not value.is_finite():
                raise renderer_error(
                    "Non-finite decimal literal."
                )

            number = format(value, "f")

        else:
            number = str(value)

        # String-based numeric casts avoid premature
        # SQL inference of integer/decimal precision.
        return (
            f"CAST({sql_string(number)} AS "
            f"{render_sql_type(data_type)})"
        )

    if name == "array":
        elements = ", ".join(
            render_typed_literal(
                item,
                data_type.element_type,
            )
            for item in value
        )

        return (
            f"CAST(array({elements}) AS "
            f"{render_sql_type(data_type)})"
        )

    if name == "object":
        arguments = []

        for field in data_type.fields:
            arguments.append(
                sql_string(field.name)
            )

            arguments.append(
                render_typed_literal(
                    value.get(field.name),
                    field.data_type,
                )
            )

        return (
            f"named_struct("
            f"{', '.join(arguments)})"
        )

    if name == "map":
        arguments = []

        for key, item in value.items():
            arguments.append(
                render_typed_literal(
                    key,
                    data_type.key_type,
                )
            )

            arguments.append(
                render_typed_literal(
                    item,
                    data_type.value_type,
                )
            )

        return (
            f"CAST(map({', '.join(arguments)}) AS "
            f"{render_sql_type(data_type)})"
        )

    if name in {"date", "timestamp"}:
        raise renderer_error(
            "Temporal literals require explicit "
            "parsing or casting."
        )

    raise renderer_error(
        f"Unsupported literal type: {name}."
    )


# ==================================================
# OPERATOR MAPPINGS
# ==================================================


BINARY_SQL_OPERATORS = MappingProxyType({

    ir.BinaryOperator.ADD: "+",
    ir.BinaryOperator.SUBTRACT: "-",
    ir.BinaryOperator.MULTIPLY: "*",
    ir.BinaryOperator.DIVIDE: "/",
    ir.BinaryOperator.MODULO: "%",

    ir.BinaryOperator.EQUAL: "=",
    ir.BinaryOperator.NOT_EQUAL: "<>",
    ir.BinaryOperator.GREATER_THAN: ">",
    ir.BinaryOperator.LESS_THAN: "<",
    ir.BinaryOperator.GREATER_THAN_OR_EQUAL: ">=",
    ir.BinaryOperator.LESS_THAN_OR_EQUAL: "<=",

    ir.BinaryOperator.AND: "AND",
    ir.BinaryOperator.OR: "OR",

})


UNARY_SQL_OPERATORS = MappingProxyType({
    ir.UnaryOperator.NOT: "NOT",
    ir.UnaryOperator.NEGATE: "-",
})


# ==================================================
# SPARK EXPRESSION RENDERER
# ==================================================


class ExpressionRenderer:
    """
    Render typed expression IR into executable
    PySpark Column expression source code.

    The renderer itself does not import PySpark.

    node_columns maps symbolic transformation node
    IDs to temporary DataFrame column names.
    """

    def __init__(
        self,
        node_columns: Mapping[str, str] | None = None,
    ) -> None:

        if node_columns is None:
            node_columns = {}

        if not isinstance(node_columns, Mapping):
            raise renderer_error(
                "Node column assignments must "
                "be a mapping."
            )

        normalized = {}

        for node_id, column_name in node_columns.items():
            if (
                not isinstance(node_id, str)
                or not node_id
            ):
                raise renderer_error(
                    "Invalid transformation node ID."
                )

            if (
                not isinstance(column_name, str)
                or not column_name
            ):
                raise renderer_error(
                    "Invalid temporary column name."
                )

            normalized[node_id] = column_name

        if len(normalized.values()) != len(
            set(normalized.values())
        ):
            raise renderer_error(
                "Duplicate temporary column assignments."
            )

        self.node_columns = MappingProxyType(
            normalized
        )

    # ==============================================
    # PUBLIC RENDERING METHODS
    # ==============================================

    def render(
        self,
        expression: ir.Expression,
    ) -> str:
        """
        Return executable Python source that produces
        a PySpark Column.
        """

        if isinstance(expression, ir.AliasExpression):
            value = self.render(expression.value)

            return (
                f"{value}.alias({expression.name!r})"
            )

        sql = self.render_sql(expression)

        # repr produces a safe Python string literal.
        return f"F.expr({sql!r})"

    def render_failure_predicate_sql(
        self,
        failure: ir.FailurePredicate,
    ) -> str:
        """Render a rejection condition as a non-null Boolean.

        TRUE means reject. SQL UNKNOWN does not establish a failure;
        handlers must explicitly test missing values when required.
        """
        if not isinstance(failure, ir.FailurePredicate):
            raise renderer_error("Expected a FailurePredicate.")

        predicate = self.render_sql(failure.predicate)
        return f"COALESCE(({predicate}), FALSE)"

    def render_failure_predicate(
        self,
        failure: ir.FailurePredicate,
    ) -> str:
        sql = self.render_failure_predicate_sql(failure)
        return f"F.expr({sql!r})"

    def render_failure_detail_sql(
        self,
        failure: ir.FailurePredicate,
    ) -> str:
        """Return a structured error when the predicate is true, else NULL."""
        predicate = self.render_failure_predicate_sql(failure)
        metadata = (
            ("code", failure.code),
            ("message", failure.message),
            ("stage", failure.stage.value),
            ("node_id", failure.node_id),
            ("operation", failure.operation),
            ("field_pointer", failure.field_pointer),
        )
        arguments = []
        for name, value in metadata:
            arguments.append(sql_string(name))
            arguments.append(
                "CAST(NULL AS STRING)" if value is None else sql_string(value)
            )
        detail = "named_struct(" + ", ".join(arguments) + ")"
        return f"(CASE WHEN {predicate} THEN {detail} ELSE NULL END)"

    def render_failure_detail(self, failure: ir.FailurePredicate) -> str:
        sql = self.render_failure_detail_sql(failure)
        return f"F.expr({sql!r})"

    def render_safe_result(
        self,
        result: ir.SafeExpressionResult,
    ) -> tuple[str, tuple[str, ...]]:
        """Render the value and error columns separately, without executing them."""
        if not isinstance(result, ir.SafeExpressionResult):
            raise renderer_error("Expected a SafeExpressionResult.")
        return (
            self.render(result.value),
            tuple(self.render_failure_detail(f) for f in result.failures),
        )

    def render_many(
        self,
        expressions: tuple[ir.Expression, ...],
    ) -> tuple[str, ...]:

        return tuple(
            self.render(expression)
            for expression in expressions
        )

    def render_sql(
        self,
        expression: ir.Expression,
    ) -> str:
        """
        Return a native Spark SQL expression.
        """

        if not isinstance(expression, ir.Expression):
            raise renderer_error(
                "Expected an expression IR object."
            )

        if isinstance(expression, ir.ColumnExpression):
            return self._render_column(expression)

        if isinstance(expression, ir.LiteralExpression):
            return self._render_literal(expression)

        if isinstance(
            expression,
            ir.NodeReferenceExpression,
        ):
            return self._render_node_reference(
                expression
            )

        if isinstance(expression, ir.FunctionExpression):
            return self._render_function(expression)

        if isinstance(expression, ir.CastExpression):
            return self._render_cast(expression)

        if isinstance(expression, ir.BinaryExpression):
            return self._render_binary(expression)

        if isinstance(expression, ir.UnaryExpression):
            return self._render_unary(expression)

        if isinstance(
            expression,
            ir.ConditionalExpression,
        ):
            return self._render_conditional(expression)

        if isinstance(expression, ir.FieldExpression):
            return self._render_field(expression)

        if isinstance(expression, ir.ArrayExpression):
            return self._render_array(expression)

        if isinstance(expression, ir.StructExpression):
            return self._render_struct(expression)

        if isinstance(expression, ir.MapExpression):
            return self._render_map(expression)

        if isinstance(expression, ir.AliasExpression):
            return self._render_alias(expression)

        if isinstance(expression, ir.FailureExpression):
            return self._render_failure(expression)

        raise renderer_error(
            "Unsupported expression class: "
            f"{type(expression).__name__}."
        )

    # ==============================================
    # SOURCE, LITERAL AND NODE REFERENCES
    # ==============================================

    def _render_column(
        self,
        expression: ir.ColumnExpression,
    ) -> str:

        return quote_path(expression.path)

    def _render_literal(
        self,
        expression: ir.LiteralExpression,
    ) -> str:

        return render_typed_literal(
            expression.value,
            expression.data_type,
        )

    def _render_node_reference(
        self,
        expression: ir.NodeReferenceExpression,
    ) -> str:

        node_id = expression.node_id

        if node_id not in self.node_columns:
            raise renderer_error(
                f"No temporary column assigned "
                f"to node '{node_id}'."
            )

        return quote_identifier(
            self.node_columns[node_id]
        )

    # ==============================================
    # FUNCTION ARGUMENTS
    # ==============================================

    def _render_argument(
        self,
        argument: Any,
    ) -> str:

        if isinstance(argument, ir.Expression):
            return self.render_sql(argument)

        if isinstance(argument, ir.NativeArgument):
            return render_native_value(
                argument.value
            )

        if isinstance(argument, ir.SchemaArgument):
            ddl = render_sql_type(
                argument.data_type
            )

            return sql_string(ddl)

        raise renderer_error(
            "Unsupported function argument."
        )

    # ==============================================
    # NATIVE SPARK FUNCTIONS
    # ==============================================

    def _render_function(
        self,
        expression: ir.FunctionExpression,
    ) -> str:

        if expression.keyword_arguments:
            raise renderer_error(
                "Named function arguments are not "
                "supported by this rendering baseline."
            )

        if expression.receiver is not None:
            return self._render_column_method(
                expression
            )

        if expression.function not in (
            ir.ALLOWED_SPARK_FUNCTIONS
        ):
            raise renderer_error(
                "Unsupported Spark SQL function: "
                f"{expression.function}."
            )

        # Spark 3.5 does not provide try_mod. Use a guarded modulo
        # expression in the handler instead of emitting unsupported SQL.
        if expression.function == "try_mod":
            raise renderer_error(
                "try_mod is not supported by the Spark 3.5 baseline."
            )

        arguments = ", ".join(
            self._render_argument(argument)
            for argument in expression.arguments
        )

        return (
            f"{expression.function}({arguments})"
        )

    # ==============================================
    # COLUMN METHOD TRANSLATION
    # ==============================================

    def _render_column_method(
        self,
        expression: ir.FunctionExpression,
    ) -> str:

        method = expression.function

        if method not in ir.ALLOWED_COLUMN_METHODS:
            raise renderer_error(
                f"Unsupported Column method: {method}."
            )

        receiver = self.render_sql(
            expression.receiver
        )

        arguments = [
            self._render_argument(argument)
            for argument in expression.arguments
        ]

        if method in {
            "contains",
            "startswith",
            "endswith",
            "rlike",
        }:

            self._require_argument_count(
                method,
                arguments,
                1,
            )

            return (
                f"{method}("
                f"{receiver}, {arguments[0]})"
            )

        if method == "isNull":
            self._require_argument_count(
                method,
                arguments,
                0,
            )

            return f"({receiver} IS NULL)"

        if method == "isNotNull":
            self._require_argument_count(
                method,
                arguments,
                0,
            )

            return f"({receiver} IS NOT NULL)"

        if method == "eqNullSafe":
            self._require_argument_count(
                method,
                arguments,
                1,
            )

            return (
                f"({receiver} <=> {arguments[0]})"
            )

        if method == "between":
            self._require_argument_count(
                method,
                arguments,
                2,
            )

            return (
                f"({receiver} BETWEEN "
                f"{arguments[0]} AND {arguments[1]})"
            )

        if method == "isin":
            if not arguments:
                raise renderer_error(
                    "isin requires at least one value."
                )

            return (
                f"({receiver} IN "
                f"({', '.join(arguments)}))"
            )

        raise renderer_error(
            f"Unhandled Column method: {method}."
        )

    @staticmethod
    def _require_argument_count(
        name: str,
        arguments: list[str],
        expected: int,
    ) -> None:

        if len(arguments) != expected:
            raise renderer_error(
                f"{name} requires {expected} "
                "argument(s)."
            )

    # ==============================================
    # TYPE CASTS
    # ==============================================

    def _render_cast(
        self,
        expression: ir.CastExpression,
    ) -> str:

        value = self.render_sql(
            expression.value
        )

        target = render_sql_type(
            expression.data_type
        )

        if expression.mode == ir.CastMode.STRICT:
            return f"CAST({value} AS {target})"

        if expression.mode == ir.CastMode.SAFE:
            return f"TRY_CAST({value} AS {target})"

        raise renderer_error(
            "Unsupported cast mode."
        )

    # ==============================================
    # BINARY OPERATORS
    # ==============================================

    def _render_binary(
        self,
        expression: ir.BinaryExpression,
    ) -> str:

        operator = BINARY_SQL_OPERATORS.get(
            expression.operator
        )

        if operator is None:
            raise renderer_error(
                "Unsupported binary operator."
            )

        left = self.render_sql(expression.left)
        right = self.render_sql(expression.right)

        return f"({left} {operator} {right})"

    # ==============================================
    # UNARY OPERATORS
    # ==============================================

    def _render_unary(
        self,
        expression: ir.UnaryExpression,
    ) -> str:

        operator = UNARY_SQL_OPERATORS.get(
            expression.operator
        )

        if operator is None:
            raise renderer_error(
                "Unsupported unary operator."
            )

        value = self.render_sql(
            expression.value
        )

        return f"({operator} ({value}))"

    # ==============================================
    # CONDITIONAL EXPRESSIONS
    # ==============================================

    def _render_conditional(
        self,
        expression: ir.ConditionalExpression,
    ) -> str:

        parts = ["CASE"]

        for branch in expression.branches:
            condition = self.render_sql(
                branch.condition
            )

            value = self.render_sql(
                branch.value
            )

            parts.append(
                f"WHEN {condition} THEN {value}"
            )

        otherwise = self.render_sql(
            expression.otherwise
        )

        parts.append(f"ELSE {otherwise}")
        parts.append("END")

        return "(" + " ".join(parts) + ")"

    # ==============================================
    # NESTED FIELD EXTRACTION
    # ==============================================

    def _render_field(
        self,
        expression: ir.FieldExpression,
    ) -> str:

        value = self.render_sql(
            expression.value
        )

        field = quote_identifier(
            expression.field_name
        )

        return f"({value}).{field}"

    # ==============================================
    # ARRAY CONSTRUCTION
    # ==============================================

    def _render_array(
        self,
        expression: ir.ArrayExpression,
    ) -> str:

        elements = ", ".join(
            self.render_sql(element)
            for element in expression.elements
        )

        return (
            f"CAST(array({elements}) AS "
            f"{render_sql_type(expression.data_type)})"
        )

    # ==============================================
    # STRUCT CONSTRUCTION
    # ==============================================

    def _render_struct(
        self,
        expression: ir.StructExpression,
    ) -> str:

        arguments = []

        for field in expression.fields:
            arguments.append(
                sql_string(field.name)
            )

            arguments.append(
                self.render_sql(field.value)
            )

        return (
            f"named_struct("
            f"{', '.join(arguments)})"
        )

    # ==============================================
    # MAP CONSTRUCTION
    # ==============================================

    def _render_map(
        self,
        expression: ir.MapExpression,
    ) -> str:

        arguments = []

        for entry in expression.entries:
            arguments.append(
                self.render_sql(entry.key)
            )

            arguments.append(
                self.render_sql(entry.value)
            )

        return (
            f"CAST(map({', '.join(arguments)}) AS "
            f"{render_sql_type(expression.data_type)})"
        )

    # ==============================================
    # OUTPUT ALIASES
    # ==============================================

    def _render_alias(
        self,
        expression: ir.AliasExpression,
    ) -> str:

        value = self.render_sql(
            expression.value
        )

        name = quote_identifier(
            expression.name
        )

        return f"{value} AS {name}"

    # ==============================================
    # RUNTIME FAILURE EXPRESSION
    # ==============================================

    def _render_failure(
        self,
        expression: ir.FailureExpression,
    ) -> str:

        message = sql_string(
            expression.message
        )

        failure = f"raise_error({message})"

        if expression.data_type.name == "null":
            return failure

        dtype = render_sql_type(
            expression.data_type
        )

        return f"CAST({failure} AS {dtype})"


# ==================================================
# PUBLIC CONVENIENCE FUNCTIONS
# ==================================================


def render_expression(
    expression: ir.Expression,
    node_columns: Mapping[str, str] | None = None,
) -> str:

    renderer = ExpressionRenderer(
        node_columns
    )

    return renderer.render(expression)


def render_sql_expression(
    expression: ir.Expression,
    node_columns: Mapping[str, str] | None = None,
) -> str:

    renderer = ExpressionRenderer(
        node_columns
    )

    return renderer.render_sql(expression)
