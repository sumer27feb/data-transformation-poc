from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from app.compiler.context import CompilationError

from app.compiler.type_system import LogicalType

from app.compiler.target_builder import (
    TargetProjection,
)

from app.compiler.expression_renderer import (
    quote_identifier,
    quote_path,
    sql_string,
)

from app.compiler.schema_resolver import (
    pointer_to_path,
)


RUNTIME_VALIDATION_STAGE = "runtime_validation_rendering"


SUPPORTED_TRANSFORMATION_CHECKS = frozenset({
    "target_nullability",
    "finite_json_numbers",
    "non_null_unique_map_keys",
})


SUPPORTED_TARGET_CHECKS = frozenset({
    "target_non_null",
    "target_finite_number",
    "target_recursive_type",
    "target_string_constraints",
})


# ==================================================
# ERROR HANDLING
# ==================================================


def validation_error(
    message: str,
    *,
    node_id: str | None = None,
    field_pointer: str | None = None,
) -> CompilationError:

    return CompilationError(
        message,
        stage=RUNTIME_VALIDATION_STAGE,
        node_id=node_id,
        field_pointer=field_pointer,
    )


# ==================================================
# SQL BOOLEAN EXPRESSION HELPERS
# ==================================================


def sql_or(expressions: tuple[str, ...]) -> str:
    """
    Combine invalidity predicates.

    TRUE means at least one validation failed.
    """

    if not expressions:
        return "FALSE"

    if len(expressions) == 1:
        return expressions[0]

    return (
        "("
        + " OR ".join(
            f"({expression})"
            for expression in expressions
        )
        + ")"
    )


def sql_and(expressions: tuple[str, ...]) -> str:

    if not expressions:
        return "TRUE"

    if len(expressions) == 1:
        return expressions[0]

    return (
        "("
        + " AND ".join(
            f"({expression})"
            for expression in expressions
        )
        + ")"
    )


def non_null_predicate(value: str) -> str:
    """
    Return TRUE when a nonnullable value is null.
    """

    return f"({value} IS NULL)"


def finite_number_predicate(value: str) -> str:
    """
    Return TRUE for NaN or positive/negative infinity.

    NULL is not considered a finite-number violation.
    Nullability is checked independently.
    """

    return (
        f"(({value} IS NOT NULL) AND ("
        f"isnan({value}) OR "
        f"({value} = CAST('Infinity' AS DOUBLE)) OR "
        f"({value} = CAST('-Infinity' AS DOUBLE))"
        f"))"
    )


def guard_non_null(
    value: str,
    predicate: str,
) -> str:
    """
    Evaluate nested validation only when the
    containing value is non-null.
    """

    if predicate == "FALSE":
        return "FALSE"

    return (
        f"(CASE WHEN {value} IS NULL "
        f"THEN FALSE ELSE "
        f"coalesce(({predicate}), FALSE) END)"
    )


# ==================================================
# RECURSIVE TYPE VALIDATION
# ==================================================


