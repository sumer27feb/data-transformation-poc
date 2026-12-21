
from __future__ import annotations

import math

from dataclasses import dataclass, replace
from typing import Any, Sequence

from app.compiler.context import CompilationError

from app.compiler.schema_resolver import (
    ResolvedField,
    SchemaResolver,
    get_declared_types,
    get_properties,
    get_required_fields,
    get_array_item_schema,
    get_dynamic_property_schema,
    allows_null,
)


# ==================================================
# INTERNAL TYPE REPRESENTATION
# ==================================================


@dataclass(frozen=True)
class FieldType:

    name: str
    data_type: LogicalType
    required: bool = True


@dataclass(frozen=True)
class LogicalType:
    """
    Internal logical type representation.

    This is not a persisted configuration model.
    """

    name: str

    nullable: bool = False

    precision: int | None = None
    scale: int | None = None

    element_type: LogicalType | None = None

    fields: tuple[FieldType, ...] = ()

    key_type: LogicalType | None = None
    value_type: LogicalType | None = None

    def with_nullable(
        self,
        nullable: bool,
    ) -> LogicalType:

        return replace(
            self,
            nullable=nullable or self.name == "null",
        )

    def get_field(
        self,
        name: str,
    ) -> FieldType:

        for field in self.fields:

            if field.name == name:
                return field

        raise CompilationError(
            f"Object field does not exist: {name!r}.",
            stage="type_resolution",
        )

    def describe(self) -> str:

        if self.name == "decimal":

            result = (
                f"decimal({self.precision},{self.scale})"
            )

        elif self.name == "array":

            element = (
                self.element_type.describe()
                if self.element_type
                else "unknown"
            )

            result = f"array<{element}>"

        elif self.name == "map":

            key = (
                self.key_type.describe()
                if self.key_type
                else "unknown"
            )

            value = (
                self.value_type.describe()
                if self.value_type
                else "unknown"
            )

            result = f"map<{key},{value}>"

        elif self.name == "object":

            fields = ", ".join(
                f"{field.name}:"
                f"{field.data_type.describe()}"
                for field in self.fields
            )

            result = f"object<{fields}>"

        else:

            result = self.name

        if self.nullable and self.name != "null":

            result += "?"

        return result


# ==================================================
# TYPE SYSTEM
# ==================================================


