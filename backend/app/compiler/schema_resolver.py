
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

from app.compiler.context import CompilationError


JsonSchema = dict[str, Any]

JSON_SCHEMA_TYPES = frozenset({
    "string",
    "integer",
    "number",
    "boolean",
    "object",
    "array",
    "null",
})


@dataclass(frozen=True)
class ResolvedField:
    """
    Structural description of an addressable JSON field.

    Logical and physical Spark types are resolved separately
    by the compiler's type system.
    """

    pointer: str
    path: tuple[str, ...]
    schema: JsonSchema

    declared_types: tuple[str, ...]

    required: bool
    nullable: bool
    effective_nullable: bool

    @property
    def name(self) -> str:
        return self.path[-1]

    @property
    def parent_path(self) -> tuple[str, ...]:
        return self.path[:-1]

    @property
    def depth(self) -> int:
        return len(self.path)

    @property
    def non_null_types(self) -> tuple[str, ...]:

        return tuple(
            value
            for value in self.declared_types
            if value != "null"
        )

    @property
    def is_object(self) -> bool:

        return self.non_null_types == ("object",)

    @property
    def is_array(self) -> bool:

        return self.non_null_types == ("array",)

    @property
    def spark_path(self) -> str:

        return quote_spark_path(self.path)


def escape_pointer_segment(segment: str) -> str:
    """
    Escape a JSON Pointer segment according to RFC 6901.
    """

    return segment.replace("~", "~0").replace("/", "~1")


def unescape_pointer_segment(segment: str) -> str:
    """
    Decode a JSON Pointer segment.

    Invalid escape sequences are rejected.
    """

    index = 0
    result: list[str] = []

    while index < len(segment):

        character = segment[index]

        if character != "~":
            result.append(character)
            index += 1
            continue

        if index + 1 >= len(segment):
            raise CompilationError(
                f"Invalid JSON Pointer segment: {segment!r}.",
                stage="schema_resolution",
            )

        escape = segment[index + 1]

        if escape == "0":
            result.append("~")

        elif escape == "1":
            result.append("/")

        else:
            raise CompilationError(
                f"Invalid JSON Pointer escape: ~{escape}.",
                stage="schema_resolution",
            )

        index += 2

    return "".join(result)


def path_to_pointer(path: tuple[str, ...]) -> str:
    """
    Convert an ordered field path into a schema pointer.
    """

    if not path:
        return "#"

    segments: list[str] = []

    for name in path:

        segments.append("properties")
        segments.append(
            escape_pointer_segment(name)
        )

    return "#/" + "/".join(segments)


def pointer_to_path(pointer: str) -> tuple[str, ...]:
    """
    Convert a supported schema pointer into field segments.

    Only named object properties are addressable.

    Array item traversal is intentionally excluded from
    MappingConfig field addressing.
    """

    if pointer == "#":
        return ()

    if not pointer.startswith("#/"):

        raise CompilationError(
            f"Invalid schema pointer: {pointer!r}.",
            stage="schema_resolution",
            field_pointer=pointer,
        )

    segments = pointer[2:].split("/")

    if len(segments) % 2 != 0:

        raise CompilationError(
            "Schema pointer must contain alternating "
            "properties and field names.",
            stage="schema_resolution",
            field_pointer=pointer,
        )

    path: list[str] = []

    for index in range(0, len(segments), 2):

        if segments[index] != "properties":

            raise CompilationError(
                "Only named object properties are "
                "supported in mapping field pointers.",
                stage="schema_resolution",
                field_pointer=pointer,
            )

        path.append(
            unescape_pointer_segment(
                segments[index + 1]
            )
        )

    resolved_path = tuple(path)

    if path_to_pointer(resolved_path) != pointer:

        raise CompilationError(
            "Schema pointer is not in canonical form.",
            stage="schema_resolution",
            field_pointer=pointer,
        )

    return resolved_path