class RecursiveStringConstraintValidator:
    """
    Render string-length invalidity predicates.

    Supports constraints on strings nested inside
    objects, arrays and maps.

    Null values are handled independently by the
    target nullability validator.
    """

    def __init__(self):

        self._counter = 0

    def _next_lambda(self) -> str:

        self._counter += 1

        return (
            f"__constraint_item_{self._counter:04d}"
        )

    def render(
        self,
        *,
        value: str,
        constraints: Mapping,
        data_type: LogicalType,
    ) -> str:

        self._counter = 0

        if not isinstance(value, str) or not value:

            raise validation_error(
                "Constraint SQL value must be "
                "a nonempty string."
            )

        if not isinstance(data_type, LogicalType):

            raise validation_error(
                "Constraint validation requires "
                "a logical type."
            )

        return self._render(
            value=value,
            constraints=constraints,
            data_type=data_type,
        )

    def _render(
        self,
        *,
        value: str,
        constraints: Mapping,
        data_type: LogicalType,
    ) -> str:

        if not isinstance(constraints, Mapping):

            raise validation_error(
                "String constraints must be a mapping."
            )

        supported = {
            "minLength",
            "maxLength",
            "properties",
            "items",
            "additionalProperties",
        }

        unsupported = set(constraints) - supported

        if unsupported:

            raise validation_error(
                "Unsupported string constraint keys: "
                + ", ".join(sorted(unsupported))
            )

        predicates = []

        # ------------------------------------------
        # SCALAR STRING CONSTRAINTS
        # ------------------------------------------

        for keyword, operator in (
            ("minLength", "<"),
            ("maxLength", ">"),
        ):

            if keyword not in constraints:
                continue

            limit = constraints[keyword]

            if type(limit) is not int or limit < 0:

                raise validation_error(
                    f"Invalid {keyword}: expected "
                    "a nonnegative integer."
                )

            if data_type.name == "null":
                continue

            if data_type.name in {
                "date",
                "timestamp",
            }:

                raise validation_error(
                    "String-length constraints on "
                    "temporal output require explicit "
                    "JSON serialization semantics."
                )

            # JSON Schema string-length constraints
            # apply only to string instances.

            if data_type.name != "string":
                continue

            predicates.append(
                f"(length({value}) "
                f"{operator} {limit})"
            )

        if (
            "minLength" in constraints
            and "maxLength" in constraints
            and constraints["minLength"]
                > constraints["maxLength"]
        ):

            raise validation_error(
                "minLength cannot exceed maxLength."
            )

        # ------------------------------------------
        # NESTED OBJECT PROPERTIES
        # ------------------------------------------

        properties = constraints.get("properties")

        if properties is not None:

            if not isinstance(properties, Mapping):

                raise validation_error(
                    "Constraint properties must "
                    "be a mapping."
                )

            if data_type.name == "object":

                actual_fields = {
                    field.name: field
                    for field in data_type.fields
                }

                for name, child in properties.items():

                    if name not in actual_fields:

                        # Physically omitted optional
                        # fields do not need validation.

                        continue

                    field = actual_fields[name]

                    child_value = (
                        f"({value})."
                        f"{quote_identifier(name)}"
                    )

                    predicate = self._render(
                        value=child_value,
                        constraints=child,
                        data_type=field.data_type,
                    )

                    if predicate != "FALSE":

                        predicates.append(
                            predicate
                        )

        # ------------------------------------------
        # ARRAY ELEMENT CONSTRAINTS
        # ------------------------------------------

        items = constraints.get("items")

        if (
            items is not None
            and data_type.name == "array"
        ):

            if data_type.element_type is None:

                raise validation_error(
                    "Array constraint validation "
                    "requires an element type."
                )

            variable = self._next_lambda()

            predicate = self._render(
                value=variable,
                constraints=items,
                data_type=data_type.element_type,
            )

            if predicate != "FALSE":

                predicates.append(
                    f"exists({value}, "
                    f"{variable} -> "
                    f"coalesce(({predicate}), FALSE))"
                )

        # ------------------------------------------
        # MAP VALUE CONSTRAINTS
        # ------------------------------------------

        additional = constraints.get(
            "additionalProperties"
        )

        if (
            additional is not None
            and data_type.name == "map"
        ):

            if data_type.value_type is None:

                raise validation_error(
                    "Map constraint validation "
                    "requires a value type."
                )

            variable = self._next_lambda()

            predicate = self._render(
                value=variable,
                constraints=additional,
                data_type=data_type.value_type,
            )

            if predicate != "FALSE":

                predicates.append(
                    f"exists(map_values({value}), "
                    f"{variable} -> "
                    f"coalesce(({predicate}), FALSE))"
                )

        # ------------------------------------------
        # NULL-SAFE INVALIDITY PREDICATE
        # ------------------------------------------

        predicate = sql_or(
            tuple(predicates)
        )

        return guard_non_null(
            value,
            predicate,
        )