class TypeSystem:

    def __init__(
        self,
        registry: dict[str, Any],
    ) -> None:

        self.registry = registry

        self.logical_types = registry["logical_types"]
        self.type_groups = registry["type_groups"]

        self.schema_mapping = registry[
            "json_schema_mapping"
        ]

        self.compatibility_rules = registry[
            "compatibility_rules"
        ]

        self.cast_rules = registry["cast_rules"]

    def _error(
        self,
        message: str,
    ) -> CompilationError:

        return CompilationError(
            message,
            stage="type_resolution",
        )

    # --------------------------------------------------
    # Primitive types
    # --------------------------------------------------

    def primitive(
        self,
        name: str,
        *,
        nullable: bool = False,
    ) -> LogicalType:

        if name not in self.logical_types:

            raise self._error(
                f"Unknown logical type: {name!r}."
            )

        if name in (
            "decimal",
            "array",
            "object",
            "map",
        ):

            raise self._error(
                f"Type {name!r} requires parameters."
            )

        return LogicalType(
            name=name,
            nullable=nullable or name == "null",
        )

    def unknown(self) -> LogicalType:

        return LogicalType(
            name="unknown",
            nullable=True,
        )

    def decimal(
        self,
        precision: int,
        scale: int,
        *,
        nullable: bool = False,
    ) -> LogicalType:

        rules = self.logical_types[
            "decimal"
        ]["parameters"]

        maximum = rules["precision"]["maximum"]

        if (
            type(precision) is not int
            or type(scale) is not int
            or not 1 <= precision <= maximum
            or not 0 <= scale <= precision
        ):

            raise self._error(
                f"Invalid decimal precision/scale: "
                f"({precision}, {scale})."
            )

        return LogicalType(
            name="decimal",
            nullable=nullable,
            precision=precision,
            scale=scale,
        )

    def array(
        self,
        element_type: LogicalType,
        *,
        nullable: bool = False,
    ) -> LogicalType:

        return LogicalType(
            name="array",
            nullable=nullable,
            element_type=element_type,
        )

    def object(
        self,
        fields: Sequence[FieldType],
        *,
        nullable: bool = False,
    ) -> LogicalType:

        names = [
            field.name
            for field in fields
        ]

        if len(names) != len(set(names)):

            raise self._error(
                "Duplicate object field names."
            )

        return LogicalType(
            name="object",
            nullable=nullable,
            fields=tuple(fields),
        )

    def map(
        self,
        key_type: LogicalType,
        value_type: LogicalType,
        *,
        nullable: bool = False,
    ) -> LogicalType:

        allowed = self.logical_types[
            "map"
        ]["parameters"]["key_type"]["allowed_types"]

        if (
            key_type.name not in allowed
            or key_type.nullable
        ):

            raise self._error(
                "Map keys must be non-null strings."
            )

        return LogicalType(
            name="map",
            nullable=nullable,
            key_type=key_type,
            value_type=value_type,
        )

    # --------------------------------------------------
    # JSON Schema resolution
    # --------------------------------------------------

    def from_field(
        self,
        field: ResolvedField,
        *,
        source: bool = False,
    ) -> LogicalType:

        result = self.from_schema(
            field.schema,
            source=source,
        )

        return result.with_nullable(
            field.effective_nullable
            if source
            else field.nullable
        )

    def from_schema(
        self,
        schema: dict[str, Any],
        *,
        source: bool = False,
    ) -> LogicalType:

        if not isinstance(schema, dict):

            raise self._error(
                "Boolean or non-object JSON Schema "
                "definitions cannot be resolved to "
                "a concrete execution type."
            )

        unsupported = (
            SchemaResolver
            .UNSUPPORTED_STRUCTURAL_KEYWORDS
            .intersection(schema)
        )

        if unsupported:

            raise self._error(
                "Unsupported schema constructs: "
                + ", ".join(sorted(unsupported))
            )

        declared = get_declared_types(schema)

        if not declared:
            return self.unknown()

        nullable = allows_null(schema)

        non_null = [
            name
            for name in declared
            if name != "null"
        ]

        if not non_null:

            return self.primitive(
                "null",
                nullable=True,
            )

        # Resolve JSON Schema type unions.

        if len(non_null) > 1:

            if set(non_null) == {
                "integer", "number"
            }:

                # JSON Schema number already includes
                # integer values. The declared number
                # representation follows the registry.

                return self.primitive(
                    self.schema_mapping[
                        "default_mappings"
                    ]["number"],
                    nullable=nullable,
                )

            return self.unknown()

        json_type = non_null[0]

        name = self.schema_mapping[
            "default_mappings"
        ].get(json_type)

        if name is None:
            return self.unknown()

        # Temporal semantics.

        if json_type == "string":

            format_name = schema.get("format")

            format_definition = (
                self.schema_mapping[
                    "format_mappings"
                ].get(format_name)
            )

            if format_definition:

                name = format_definition[
                    "semantic_type"
                ]

            return self.primitive(
                name,
                nullable=nullable,
            )

        # Array element resolution.

        if json_type == "array":

            if "items" not in schema:

                return self.array(
                    self.unknown(),
                    nullable=nullable,
                )

            item_schema = get_array_item_schema(
                schema
            )

            element_type = self.from_schema(
                item_schema,
                source=source,
            )

            return self.array(
                element_type,
                nullable=nullable,
            )

        # Object or dynamic map resolution.

        if json_type == "object":

            properties = get_properties(schema)

            required = get_required_fields(schema)

            dynamic_schema = (
                get_dynamic_property_schema(
                    schema
                )
            )

            if (
                properties
                and dynamic_schema is not None
            ):

                raise self._error(
                    "Objects with both named fields "
                    "and typed dynamic properties "
                    "require explicit resolution."
                )

            if required.difference(properties):

                raise self._error(
                    "Required object fields are not "
                    "defined in properties."
                )

            if dynamic_schema is not None:

                return self.map(
                    self.primitive("string"),
                    self.from_schema(
                        dynamic_schema,
                        source=source,
                    ),
                    nullable=nullable,
                )

            if not properties:

                if schema.get(
                    "additionalProperties"
                ) is False:

                    return self.object(
                        (),
                        nullable=nullable,
                    )

                return self.unknown()

            fields = []

            for field_name, definition in (
                properties.items()
            ):

                field_type = self.from_schema(
                    definition,
                    source=source,
                )

                is_required = (
                    field_name in required
                )

                if source and not is_required:

                    field_type = (
                        field_type.with_nullable(True)
                    )

                fields.append(
                    FieldType(
                        name=field_name,
                        data_type=field_type,
                        required=is_required,
                    )
                )

            return self.object(
                fields,
                nullable=nullable,
            )

        return self.primitive(
            name,
            nullable=nullable,
        )

    # --------------------------------------------------
    # Logical type descriptors
    # --------------------------------------------------

    def from_descriptor(
        self,
        descriptor: dict[str, Any],
    ) -> LogicalType:

        if not isinstance(descriptor, dict):

            raise self._error(
                "Logical type descriptor must "
                "be an object."
            )

        if set(descriptor).difference({
            "type",
            "nullable",
            "parameters",
        }):

            raise self._error(
                "Unexpected logical type descriptor fields."
            )

        name = descriptor.get("type")

        nullable = descriptor.get(
            "nullable",
            False,
        )

        parameters = descriptor.get(
            "parameters",
            {},
        )

        if (
            not isinstance(name, str)
            or name not in self.logical_types
            or name == "unknown"
            or type(nullable) is not bool
            or not isinstance(parameters, dict)
        ):

            raise self._error(
                "Invalid logical type descriptor."
            )

        definition = self.logical_types[name]

        allowed_parameters = definition.get(
            "parameters",
            {},
        )

        unknown_parameters = set(
            parameters
        ).difference(allowed_parameters)

        if unknown_parameters:

            raise self._error(
                "Unknown type parameters: "
                + ", ".join(
                    sorted(unknown_parameters)
                )
            )

        if name == "decimal":

            precision = parameters.get(
                "precision",
                allowed_parameters[
                    "precision"
                ]["default"],
            )

            scale = parameters.get(
                "scale",
                allowed_parameters[
                    "scale"
                ]["default"],
            )

            return self.decimal(
                precision,
                scale,
                nullable=nullable,
            )

        if name == "array":

            if "element_type" not in parameters:

                raise self._error(
                    "Array descriptor requires "
                    "element_type."
                )

            element = self.from_descriptor(
                parameters["element_type"]
            )

            contains_null = parameters.get(
                "contains_null",
                allowed_parameters[
                    "contains_null"
                ]["default"],
            )

            if type(contains_null) is not bool:

                raise self._error(
                    "contains_null must be boolean."
                )

            if (
                element.name == "null"
                and not contains_null
            ):

                raise self._error(
                    "A null-only array element type "
                    "requires contains_null=True."
                )

            return self.array(
                element.with_nullable(
                    contains_null
                ),
                nullable=nullable,
            )

        if name == "object":

            raw_fields = parameters.get(
                "fields"
            )

            if not isinstance(raw_fields, list):

                raise self._error(
                    "Object descriptor requires "
                    "a fields list."
                )

            fields = []

            for field in raw_fields:

                if (
                    not isinstance(field, dict)
                    or not isinstance(
                        field.get("name"),
                        str,
                    )
                    or "type" not in field
                    or type(field.get(
                        "required", True
                    )) is not bool
                ):

                    raise self._error(
                        "Invalid object field descriptor."
                    )

                fields.append(
                    FieldType(
                        name=field["name"],
                        data_type=(
                            self.from_descriptor(
                                field["type"]
                            )
                        ),
                        required=field.get(
                            "required", True
                        ),
                    )
                )

            return self.object(
                fields,
                nullable=nullable,
            )

        if name == "map":

            if (
                "key_type" not in parameters
                or "value_type" not in parameters
            ):

                raise self._error(
                    "Map descriptor requires "
                    "key_type and value_type."
                )

            key = self.from_descriptor(
                parameters["key_type"]
            )

            value = self.from_descriptor(
                parameters["value_type"]
            )

            contains_null = parameters.get(
                "value_contains_null",
                allowed_parameters[
                    "value_contains_null"
                ]["default"],
            )

            if type(contains_null) is not bool:

                raise self._error(
                    "value_contains_null must be boolean."
                )

            if (
                value.name == "null"
                and not contains_null
            ):

                raise self._error(
                    "Null map values require "
                    "value_contains_null=True."
                )

            return self.map(
                key,
                value.with_nullable(
                    contains_null
                ),
                nullable=nullable,
            )

        return self.primitive(
            name,
            nullable=nullable,
        )

    # --------------------------------------------------
    # Literal type resolution
    # --------------------------------------------------

    def from_literal(
        self,
        value: Any,
    ) -> LogicalType:

        if value is None:

            return self.primitive("null")

        # Boolean must be checked before integer.

        if isinstance(value, bool):

            return self.primitive("boolean")

        if isinstance(value, str):

            return self.primitive("string")

        if isinstance(value, int):

            for name in ("integer", "long"):

                definition = (
                    self.logical_types[name]
                )

                minimum = int(
                    definition["minimum"]
                )

                maximum = int(
                    definition["maximum"]
                )

                if minimum <= value <= maximum:

                    return self.primitive(name)

            raise self._error(
                "Integer literal exceeds the "
                "signed 64-bit range."
            )

        if isinstance(value, float):

            if not math.isfinite(value):

                raise self._error(
                    "Non-finite numeric literals "
                    "are not supported."
                )

            return self.primitive("double")

        if isinstance(value, list):

            if not value:

                return self.array(
                    self.unknown()
                )

            return self.array(
                self.common_type([
                    self.from_literal(item)
                    for item in value
                ])
            )

        if isinstance(value, dict):

            fields = []

            for name, item in value.items():

                if not isinstance(name, str):

                    raise self._error(
                        "JSON object keys must "
                        "be strings."
                    )

                fields.append(
                    FieldType(
                        name=name,
                        data_type=self.from_literal(
                            item
                        ),
                    )
                )

            return self.object(fields)

        raise self._error(
            "Unsupported literal value type: "
            f"{type(value).__name__}."
        )

    # --------------------------------------------------
    # Executable type validation
    # --------------------------------------------------

    def require_executable(
        self,
        value: LogicalType,
    ) -> None:

        if (
            value.name == "unknown"
            or value.name not in self.logical_types
        ):

            raise self._error(
                "Unresolved type cannot be executed: "
                f"{value.describe()}."
            )

        if value.name == "decimal":

            self.decimal(
                value.precision,
                value.scale,
                nullable=value.nullable,
            )

        elif value.name == "array":

            if value.element_type is None:

                raise self._error(
                    "Array element type is unresolved."
                )

            self.require_executable(
                value.element_type
            )

        elif value.name == "object":

            for field in value.fields:

                self.require_executable(
                    field.data_type
                )

        elif value.name == "map":

            if (
                value.key_type is None
                or value.value_type is None
            ):

                raise self._error(
                    "Map key/value types are unresolved."
                )

            self.map(
                value.key_type,
                value.value_type,
            )

            self.require_executable(
                value.value_type
            )

    # --------------------------------------------------
    # Transformation port compatibility
    # --------------------------------------------------

    def accepts(
        self,
        value: LogicalType,
        accepted_types: Sequence[str],
    ) -> bool:

        try:

            self.require_executable(value)

        except CompilationError:

            return False

        for accepted in accepted_types:

            if value.name == accepted:

                return True

            if value.name in self.type_groups.get(
                accepted,
                [],
            ):

                return True

        return False

    # --------------------------------------------------
    # Explicit cast rules
    # --------------------------------------------------

    def can_cast(
        self,
        source: LogicalType,
        target: LogicalType,
    ) -> bool:

        if (
            source.name == "unknown"
            or target.name == "unknown"
        ):

            return False

        if source.name == "null":

            return target.nullable

        try:

            self.require_executable(source)
            self.require_executable(target)

        except CompilationError:

            return False

        allowed = self.cast_rules.get(
            source.name,
            [],
        )

        return target.name in allowed

    # --------------------------------------------------
    # Implicit type compatibility
    # --------------------------------------------------

    def is_compatible(
        self,
        source: LogicalType,
        target: LogicalType,
        *,
        check_nullability: bool = True,
    ) -> bool:

        if (
            source.name == "unknown"
            or target.name == "unknown"
        ):

            return False

        if source.name == "null":

            return target.nullable

        if (
            check_nullability
            and source.nullable
            and not target.nullable
        ):

            return False

        if source.name != target.name:

            widening = (
                self.compatibility_rules[
                    "implicit_widening"
                ].get(source.name, [])
            )

            return target.name in widening

        if source.name == "decimal":

            source_integer_digits = (
                source.precision - source.scale
            )

            target_integer_digits = (
                target.precision - target.scale
            )

            return (
                source_integer_digits
                <= target_integer_digits
                and source.scale <= target.scale
            )

        if source.name == "array":

            return self.is_compatible(
                source.element_type,
                target.element_type,
                check_nullability=(
                    check_nullability
                ),
            )

        if source.name == "map":

            return (
                self.is_compatible(
                    source.key_type,
                    target.key_type,
                    check_nullability=True,
                )
                and self.is_compatible(
                    source.value_type,
                    target.value_type,
                    check_nullability=(
                        check_nullability
                    ),
                )
            )

        if source.name == "object":

            source_fields = {
                field.name: field
                for field in source.fields
            }

            target_fields = {
                field.name: field
                for field in target.fields
            }

            # Prevent unintended source fields
            # leaking into whole-object mappings.

            if set(source_fields).difference(
                target_fields
            ):

                return False

            for name, target_field in (
                target_fields.items()
            ):

                source_field = source_fields.get(
                    name
                )

                if source_field is None:

                    if target_field.required:
                        return False

                    continue

                if (
                    target_field.required
                    and not source_field.required
                ):

                    return False

                if not self.is_compatible(
                    source_field.data_type,
                    target_field.data_type,
                    check_nullability=(
                        check_nullability
                    ),
                ):

                    return False

            return True

        return True

    # --------------------------------------------------
    # Common type resolution
    # --------------------------------------------------

    def common_type(
        self,
        values: Sequence[LogicalType],
    ) -> LogicalType:

        if not values:

            raise self._error(
                "Common type resolution requires inputs."
            )

        nullable = any(
            value.nullable or value.name == "null"
            for value in values
        )

        concrete = [
            value
            for value in values
            if value.name != "null"
        ]

        if not concrete:

            return self.primitive("null")

        for value in concrete:

            self.require_executable(value)

        result = concrete[0]

        for value in concrete[1:]:

            result = self._common_pair(
                result,
                value,
            )

        return result.with_nullable(nullable)

    def _common_pair(
        self,
        left: LogicalType,
        right: LogicalType,
    ) -> LogicalType:

        nullable = (
            left.nullable or right.nullable
        )

        left_name = left.name
        right_name = right.name

        if self.is_numeric(left) and (
            self.is_numeric(right)
        ):

            return self._common_numeric(
                left,
                right,
            ).with_nullable(nullable)

        if left_name != right_name:

            raise self._error(
                "No compatible common type for "
                f"{left.describe()} and "
                f"{right.describe()}."
            )

        if left_name == "array":

            return self.array(
                self.common_type([
                    left.element_type,
                    right.element_type,
                ]),
                nullable=nullable,
            )

        if left_name == "map":

            return self.map(
                self.common_type([
                    left.key_type,
                    right.key_type,
                ]),
                self.common_type([
                    left.value_type,
                    right.value_type,
                ]),
                nullable=nullable,
            )

        if left_name == "object":

            left_names = [
                field.name
                for field in left.fields
            ]

            right_names = [
                field.name
                for field in right.fields
            ]

            if left_names != right_names:

                raise self._error(
                    "Object common type requires "
                    "matching ordered fields."
                )

            fields = []

            for left_field, right_field in zip(
                left.fields,
                right.fields,
            ):

                fields.append(
                    FieldType(
                        name=left_field.name,
                        data_type=self.common_type([
                            left_field.data_type,
                            right_field.data_type,
                        ]),
                        required=(
                            left_field.required
                            and right_field.required
                        ),
                    )
                )

            return self.object(
                fields,
                nullable=nullable,
            )

        return left.with_nullable(nullable)

    # --------------------------------------------------
    # Numeric type resolution
    # --------------------------------------------------

    def is_numeric(
        self,
        value: LogicalType,
    ) -> bool:

        return value.name in (
            self.type_groups["numeric"]
        )

    def _decimal_equivalent(
        self,
        value: LogicalType,
    ) -> LogicalType:

        if value.name == "decimal":

            return value

        if value.name == "integer":

            return self.decimal(10, 0)

        if value.name == "long":

            return self.decimal(20, 0)

        raise self._error(
            "Floating-point values cannot be "
            "implicitly combined with decimals "
            "without risking precision loss."
        )

    def _common_numeric(
        self,
        left: LogicalType,
        right: LogicalType,
    ) -> LogicalType:

        if (
            left.name == "decimal"
            or right.name == "decimal"
        ):

            left_decimal = (
                self._decimal_equivalent(left)
            )

            right_decimal = (
                self._decimal_equivalent(right)
            )

            scale = max(
                left_decimal.scale,
                right_decimal.scale,
            )

            integer_digits = max(
                left_decimal.precision
                - left_decimal.scale,

                right_decimal.precision
                - right_decimal.scale,
            )

            return self.decimal(
                integer_digits + scale,
                scale,
            )

        if left.name == right.name:

            return self.primitive(left.name)

        # Only use widening paths permitted
        # by the Data Type Registry.

        def permitted(
            original: str,
            candidate: str,
        ) -> bool:

            return (
                original == candidate
                or candidate in (
                    self.compatibility_rules[
                        "implicit_widening"
                    ].get(original, [])
                )
            )

        for candidate in (
            "integer",
            "long",
            "float",
            "double",
        ):

            if (
                permitted(left.name, candidate)
                and permitted(right.name, candidate)
            ):

                return self.primitive(candidate)

        raise self._error(
            "No lossless common numeric type for "
            f"{left.name} and {right.name}. "
            "Use an explicit cast."
        )

    def numeric_result(
        self,
        operation: str,
        inputs: Sequence[LogicalType],
        parameters: dict[str, Any] | None = None,
    ) -> LogicalType:

        parameters = parameters or {}

        unary_operations = {
            "abs",
            "ceil",
            "floor",
            "sqrt",
            "round",
        }

        binary_operations = {
            "add",
            "subtract",
            "multiply",
            "divide",
            "modulo",
            "power",
        }

        if operation in unary_operations:

            expected_count = 1

        elif operation in binary_operations:

            expected_count = 2

        else:

            raise self._error(
                f"Unknown numeric operation: "
                f"{operation!r}."
            )

        if len(inputs) != expected_count:

            raise self._error(
                f"{operation} requires "
                f"{expected_count} numeric inputs."
            )

        if not all(
            self.is_numeric(value)
            for value in inputs
        ):

            raise self._error(
                "Numeric transformation received "
                "a non-numeric input."
            )

        nullable = any(
            value.nullable
            for value in inputs
        )

        common = self.common_type(inputs)

        # Division can return null, for example
        # when its denominator is zero.

        if operation == "divide":

            nullable = True

        # Power and square root are explicitly
        # floating-point numerical operations.

        if operation in ("power", "sqrt"):

            return self.primitive(
                "double",
                nullable=nullable,
            )

        if common.name != "decimal":

            if operation == "divide":

                return self.primitive(
                    "double",
                    nullable=nullable,
                )

            if operation in ("ceil", "floor"):

                return self.primitive(
                    "long",
                    nullable=nullable,
                )

            return common.with_nullable(
                nullable
            )

        # Decimal arithmetic. Reject results that
        # would exceed the registry's precision limit.

        first = self._decimal_equivalent(
            inputs[0]
        )

        p1 = first.precision
        s1 = first.scale

        if operation == "abs":

            return self.decimal(
                p1,
                s1,
                nullable=nullable,
            )

        if operation in ("ceil", "floor"):

            return self.decimal(
                p1 - s1 + 1,
                0,
                nullable=nullable,
            )

        if operation == "round":

            requested_scale = parameters.get(
                "scale",
                2,
            )

            if type(requested_scale) is not int:

                raise self._error(
                    "Round scale must be integer."
                )

            scale = max(
                0,
                min(s1, requested_scale),
            )

            integer_digits = max(
                p1 - s1 + 1,
                1 - requested_scale,
            )

            return self.decimal(
                integer_digits + scale,
                scale,
                nullable=nullable,
            )

        second = self._decimal_equivalent(
            inputs[1]
        )

        p2 = second.precision
        s2 = second.scale

        if operation in ("add", "subtract"):

            scale = max(s1, s2)

            precision = (
                max(p1 - s1, p2 - s2)
                + scale
                + 1
            )

        elif operation == "multiply":

            scale = s1 + s2

            precision = p1 + p2 + 1

        elif operation == "divide":

            scale = max(
                6,
                s1 + p2 + 1,
            )

            precision = (
                p1 - s1
                + s2
                + scale
            )

        elif operation == "modulo":

            scale = max(s1, s2)

            precision = (
                min(p1 - s1, p2 - s2)
                + scale
            )

        else:

            raise self._error(
                "Unsupported decimal operation."
            )

        return self.decimal(
            precision,
            scale,
            nullable=nullable,
        )

    # --------------------------------------------------
    # Transformation output type resolution
    # --------------------------------------------------

    def resolve_output_type(
        self,
        operation: dict[str, Any],
        inputs: dict[str, list[LogicalType]],
        parameters: dict[str, Any],
        *,
        metadata: dict[
            str,
            list[dict[str, Any]]
        ] | None = None,
        null_policy: str | None = None,
        error_policy: str | None = None,
    ) -> LogicalType:

        metadata = metadata or {}

        operation_id = operation["id"]

        output = operation["outputs"][0]

        resolution = output["type_resolution"]

        behavior = operation["behavior"]

        null_policy = (
            null_policy
            or behavior["default_null_policy"]
        )

        error_policy = (
            error_policy
            or behavior["default_error_policy"]
        )

        if null_policy not in behavior[
            "supported_null_policies"
        ]:

            raise self._error(
                "Unsupported null policy."
            )

        if error_policy not in behavior[
            "supported_error_policies"
        ]:

            raise self._error(
                "Unsupported error policy."
            )

        all_inputs = [
            value
            for port in operation["inputs"]
            for value in inputs.get(
                port["id"],
                [],
            )
        ]

        for value in all_inputs:

            self.require_executable(value)

        def one(port: str) -> LogicalType:

            values = inputs.get(port, [])

            if len(values) != 1:

                raise self._error(
                    f"Expected one input for {port!r}."
                )

            return values[0]

        def group(
            ports: Sequence[str],
        ) -> list[LogicalType]:

            return [
                value
                for port in ports
                for value in inputs.get(port, [])
            ]

        result = self._resolve_strategy(
            resolution,
            inputs,
            parameters,
            metadata,
            all_inputs,
            one,
            group,
        )

        # Conservative general nullability.

        nullable = (
            result.nullable
            or any(
                value.nullable
                for value in all_inputs
            )
            or error_policy == "return_null"
        )

        # Policy-specific output nullability.

        if null_policy == "first_non_null":

            nullable = all(
                value.nullable
                for value in all_inputs
            )

        elif null_policy == "skip":

            nullable = all(
                value.nullable
                for value in all_inputs
            )

        if operation_id in (
            "string.concat",
            "logical.is_null",
            "logical.is_not_null",
            "datetime.current_date",
            "datetime.current_timestamp",
            "array.construct",
            "structural.object",
            "structural.map",
        ):

            nullable = False

        elif operation_id == "basic.constant":

            nullable = (
                parameters.get("value") is None
            )

        elif operation_id == "logical.if_else":

            nullable = any(
                value.nullable
                for value in group([
                    "true_value",
                    "false_value",
                ])
            )

        elif operation_id == "logical.value_map":

            nullable = (
                nullable
                or parameters.get("fallback") is None
                or any(
                    entry.get("value") is None
                    for entry in parameters.get(
                        "entries",
                        [],
                    )
                )
            )

        elif operation_id in (
            "array.extract",
            "structural.map_value",
        ):

            # Out-of-range index or absent map key.

            nullable = True

        elif operation_id == "array.flatten":

            array_type = one("value")

            nullable = (
                nullable
                or array_type.element_type.nullable
            )

        if error_policy == "return_null":

            nullable = True

        result = result.with_nullable(nullable)

        self.require_executable(result)

        return result

    def _resolve_strategy(
        self,
        resolution,
        inputs,
        parameters,
        metadata,
        all_inputs,
        one,
        group,
    ) -> LogicalType:

        strategy = resolution["strategy"]

        if strategy == "fixed":

            return self.primitive(
                resolution["type"]
            )

        if strategy == "same_as_input":

            return one(
                resolution["input"]
            )

        if strategy in (
            "from_parameter",
            "from_schema",
        ):

            parameter = resolution[
                "parameter"
            ]

            if parameter not in parameters:

                raise self._error(
                    f"Missing type parameter: "
                    f"{parameter!r}."
                )

            return self.from_descriptor(
                parameters[parameter]
            )

        if strategy == "common_type":

            return self.common_type(
                group(resolution["inputs"])
            )

        if strategy == "numeric_result":

            return self.numeric_result(
                resolution["operation"],
                all_inputs,
                parameters,
            )

        if strategy == "element_type":

            parent = one(
                resolution["input"]
            )

            if parent.name == "array":

                return parent.element_type

            if parent.name == "map":

                return parent.value_type

            raise self._error(
                "Element type resolution requires "
                "an array or map."
            )

        if strategy == "field_type":

            current = one(
                resolution["input"]
            )

            path = parameters.get(
                resolution["parameter"]
            )

            if (
                not isinstance(path, list)
                or not path
                or not all(
                    isinstance(name, str)
                    for name in path
                )
            ):

                raise self._error(
                    "Invalid nested field path."
                )

            nullable = current.nullable

            for name in path:

                if current.name != "object":

                    raise self._error(
                        "Nested field extraction "
                        "requires an object."
                    )

                field = current.get_field(
                    name
                )

                current = field.data_type

                nullable = (
                    nullable
                    or current.nullable
                    or not field.required
                )

            return current.with_nullable(
                nullable
            )

        if strategy == "construct_type":

            name = resolution["type"]

            if name == "array":

                if "element_type" in resolution:

                    element = self.primitive(
                        resolution["element_type"]
                    )

                else:

                    element = self.common_type(
                        group(
                            resolution[
                                "element_resolution"
                            ]["inputs"]
                        )
                    )

                return self.array(element)

            if name == "object":

                port = resolution["input"]

                values = inputs.get(
                    port,
                    [],
                )

                binding_metadata = metadata.get(
                    port,
                    [],
                )

                if len(values) != len(
                    binding_metadata
                ):

                    raise self._error(
                        "Object construction requires "
                        "metadata for every input."
                    )

                name_key = resolution[
                    "field_name_from"
                ]

                fields = []

                for value, binding in zip(
                    values,
                    binding_metadata,
                ):

                    field_name = binding.get(
                        name_key
                    )

                    if (
                        not isinstance(
                            field_name,
                            str,
                        )
                        or not field_name
                    ):

                        raise self._error(
                            "Invalid constructed "
                            "object field name."
                        )

                    fields.append(
                        FieldType(
                            name=field_name,
                            data_type=value,
                        )
                    )

                return self.object(fields)

            if name == "map":

                key_type = self.primitive(
                    resolution["key_type"]
                )

                value_type = self.common_type(
                    group(
                        resolution[
                            "value_resolution"
                        ]["inputs"]
                    )
                )

                return self.map(
                    key_type,
                    value_type,
                )

        raise self._error(
            "Unsupported output type resolution "
            f"strategy: {strategy!r}."
        )

    # --------------------------------------------------
    # Spark type representation
    # --------------------------------------------------

    def to_spark_json(
        self,
        value: LogicalType,
        *,
        raw_json: bool = False,
    ) -> str | dict[str, Any]:
        """
        Return a Spark-compatible type representation
        without importing PySpark.

        raw_json=True keeps temporal source fields
        as strings before explicit parsing.
        """

        self.require_executable(value)

        name = value.name

        if raw_json and name in (
            "date",
            "timestamp",
        ):

            return "string"

        if name == "decimal":

            return (
                f"decimal("
                f"{value.precision},"
                f"{value.scale})"
            )

        if name == "array":

            return {
                "type": "array",
                "elementType": self.to_spark_json(
                    value.element_type,
                    raw_json=raw_json,
                ),
                "containsNull": (
                    value.element_type.nullable
                ),
            }

        if name == "map":

            return {
                "type": "map",
                "keyType": self.to_spark_json(
                    value.key_type,
                    raw_json=raw_json,
                ),
                "valueType": self.to_spark_json(
                    value.value_type,
                    raw_json=raw_json,
                ),
                "valueContainsNull": (
                    value.value_type.nullable
                ),
            }

        if name == "object":

            return {
                "type": "struct",
                "fields": [
                    {
                        "name": field.name,

                        "type": self.to_spark_json(
                            field.data_type,
                            raw_json=raw_json,
                        ),

                        "nullable": (
                            field.data_type.nullable
                            or not field.required
                        ),

                        "metadata": {},
                    }
                    for field in value.fields
                ],
            }

        spark_names = {
            "string": "string",
            "integer": "integer",
            "long": "long",
            "float": "float",
            "double": "double",
            "boolean": "boolean",
            "date": "date",
            "timestamp": "timestamp",
            "null": "void",
        }

        if name not in spark_names:

            raise self._error(
                f"No Spark representation for {name!r}."
            )

        return spark_names[name]