def quote_spark_identifier(name: str) -> str:
    """
    Quote one Spark identifier.

    Embedded backticks are escaped by doubling them.
    """

    return "`" + name.replace("`", "``") + "`"


def quote_spark_path(path: tuple[str, ...]) -> str:
    """
    Produce a Spark-safe nested column path.

    Each path segment is quoted independently.
    """

    if not path:

        raise CompilationError(
            "The root schema cannot be used as "
            "a Spark column reference.",
            stage="schema_resolution",
        )

    return ".".join(
        quote_spark_identifier(segment)
        for segment in path
    )


def get_declared_types(
    schema: JsonSchema,
) -> tuple[str, ...]:
    """
    Return explicitly declared JSON Schema types.

    An absent type declaration remains unresolved.
    It is not inferred from properties, items or format.
    """

    if "type" not in schema:
        return ()

    raw_type = schema["type"]

    if isinstance(raw_type, str):

        types = (raw_type,)

    elif isinstance(raw_type, list):

        if not raw_type or not all(
            isinstance(value, str)
            for value in raw_type
        ):
            raise CompilationError(
                "Invalid JSON Schema type declaration.",
                stage="schema_resolution",
            )

        types = tuple(raw_type)

    else:

        raise CompilationError(
            "JSON Schema type must be a string "
            "or a list of strings.",
            stage="schema_resolution",
        )

    if len(set(types)) != len(types):

        raise CompilationError(
            "Duplicate JSON Schema types.",
            stage="schema_resolution",
        )

    for type_name in types:

        if type_name not in JSON_SCHEMA_TYPES:

            raise CompilationError(
                f"Unsupported JSON Schema type: "
                f"{type_name!r}.",
                stage="schema_resolution",
            )

    return types


def allows_null(schema: JsonSchema) -> bool:
    """
    Determine whether null is permitted by the local
    type, enum and const declarations.

    This is not full JSON Schema validation.
    Unsupported composition keywords are checked separately.
    """

    declared_types = get_declared_types(schema)

    if declared_types and "null" not in declared_types:
        return False

    if "const" in schema and schema["const"] is not None:
        return False

    if "enum" in schema:

        values = schema["enum"]

        if not isinstance(values, list):

            raise CompilationError(
                "JSON Schema enum must be a list.",
                stage="schema_resolution",
            )

        if not any(value is None for value in values):
            return False

    return True


def get_properties(
    schema: JsonSchema,
) -> dict[str, JsonSchema]:
    """
    Retrieve explicitly named object properties.
    """

    properties = schema.get("properties", {})

    if not isinstance(properties, dict):

        raise CompilationError(
            "JSON Schema properties must be an object.",
            stage="schema_resolution",
        )

    for name, definition in properties.items():

        if not isinstance(name, str):

            raise CompilationError(
                "JSON Schema property names must be strings.",
                stage="schema_resolution",
            )

        if not isinstance(definition, dict):

            raise CompilationError(
                f"Unsupported schema definition for "
                f"property {name!r}.",
                stage="schema_resolution",
            )

    return properties


def get_required_fields(
    schema: JsonSchema,
) -> frozenset[str]:
    """
    Return the required property names for an object.
    """

    required = schema.get("required", [])

    if not isinstance(required, list) or not all(
        isinstance(value, str)
        for value in required
    ):

        raise CompilationError(
            "JSON Schema required must be "
            "a list of field names.",
            stage="schema_resolution",
        )

    if len(required) != len(set(required)):

        raise CompilationError(
            "JSON Schema required contains duplicate names.",
            stage="schema_resolution",
        )

    return frozenset(required)


def get_array_item_schema(
    schema: JsonSchema,
) -> JsonSchema:
    """
    Retrieve the homogeneous item schema of an array.

    Tuple-style arrays are outside the initial
    compiler schema contract.
    """

    types = get_declared_types(schema)

    non_null_types = tuple(
        value for value in types
        if value != "null"
    )

    if non_null_types != ("array",):

        raise CompilationError(
            "Array item resolution requires an array schema.",
            stage="schema_resolution",
        )

    if "prefixItems" in schema:

        raise CompilationError(
            "Tuple-style array schemas are unsupported.",
            stage="schema_resolution",
        )

    items = schema.get("items")

    if not isinstance(items, dict):

        raise CompilationError(
            "Array requires an explicit, homogeneous "
            "item schema.",
            stage="schema_resolution",
        )

    return items