class RecursiveTypeValidator:
    """
    Generate Spark SQL invalidity predicates for
    nested logical types.

    Supported containers:

        object
        array
        map

    The generated expressions use native Spark SQL
    higher-order functions.

    No Python UDFs are required.
    """

    def __init__(self) -> None:
        self._lambda_counter = 0

    def _next_lambda(self) -> str:

        self._lambda_counter += 1

        return (
            f"__validation_item_"
            f"{self._lambda_counter:04d}"
        )

    def render(
        self,
        value: str,
        data_type: LogicalType,
        *,
        include_container_nullability: bool = True,
        actual_type: LogicalType | None = None,
    ) -> str:
        """
        Render a predicate that evaluates to TRUE
        when a value violates its declared type.

        actual_type describes the physically projected
        expression type, including available struct
        fields.

        It is used to avoid accessing fields that were
        intentionally omitted from the projection.
        """

        if not isinstance(value, str) or not value:
            raise validation_error(
                "Validation expression must be "
                "a non-empty SQL expression."
            )

        if not isinstance(data_type, LogicalType):
            raise validation_error(
                "Expected a logical data type."
            )

        if actual_type is not None:
            if not isinstance(actual_type, LogicalType):
                raise validation_error(
                    "Invalid actual expression type."
                )

        self._lambda_counter = 0

        return self._render_type(
            value=value,
            declared=data_type,
            actual=actual_type,
            include_nullability=(
                include_container_nullability
            ),
        )

    def _render_type(
        self,
        *,
        value: str,
        declared: LogicalType,
        actual: LogicalType | None,
        include_nullability: bool = True,
    ) -> str:

        predicates = []

        if (
            include_nullability
            and not declared.nullable
        ):
            predicates.append(
                non_null_predicate(value)
            )

        name = declared.name

        if actual is not None:
            if actual.name == "null":
                return sql_or(tuple(predicates))

        if name in {"float", "double"}:

            predicates.append(
                finite_number_predicate(value)
            )

        elif name == "object":

            nested = self._render_object(
                value,
                declared,
                actual,
            )

            if nested != "FALSE":
                predicates.append(
                    guard_non_null(value, nested)
                )

        elif name == "array":

            nested = self._render_array(
                value,
                declared,
                actual,
            )

            if nested != "FALSE":
                predicates.append(
                    guard_non_null(value, nested)
                )

        elif name == "map":

            nested = self._render_map(
                value,
                declared,
                actual,
            )

            if nested != "FALSE":
                predicates.append(
                    guard_non_null(value, nested)
                )

        elif name == "null":

            predicates.append(
                f"({value} IS NOT NULL)"
            )

        elif name not in {
            "string",
            "integer",
            "long",
            "decimal",
            "boolean",
            "date",
            "timestamp",
        }:

            raise validation_error(
                f"Unsupported runtime validation "
                f"type: '{name}'."
            )

        return sql_or(tuple(predicates))

    # ==============================================
    # OBJECT VALIDATION
    # ==============================================

    def _render_object(
        self,
        value: str,
        declared: LogicalType,
        actual: LogicalType | None,
    ) -> str:

        if actual is not None:
            if actual.name != "object":
                raise validation_error(
                    "Expected an actual object type "
                    "for recursive object validation."
                )

            actual_fields = {
                field.name: field
                for field in actual.fields
            }

        else:
            actual_fields = {
                field.name: field
                for field in declared.fields
            }

        declared_names = {
            field.name
            for field in declared.fields
        }

        unexpected = (
            set(actual_fields) - declared_names
        )

        if unexpected:
            raise validation_error(
                "Unexpected projected object fields: "
                + ", ".join(sorted(unexpected))
            )

        predicates = []

        for field in declared.fields:

            actual_field = actual_fields.get(
                field.name
            )

            if actual_field is None:

                if field.required:
                    raise validation_error(
                        "Required object field "
                        f"'{field.name}' is missing "
                        "from the projected type."
                    )

                # An optional field that is physically
                # absent does not need validation.
                continue

            child_value = (
                f"({value})."
                f"{quote_identifier(field.name)}"
            )

            predicate = self._render_type(
                value=child_value,
                declared=field.data_type,
                actual=actual_field.data_type,
                include_nullability=True,
            )

            if predicate != "FALSE":
                predicates.append(predicate)

        return sql_or(tuple(predicates))

    # ==============================================
    # ARRAY VALIDATION
    # ==============================================

    def _render_array(
        self,
        value: str,
        declared: LogicalType,
        actual: LogicalType | None,
    ) -> str:

        if declared.element_type is None:
            raise validation_error(
                "Array element type is missing."
            )

        actual_element = None

        if actual is not None:

            if actual.name != "array":
                raise validation_error(
                    "Expected an actual array type."
                )

            actual_element = actual.element_type

        variable = self._next_lambda()

        element_predicate = self._render_type(
            value=variable,
            declared=declared.element_type,
            actual=actual_element,
            include_nullability=True,
        )

        if element_predicate == "FALSE":
            return "FALSE"

        return (
            f"exists({value}, "
            f"{variable} -> "
            f"coalesce(({element_predicate}), FALSE))"
        )

    # ==============================================
    # MAP VALIDATION
    # ==============================================

    def _render_map(
        self,
        value: str,
        declared: LogicalType,
        actual: LogicalType | None,
    ) -> str:

        if declared.value_type is None:
            raise validation_error(
                "Map value type is missing."
            )

        actual_value = None

        if actual is not None:

            if actual.name != "map":
                raise validation_error(
                    "Expected an actual map type."
                )

            actual_value = actual.value_type

        variable = self._next_lambda()

        value_predicate = self._render_type(
            value=variable,
            declared=declared.value_type,
            actual=actual_value,
            include_nullability=True,
        )

        if value_predicate == "FALSE":
            return "FALSE"

        return (
            f"exists(map_values({value}), "
            f"{variable} -> "
            f"coalesce(({value_predicate}), FALSE))"
        )


# ==================================================
# RENDERED VALIDATION CHECK
# ==================================================


@dataclass(frozen=True)
class RenderedValidationCheck:
    """
    A single executable validation obligation.

    predicate_sql evaluates to TRUE for invalid rows.
    """

    kind: str

    field_pointer: str

    predicate_sql: str

    message: str

    node_id: str | None = None

    def __post_init__(self) -> None:

        for name in (
            "kind",
            "field_pointer",
            "predicate_sql",
            "message",
        ):

            value = getattr(self, name)

            if (
                not isinstance(value, str)
                or not value.strip()
            ):
                raise validation_error(
                    f"Invalid validation check "
                    f"attribute: '{name}'."
                )

        if self.node_id is not None:
            if (
                not isinstance(self.node_id, str)
                or not self.node_id
            ):
                raise validation_error(
                    "Invalid validation node ID."
                )

    @property
    def path(self) -> tuple[str, ...]:

        return pointer_to_path(
            self.field_pointer
        )

    def render_predicate(self) -> str:
        """
        Generate a PySpark Column that identifies
        invalid rows.
        """

        sql = (
            f"coalesce("
            f"({self.predicate_sql}), FALSE)"
        )

        return f"F.expr({sql!r})"

    def render_failure_detail_sql(self, *, operation: str | None = None) -> str:
        """Return the shared rejection error struct, or NULL for a valid row."""
        metadata = (
            ("code", self.kind.upper()),
            ("message", self.message),
            ("stage", "TARGET"),
            ("node_id", self.node_id),
            ("operation", operation),
            ("field_pointer", self.field_pointer),
        )
        arguments = []
        for name, value in metadata:
            arguments.append(sql_string(name))
            arguments.append(
                "CAST(NULL AS STRING)" if value is None else sql_string(value)
            )
        detail = "named_struct(" + ", ".join(arguments) + ")"
        return (
            f"(CASE WHEN coalesce(({self.predicate_sql}), FALSE) "
            f"THEN {detail} ELSE NULL END)"
        )

    def render_failure_detail(self, *, operation: str | None = None) -> str:
        return f"F.expr({self.render_failure_detail_sql(operation=operation)!r})"

    def render_assertion_sql(self) -> str:
        """
        Generate a Boolean SQL expression that
        raises an exception for an invalid row.
        """

        message = sql_string(self.message)

        return (
            f"(CASE WHEN "
            f"coalesce(({self.predicate_sql}), FALSE) "
            f"THEN CAST(raise_error({message}) "
            f"AS BOOLEAN) "
            f"ELSE TRUE END)"
        )

    def render_assertion(self) -> str:

        return (
            f"F.expr("
            f"{self.render_assertion_sql()!r})"
        )

    def to_dict(self) -> dict:

        return {
            "kind": self.kind,
            "field_pointer": self.field_pointer,
            "path": list(self.path),
            "node_id": self.node_id,
            "predicate_sql": self.predicate_sql,
            "message": self.message,
        }


# ==================================================
# NATIVE SPARK ENFORCEMENT CONTRACT
# ==================================================


@dataclass(frozen=True)
class NativeValidationObligation:
    """
    A validation obligation enforced directly by
    Spark during expression evaluation.

    Example:

        map() rejects null keys and duplicate keys
        when the appropriate Spark configuration
        is enabled.
    """

    kind: str

    node_id: str

    operation: str

    required_settings: tuple[
        tuple[str, str], ...
    ] = ()

    def __post_init__(self) -> None:

        for name in (
            "kind",
            "node_id",
            "operation",
        ):

            value = getattr(self, name)

            if (
                not isinstance(value, str)
                or not value
            ):
                raise validation_error(
                    "Invalid native validation "
                    f"attribute: '{name}'."
                )

        if not isinstance(
            self.required_settings,
            tuple,
        ):
            raise validation_error(
                "Native validation settings "
                "must be a tuple."
            )

        seen = set()

        for item in self.required_settings:

            if (
                not isinstance(item, tuple)
                or len(item) != 2
            ):
                raise validation_error(
                    "Invalid Spark setting entry."
                )

            key, value = item

            if (
                not isinstance(key, str)
                or not key
                or not isinstance(value, str)
            ):
                raise validation_error(
                    "Invalid Spark setting."
                )

            if key in seen:
                raise validation_error(
                    f"Duplicate Spark setting: {key}."
                )

            seen.add(key)

    def to_dict(self) -> dict:

        return {
            "kind": self.kind,
            "node_id": self.node_id,
            "operation": self.operation,
            "required_settings": dict(
                self.required_settings
            ),
        }