def get_dynamic_property_schema(
    schema: JsonSchema,
) -> JsonSchema | None:
    """
    Retrieve a typed additionalProperties schema.

    Used by the type system when resolving maps.

    Unconstrained additional properties do not provide
    enough information to infer a map value type.
    """

    additional = schema.get("additionalProperties", True)

    if isinstance(additional, dict):
        return additional

    if isinstance(additional, bool):
        return None

    raise CompilationError(
        "Invalid additionalProperties declaration.",
        stage="schema_resolution",
    )


class SchemaResolver:
    """
    Resolves named fields within a JSON Schema document.

    Supports recursively nested objects and exposes
    array and dynamic-property schema information.

    Does not execute JSON Schema validation against data.
    """

    UNSUPPORTED_STRUCTURAL_KEYWORDS = frozenset({
        "$ref",
        "$dynamicRef",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
        "dependentSchemas",
        "dependentRequired",
        "patternProperties",
        "unevaluatedProperties",
        "unevaluatedItems",
        "prefixItems",
    })

    def __init__(
        self,
        schema: JsonSchema,
        *,
        schema_name: str = "schema",
    ) -> None:

        if not isinstance(schema, dict):

            raise CompilationError(
                f"{schema_name} must be a JSON Schema object.",
                stage="schema_resolution",
            )

        self.schema = schema
        self.schema_name = schema_name

        self._field_cache: dict[
            str,
            ResolvedField
        ] = {}

        self._validate_root()

    def _validate_root(self) -> None:

        self._check_structural_keywords(
            self.schema,
            pointer="#",
        )

        types = get_declared_types(self.schema)

        if types != ("object",):

            raise CompilationError(
                f"{self.schema_name} must describe "
                "a non-null JSON object at its root.",
                stage="schema_resolution",
                field_pointer="#",
            )

        get_properties(self.schema)
        get_required_fields(self.schema)

    def _check_structural_keywords(
        self,
        schema: JsonSchema,
        *,
        pointer: str,
    ) -> None:

        unsupported = (
            self.UNSUPPORTED_STRUCTURAL_KEYWORDS
            .intersection(schema)
        )

        if unsupported:

            keywords = ", ".join(sorted(unsupported))

            raise CompilationError(
                f"{self.schema_name} contains unsupported "
                f"schema keywords: {keywords}.",
                stage="schema_resolution",
                field_pointer=pointer,
            )

    def resolve(
        self,
        pointer: str,
    ) -> ResolvedField:
        """
        Resolve one addressable field.
        """

        cached = self._field_cache.get(pointer)

        if cached is not None:
            return cached

        path = pointer_to_path(pointer)

        if not path:

            raise CompilationError(
                "The root schema is not an addressable field.",
                stage="schema_resolution",
                field_pointer=pointer,
            )

        current_schema = self.schema

        effective_nullable = False

        resolved: ResolvedField | None = None

        for index, field_name in enumerate(path):

            parent_pointer = path_to_pointer(
                path[:index]
            )

            self._check_structural_keywords(
                current_schema,
                pointer=parent_pointer,
            )

            parent_types = get_declared_types(
                current_schema
            )

            parent_non_null_types = tuple(
                value for value in parent_types
                if value != "null"
            )

            if parent_non_null_types != ("object",):

                raise CompilationError(
                    "Field traversal requires an object "
                    f"at {parent_pointer}.",
                    stage="schema_resolution",
                    field_pointer=pointer,
                )

            properties = get_properties(
                current_schema
            )

            required_fields = get_required_fields(
                current_schema
            )

            if field_name not in properties:

                raise CompilationError(
                    f"Field does not exist in "
                    f"{self.schema_name}: {pointer}.",
                    stage="schema_resolution",
                    field_pointer=pointer,
                )

            field_schema = properties[field_name]

            field_path = path[:index + 1]

            field_pointer = path_to_pointer(
                field_path
            )

            self._check_structural_keywords(
                field_schema,
                pointer=field_pointer,
            )

            required = field_name in required_fields

            nullable = allows_null(field_schema)

            effective_nullable = (
                effective_nullable
                or not required
                or nullable
            )

            resolved = ResolvedField(
                pointer=field_pointer,
                path=field_path,
                schema=field_schema,
                declared_types=get_declared_types(
                    field_schema
                ),
                required=required,
                nullable=nullable,
                effective_nullable=effective_nullable,
            )

            self._field_cache[field_pointer] = resolved

            current_schema = field_schema

        if resolved is None:

            raise CompilationError(
                f"Unable to resolve field: {pointer}.",
                stage="schema_resolution",
                field_pointer=pointer,
            )

        return resolved

    def resolve_path(
        self,
        path: tuple[str, ...],
    ) -> ResolvedField:

        return self.resolve(
            path_to_pointer(path)
        )

    def iter_fields(
        self,
        *,
        include_objects: bool = True,
    ) -> Iterator[ResolvedField]:
        """
        Discover addressable fields recursively.

        Arrays are exposed as complete fields.
        Their individual elements are not addressable
        through schema pointers.
        """

        yield from self._walk_object(
            self.schema,
            parent_path=(),
            include_objects=include_objects,
        )

    def _walk_object(
        self,
        schema: JsonSchema,
        *,
        parent_path: tuple[str, ...],
        include_objects: bool,
    ) -> Iterator[ResolvedField]:

        properties = get_properties(schema)

        for field_name in properties:

            field_path = parent_path + (field_name,)

            field = self.resolve_path(field_path)

            if include_objects or not field.is_object:

                yield field

            if field.is_object:

                yield from self._walk_object(
                    field.schema,
                    parent_path=field_path,
                    include_objects=include_objects,
                )

    def get_fields(
        self,
        *,
        include_objects: bool = True,
    ) -> list[ResolvedField]:

        return list(
            self.iter_fields(
                include_objects=include_objects
            )
        )

    def get_field_index(
        self,
        *,
        include_objects: bool = True,
    ) -> dict[str, ResolvedField]:

        return {
            field.pointer: field
            for field in self.iter_fields(
                include_objects=include_objects
            )
        }

    def get_children(
        self,
        pointer: str = "#",
    ) -> list[ResolvedField]:
        """
        Return immediate named children of an object.
        """

        if pointer == "#":

            parent_schema = self.schema
            parent_path: tuple[str, ...] = ()

        else:

            parent = self.resolve(pointer)

            if not parent.is_object:

                raise CompilationError(
                    f"Field is not an object: {pointer}.",
                    stage="schema_resolution",
                    field_pointer=pointer,
                )

            parent_schema = parent.schema
            parent_path = parent.path

        return [
            self.resolve_path(
                parent_path + (name,)
            )
            for name in get_properties(parent_schema)
        ]

    def get_required_children(
        self,
        pointer: str = "#",
    ) -> list[ResolvedField]:

        return [
            field
            for field in self.get_children(pointer)
            if field.required
        ]

    def get_array_items(
        self,
        pointer: str,
    ) -> JsonSchema:

        field = self.resolve(pointer)

        return get_array_item_schema(
            field.schema
        )

    def get_dynamic_properties(
        self,
        pointer: str,
    ) -> JsonSchema | None:

        field = self.resolve(pointer)

        if not field.is_object:

            raise CompilationError(
                f"Field is not an object: {pointer}.",
                stage="schema_resolution",
                field_pointer=pointer,
            )

        return get_dynamic_property_schema(
            field.schema
        )