# ==================================================
# RENDERED VALIDATION PLAN
# ==================================================


@dataclass(frozen=True)
class RenderedValidationPlan:
    """
    Complete runtime validation code-generation
    output consumed by Stage 4C.
    """

    checks: tuple[
        RenderedValidationCheck, ...
    ]

    native_obligations: tuple[
        NativeValidationObligation, ...
    ] = ()

    def __post_init__(self) -> None:

        if not isinstance(self.checks, tuple):
            raise validation_error(
                "Rendered checks must be a tuple."
            )

        if not isinstance(
            self.native_obligations,
            tuple,
        ):
            raise validation_error(
                "Native obligations must be a tuple."
            )

        seen_checks = set()

        for check in self.checks:

            if not isinstance(
                check,
                RenderedValidationCheck,
            ):
                raise validation_error(
                    "Invalid rendered validation check."
                )

            key = (
                check.kind,
                check.field_pointer,
            )

            if key in seen_checks:
                raise validation_error(
                    "Duplicate rendered validation "
                    f"check: {key}."
                )

            seen_checks.add(key)

        seen_native = set()

        for obligation in self.native_obligations:

            if not isinstance(
                obligation,
                NativeValidationObligation,
            ):
                raise validation_error(
                    "Invalid native validation "
                    "obligation."
                )

            key = (
                obligation.kind,
                obligation.node_id,
            )

            if key in seen_native:
                raise validation_error(
                    "Duplicate native validation "
                    f"obligation: {key}."
                )

            seen_native.add(key)

        # Validate setting consistency immediately.
        self.get_required_spark_settings()

    @property
    def check_count(self) -> int:

        return len(self.checks)

    @property
    def native_obligation_count(self) -> int:

        return len(self.native_obligations)

    @property
    def obligation_count(self) -> int:

        return (
            self.check_count
            + self.native_obligation_count
        )

    @property
    def has_explicit_checks(self) -> bool:

        return bool(self.checks)

    @property
    def has_native_obligations(self) -> bool:

        return bool(self.native_obligations)

    def get_checks(
        self,
        field_pointer: str | None = None,
    ) -> tuple[RenderedValidationCheck, ...]:

        if field_pointer is None:
            return self.checks

        return tuple(
            check
            for check in self.checks
            if check.field_pointer == field_pointer
        )

    def get_required_spark_settings(
        self,
    ) -> dict[str, str]:

        settings = {}

        for obligation in self.native_obligations:

            for key, value in (
                obligation.required_settings
            ):

                if (
                    key in settings
                    and settings[key] != value
                ):
                    raise validation_error(
                        "Conflicting Spark validation "
                        f"setting: '{key}'."
                    )

                settings[key] = value

        return settings

    def validate_spark_settings(
        self,
        settings: Mapping[str, str],
    ) -> None:

        for key, expected in (
            self.get_required_spark_settings().items()
        ):

            actual = settings.get(key)

            if actual != expected:
                raise validation_error(
                    f"Spark setting '{key}' must "
                    f"be '{expected}', "
                    f"received '{actual}'."
                )

    def render_invalidity_sql(self) -> str:
        """
        TRUE when any explicit check fails.
        """

        return sql_or(tuple(
            check.predicate_sql
            for check in self.checks
        ))

    def render_invalidity_expression(self) -> str:

        sql = (
            f"coalesce("
            f"({self.render_invalidity_sql()}), FALSE)"
        )

        return f"F.expr({sql!r})"

    def render_validity_sql(self) -> str:
        """Non-throwing Boolean: TRUE only when no explicit check fails."""
        return f"NOT coalesce(({self.render_invalidity_sql()}), FALSE)"

    def render_validity_expression(self) -> str:
        return f"F.expr({self.render_validity_sql()!r})"

    def render_failure_details_sql(
        self, *, node_operations: Mapping[str, str] | None = None,
    ) -> str:
        """Collect all target failures into a non-null array of error structs.

        Evaluate against the projected target columns, not the raw source.
        Native transformation obligations must be handled before projection.
        """
        operations = node_operations if node_operations is not None else {}
        if not self.checks:
            return (
                "CAST(array() AS ARRAY<STRUCT<code:STRING,message:STRING,"
                "stage:STRING,node_id:STRING,operation:STRING,field_pointer:STRING>>)"
            )
        details = ", ".join(
            check.render_failure_detail_sql(operation=operations.get(check.node_id))
            for check in self.checks
        )
        return f"filter(array({details}), __validation_error -> __validation_error IS NOT NULL)"

    def render_failure_details_expression(
        self, *, node_operations: Mapping[str, str] | None = None,
    ) -> str:
        sql = self.render_failure_details_sql(node_operations=node_operations)
        return f"F.expr({sql!r})"

    def validate_segregation_ready(self, compiled_plan) -> None:
        """Reject generation when a native map obligation lacks a failure guard.

        Presence of a predicate is necessary, not proof of safe map evaluation.
        The structural handler must also guard map construction itself.
        """
        for obligation in self.native_obligations:
            node = compiled_plan.get_node(obligation.node_id)
            if not any(
                failure.code == "NON_NULL_UNIQUE_MAP_KEYS"
                for failure in node.failures
            ):
                raise validation_error(
                    "Record segregation requires a guarded map construction "
                    "and NON_NULL_UNIQUE_MAP_KEYS failure predicate.",
                    node_id=obligation.node_id,
                )

    def render_assertion_sql(self) -> str:
        """
        Return TRUE for a valid row.

        Raise a descriptive exception for an
        invalid row.

        CASE branch order determines which failure
        is reported when several checks fail.
        """

        if not self.checks:
            return "TRUE"

        parts = ["CASE"]

        for check in self.checks:

            predicate = check.predicate_sql

            message = sql_string(check.message)

            parts.append(
                f"WHEN coalesce(({predicate}), FALSE) "
                f"THEN CAST(raise_error({message}) "
                f"AS BOOLEAN)"
            )

        parts.append("ELSE TRUE")
        parts.append("END")

        return "(" + " ".join(parts) + ")"

    def render_assertion_expression(self) -> str:

        return (
            f"F.expr("
            f"{self.render_assertion_sql()!r})"
        )

    def render_enforcement(
        self,
        dataframe_name: str = "target_df",
    ) -> str:
        """
        Generate a DataFrame filter containing
        the validation assertion.

        Valid rows are retained.

        Invalid rows raise an exception rather
        than being silently filtered out.

        Stage 4C must ensure that the resulting
        DataFrame is used by the output action.
        """

        if (
            not isinstance(dataframe_name, str)
            or not dataframe_name.isidentifier()
        ):
            raise validation_error(
                "Invalid DataFrame variable name."
            )

        import keyword

        if keyword.iskeyword(dataframe_name):
            raise validation_error(
                "DataFrame variable name cannot "
                "be a Python keyword."
            )

        if not self.has_explicit_checks:
            return ""

        assertion = (
            self.render_assertion_expression()
        )

        return (
            f"{dataframe_name} = "
            f"{dataframe_name}.filter("
            f"{assertion})"
        )

    def to_dict(self) -> dict:

        return {
            "check_count": self.check_count,

            "native_obligation_count": (
                self.native_obligation_count
            ),

            "obligation_count": (
                self.obligation_count
            ),

            "checks": [
                check.to_dict()
                for check in self.checks
            ],

            "native_obligations": [
                obligation.to_dict()
                for obligation in (
                    self.native_obligations
                )
            ],

            "required_spark_settings": (
                self.get_required_spark_settings()
            ),
        }


# ==================================================
# RUNTIME VALIDATION RENDERER
# ==================================================


class RuntimeValidationRenderer:
    """
    Translate Stage 1-3 runtime obligations into
    executable Spark SQL validation expressions.

    Target checks are rendered against the final
    projected DataFrame.

    Native obligations are enforced during
    transformation expression evaluation.
    """

    def render(
        self,
        projection: TargetProjection,
    ) -> RenderedValidationPlan:

        if not isinstance(
            projection,
            TargetProjection,
        ):
            raise validation_error(
                "Expected a TargetProjection."
            )

        checks = {}

        native_obligations = {}

        # Stage 3 contains the most complete
        # target validation contract.
        #
        # Process its checks first.

        for obligation in (
            projection.target_runtime_checks
        ):

            check = self._render_target_check(
                projection,
                obligation,
            )

            if check is not None:

                self._add_check(
                    checks,
                    check,
                )

        # Preserve Stage 1 and Stage 2 obligations.
        #
        # Equivalent target obligations are merged.

        for obligation in (
            projection.transformation_runtime_checks
        ):

            if obligation.kind not in (
                SUPPORTED_TRANSFORMATION_CHECKS
            ):

                raise validation_error(
                    "Unsupported transformation "
                    "runtime obligation: "
                    f"'{obligation.kind}'.",
                    node_id=obligation.node_id,
                    field_pointer=(
                        obligation.field_pointer
                    ),
                )

            if (
                obligation.kind
                == "non_null_unique_map_keys"
            ):

                native = (
                    self._render_native_map_check(
                        projection,
                        obligation,
                    )
                )

                key = (
                    native.kind,
                    native.node_id,
                )

                native_obligations[key] = native

            else:

                check = (
                    self._render_transformation_check(
                        projection,
                        obligation,
                    )
                )

                if check is not None:

                    self._add_check(
                        checks,
                        check,
                    )

        return RenderedValidationPlan(
            checks=tuple(checks.values()),
            native_obligations=tuple(
                native_obligations.values()
            ),
        )

    # ==============================================
    # CHECK DEDUPLICATION
    # ==============================================

    @staticmethod
    def _add_check(
        checks: dict,
        check: RenderedValidationCheck,
    ) -> None:

        key = (
            check.kind,
            check.field_pointer,
        )

        existing = checks.get(key)

        if existing is None:

            checks[key] = check

            return

        if (
            existing.predicate_sql
            != check.predicate_sql
        ):

            raise validation_error(
                "Conflicting validation predicates "
                f"for '{check.field_pointer}'.",
                node_id=check.node_id,
                field_pointer=check.field_pointer,
            )

    # ==============================================
    # TARGET FIELD RESOLUTION
    # ==============================================

    @staticmethod
    def _resolve_target_field(
        projection: TargetProjection,
        pointer: str,
        node_id: str | None = None,
    ):

        try:

            item = projection.get_field(pointer)

        except CompilationError as error:

            raise validation_error(
                f"Unknown validation target "
                f"field: '{pointer}'.",
                node_id=node_id,
                field_pointer=pointer,
            ) from error

        if node_id is not None:

            if item.node_id != node_id:

                raise validation_error(
                    "Runtime obligation references "
                    "an incorrect transformation node.",
                    node_id=node_id,
                    field_pointer=pointer,
                )

        return item

    # ==============================================
    # TARGET CHECK RENDERING
    # ==============================================

    def _render_target_check(
        self,
        projection: TargetProjection,
        obligation,
    ) -> RenderedValidationCheck | None:

        kind = obligation.kind

        pointer = obligation.field_pointer

        node_id = obligation.node_id

        if kind not in SUPPORTED_TARGET_CHECKS:

            raise validation_error(
                f"Unsupported target runtime "
                f"obligation: '{kind}'.",
                node_id=node_id,
                field_pointer=pointer,
            )

        item = self._resolve_target_field(
            projection,
            pointer,
            node_id,
        )

        value = quote_path(item.path)

        if kind == "target_non_null":

            predicate = non_null_predicate(
                value
            )

            message = (
                "Target validation failed: "
                f"nonnullable field '{pointer}' "
                "contains NULL."
            )

        elif kind == "target_finite_number":

            predicate = finite_number_predicate(
                value
            )

            message = (
                "Target validation failed: "
                f"field '{pointer}' contains "
                "NaN or infinity."
            )

        elif kind == "target_string_constraints":

            details = obligation.details

            if not isinstance(details, Mapping):

                raise validation_error(
                    "String constraint obligation "
                    "requires validation details.",
                    node_id=node_id,
                    field_pointer=pointer,
                )

            constraints = details.get(
                "constraints"
            )

            if not isinstance(constraints, Mapping):

                raise validation_error(
                    "String constraint obligation "
                    "requires a constraint mapping.",
                    node_id=node_id,
                    field_pointer=pointer,
                )

            validator = (
                RecursiveStringConstraintValidator()
            )

            predicate = validator.render(
                value=value,
                constraints=constraints,
                data_type=item.expression_type,
            )

            if predicate == "FALSE":
                return None

            message = (
                "Target validation failed: "
                f"field '{pointer}' violates "
                "string-length constraints."
            )

        elif kind == "target_recursive_type":

            validator = RecursiveTypeValidator()

            predicate = validator.render(
                value=value,
                data_type=obligation.data_type,
                actual_type=item.expression_type,
                include_container_nullability=False,
            )

            if predicate == "FALSE":
                return None

            message = (
                "Target validation failed: "
                f"field '{pointer}' contains "
                "an invalid nested value."
            )

        else:

            raise validation_error(
                f"Unhandled target check: '{kind}'."
            )

        return RenderedValidationCheck(
            kind=kind,
            field_pointer=pointer,
            predicate_sql=predicate,
            message=message,
            node_id=node_id,
        )

    # ==============================================
    # TRANSFORMATION CHECK RENDERING
    # ==============================================

    def _render_transformation_check(
        self,
        projection: TargetProjection,
        obligation,
    ) -> RenderedValidationCheck | None:

        pointer = obligation.field_pointer

        node_id = obligation.node_id

        if not pointer:

            raise validation_error(
                "Target-related runtime obligation "
                "is missing its target pointer.",
                node_id=node_id,
            )

        item = self._resolve_target_field(
            projection,
            pointer,
            node_id,
        )

        value = quote_path(item.path)

        if obligation.kind == "target_nullability":

            # Stage 1 may generate this obligation
            # because of nested nullability rather
            # than root nullability.

            if item.declared_type.name in {
                "object",
                "array",
                "map",
            }:

                validator = RecursiveTypeValidator()

                predicate = validator.render(
                    value=value,
                    data_type=item.declared_type,
                    actual_type=item.expression_type,
                    include_container_nullability=False,
                )

                if predicate == "FALSE":
                    return None

                return RenderedValidationCheck(
                    kind="target_recursive_type",

                    field_pointer=pointer,

                    predicate_sql=predicate,

                    message=(
                        "Target validation failed: "
                        f"field '{pointer}' contains "
                        "an invalid nested value."
                    ),

                    node_id=node_id,
                )

            if item.declared_type.nullable:
                return None

            return RenderedValidationCheck(
                kind="target_non_null",

                field_pointer=pointer,

                predicate_sql=non_null_predicate(
                    value
                ),

                message=(
                    "Target validation failed: "
                    f"nonnullable field '{pointer}' "
                    "contains NULL."
                ),

                node_id=node_id,
            )

        if obligation.kind == "finite_json_numbers":

            if item.declared_type.name in {"object", "array", "map"}:
                predicate = RecursiveTypeValidator().render(
                    value=value,
                    data_type=item.declared_type,
                    actual_type=item.expression_type,
                    include_container_nullability=False,
                )
                if predicate == "FALSE":
                    return None
                return RenderedValidationCheck(
                    kind="target_recursive_type",
                    field_pointer=pointer,
                    predicate_sql=predicate,
                    message=("Target validation failed: "
                             f"field '{pointer}' contains an invalid nested value."),
                    node_id=node_id,
                )

            if item.declared_type.name not in {
                "float",
                "double",
            }:

                raise validation_error(
                    "Finite-number validation "
                    "requires a floating-point target.",
                    node_id=node_id,
                    field_pointer=pointer,
                )

            return RenderedValidationCheck(
                kind="target_finite_number",

                field_pointer=pointer,

                predicate_sql=finite_number_predicate(
                    value
                ),

                message=(
                    "Target validation failed: "
                    f"field '{pointer}' contains "
                    "NaN or infinity."
                ),

                node_id=node_id,
            )

        raise validation_error(
            "Unhandled transformation check: "
            f"'{obligation.kind}'.",
            node_id=node_id,
            field_pointer=pointer,
        )

    # ==============================================
    # NATIVE MAP KEY VALIDATION
    # ==============================================

    def _render_native_map_check(
        self,
        projection: TargetProjection,
        obligation,
    ) -> NativeValidationObligation:

        try:

            node = projection.compiled_plan.get_node(
                obligation.node_id
            )

        except CompilationError as error:

            raise validation_error(
                "Map key validation references "
                "an unknown transformation node.",
                node_id=obligation.node_id,
            ) from error

        if node.operation != obligation.operation:

            raise validation_error(
                "Map key validation operation "
                "does not match its compiled node.",
                node_id=obligation.node_id,
            )

        if node.operation != "structural.map":

            raise validation_error(
                "Map key validation requires "
                "a structural.map operation.",
                node_id=obligation.node_id,
            )

        if node.output_type.name != "map":

            raise validation_error(
                "Map key validation requires "
                "a map output type.",
                node_id=obligation.node_id,
            )

        # Spark map construction rejects NULL keys.
        #
        # Duplicate keys are rejected when
        # spark.sql.mapKeyDedupPolicy = EXCEPTION.

        return NativeValidationObligation(
            kind="non_null_unique_map_keys",

            node_id=obligation.node_id,

            operation=obligation.operation,

            required_settings=(
                (
                    "spark.sql.mapKeyDedupPolicy",
                    "EXCEPTION",
                ),
            ),
        )


# ==================================================
# PUBLIC CONVENIENCE FUNCTIONS
# ==================================================


def render_runtime_validation(
    projection: TargetProjection,
) -> RenderedValidationPlan:

    return RuntimeValidationRenderer().render(
        projection
    )


def render_recursive_validation(
    value: str,
    data_type: LogicalType,
    *,
    include_container_nullability: bool = True,
    actual_type: LogicalType | None = None,
) -> str:

    return RecursiveTypeValidator().render(
        value=value,
        data_type=data_type,
        include_container_nullability=(
            include_container_nullability
        ),
        actual_type=actual_type,
    )
