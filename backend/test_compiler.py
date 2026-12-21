
import json
import unittest

from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.schema_resolver import (
    SchemaResolver,
    pointer_to_path,
    path_to_pointer,
    quote_spark_path,
    escape_pointer_segment,
    unescape_pointer_segment,
    get_declared_types,
    allows_null,
)


REGISTRY_DIR = (
    Path(__file__).resolve().parent
    / "app"
    / "registry"
)


TEST_SCHEMA = {
    "type": "object",
    "required": ["id", "details"],
    "properties": {
        "id": {
            "type": "string"
        },
        "details": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {
                    "type": "string"
                },
                "description": {
                    "type": ["string", "null"]
                }
            }
        },
        "optional_object": {
            "type": "object",
            "required": ["value"],
            "properties": {
                "value": {
                    "type": "integer"
                }
            }
        },
        "values": {
            "type": "array",
            "items": {
                "type": "integer"
            }
        },
        "attributes": {
            "type": "object",
            "additionalProperties": {
                "type": "string"
            }
        },
        "field.with.dot": {
            "type": "string"
        },
        "field/with~symbols": {
            "type": "string"
        }
    }
}


def load_registry(filename):

    with open(
        REGISTRY_DIR / filename,
        encoding="utf-8",
    ) as file:

        return json.load(file)


def create_test_context():

    source_id = uuid4()
    target_id = uuid4()

    source = SimpleNamespace(
        source_id=source_id,
        version=1,
        schema_=TEST_SCHEMA,
    )

    target = SimpleNamespace(
        target_id=target_id,
        version=1,
        schema_=TEST_SCHEMA,
    )

    mapping = SimpleNamespace(
        source=SimpleNamespace(
            source_id=source_id,
            version=1,
        ),
        target=SimpleNamespace(
            target_id=target_id,
            version=1,
        ),
        data_type_registry_version="1.0.0",
        transformation_registry_version="1.0.0",
        nodes=[],
    )

    return CompilationContext(
        source_config=source,
        target_config=target,
        mapping_config=mapping,
        data_type_registry=load_registry(
            "data_type_registry.json"
        ),
        transformation_registry=load_registry(
            "transformation_registry.json"
        ),
    )


# ==================================================
# SECTION 1: COMPILATION CONTEXT
# ==================================================


class TestCompilationContext(unittest.TestCase):

    def setUp(self):

        self.context = create_test_context()

    def test_context_creation(self):

        self.assertEqual(
            self.context.compiler_version,
            "1.0.0",
        )

        self.assertEqual(
            self.context.spark_version,
            "3.5.0",
        )

    def test_source_schema(self):

        self.assertEqual(
            self.context.source_schema,
            TEST_SCHEMA,
        )

    def test_target_schema(self):

        self.assertEqual(
            self.context.target_schema,
            TEST_SCHEMA,
        )

    def test_registry_operation_count(self):

        operations = (
            self.context.get_enabled_operations()
        )

        self.assertEqual(len(operations), 81)

    def test_operation_resolution(self):

        operation = self.context.get_operation(
            "basic.direct",
            1,
        )

        self.assertEqual(
            operation["id"],
            "basic.direct",
        )

    def test_handler_resolution(self):

        handler = self.context.get_handler_id(
            "basic.direct",
            1,
        )

        self.assertEqual(
            handler,
            "basic.direct.v1",
        )

    def test_all_handler_identifiers(self):

        handler_ids = []

        for operation in (
            self.context.get_enabled_operations()
        ):

            handler_id = self.context.get_handler_id(
                operation["id"],
                operation["version"],
            )

            self.assertTrue(handler_id)

            handler_ids.append(handler_id)

        self.assertEqual(len(handler_ids), 81)

        self.assertEqual(
            len(set(handler_ids)),
            81,
        )

    def test_unknown_operation(self):

        with self.assertRaises(CompilationError):

            self.context.get_operation(
                "invalid.operation",
                1,
            )

    def test_unknown_operation_version(self):

        with self.assertRaises(CompilationError):

            self.context.get_operation(
                "basic.direct",
                999,
            )

    def test_source_version_mismatch(self):

        self.context.source_config.version = 2

        with self.assertRaises(CompilationError):

            self.context._validate_config_references()

    def test_target_version_mismatch(self):

        self.context.target_config.version = 2

        with self.assertRaises(CompilationError):

            self.context._validate_config_references()

    def test_source_id_mismatch(self):

        self.context.source_config.source_id = uuid4()

        with self.assertRaises(CompilationError):

            self.context._validate_config_references()

    def test_target_id_mismatch(self):

        self.context.target_config.target_id = uuid4()

        with self.assertRaises(CompilationError):

            self.context._validate_config_references()

    def test_registry_version_mismatch(self):

        self.context.mapping_config \
            .transformation_registry_version = "999"

        with self.assertRaises(CompilationError):

            self.context._validate_registry_versions()

    def test_data_type_registry_version_mismatch(self):

        self.context.mapping_config \
            .data_type_registry_version = "999"

        with self.assertRaises(CompilationError):

            self.context._validate_registry_versions()

    def test_structured_compilation_error(self):

        error = CompilationError(
            "Test compilation failure",
            stage="test",
            node_id="node-1",
            operation="basic.direct",
            field_pointer="#/properties/id",
        )

        result = error.to_dict()

        self.assertEqual(result["stage"], "test")
        self.assertEqual(result["node_id"], "node-1")

        self.assertEqual(
            result["operation"],
            "basic.direct",
        )

        self.assertEqual(
            result["field_pointer"],
            "#/properties/id",
        )


# ==================================================
# SECTION 2: SCHEMA RESOLVER
# ==================================================


class TestSchemaResolver(unittest.TestCase):

    def setUp(self):

        self.resolver = SchemaResolver(
            TEST_SCHEMA,
            schema_name="Test Schema",
        )

    def test_root_field(self):

        field = self.resolver.resolve(
            "#/properties/id"
        )

        self.assertEqual(field.path, ("id",))
        self.assertTrue(field.required)
        self.assertFalse(field.nullable)
        self.assertFalse(field.effective_nullable)

    def test_nested_field(self):

        field = self.resolver.resolve(
            "#/properties/details/properties/name"
        )

        self.assertEqual(
            field.path,
            ("details", "name"),
        )

        self.assertTrue(field.required)
        self.assertFalse(field.nullable)
        self.assertFalse(field.effective_nullable)

        self.assertEqual(
            field.spark_path,
            "`details`.`name`",
        )

    def test_declared_nullability(self):

        field = self.resolver.resolve(
            "#/properties/details/properties/description"
        )

        self.assertTrue(field.nullable)
        self.assertFalse(field.required)

    def test_effective_nullability(self):

        field = self.resolver.resolve(
            "#/properties/optional_object/properties/value"
        )

        self.assertTrue(field.required)
        self.assertFalse(field.nullable)
        self.assertTrue(field.effective_nullable)

    def test_array_field(self):

        field = self.resolver.resolve(
            "#/properties/values"
        )

        self.assertTrue(field.is_array)

        items = self.resolver.get_array_items(
            "#/properties/values"
        )

        self.assertEqual(
            items,
            {"type": "integer"},
        )

    def test_object_field(self):

        field = self.resolver.resolve(
            "#/properties/details"
        )

        self.assertTrue(field.is_object)

    def test_dynamic_properties(self):

        value_schema = (
            self.resolver.get_dynamic_properties(
                "#/properties/attributes"
            )
        )

        self.assertEqual(
            value_schema,
            {"type": "string"},
        )

    def test_field_name_with_dot(self):

        field = self.resolver.resolve(
            "#/properties/field.with.dot"
        )

        self.assertEqual(
            field.path,
            ("field.with.dot",),
        )

        self.assertEqual(
            field.spark_path,
            "`field.with.dot`",
        )

    def test_escaped_field_pointer(self):

        pointer = (
            "#/properties/field~1with~0symbols"
        )

        field = self.resolver.resolve(pointer)

        self.assertEqual(
            field.name,
            "field/with~symbols",
        )

        self.assertEqual(
            path_to_pointer(field.path),
            pointer,
        )

    def test_pointer_round_trip(self):

        path = (
            "parent",
            "field/with~symbols",
        )

        self.assertEqual(
            pointer_to_path(
                path_to_pointer(path)
            ),
            path,
        )

    def test_pointer_segment_escaping(self):

        value = "a/b~c"

        escaped = escape_pointer_segment(value)

        self.assertEqual(escaped, "a~1b~0c")

        self.assertEqual(
            unescape_pointer_segment(escaped),
            value,
        )

    def test_spark_identifier_escaping(self):

        self.assertEqual(
            quote_spark_path(("field`name",)),
            "`field``name`",
        )

    def test_recursive_field_discovery(self):

        fields = self.resolver.get_field_index()

        self.assertEqual(len(fields), 10)

        self.assertIn(
            "#/properties/details/properties/name",
            fields,
        )

    def test_root_children(self):

        children = self.resolver.get_children()

        self.assertEqual(len(children), 7)

    def test_required_root_children(self):

        children = (
            self.resolver.get_required_children()
        )

        names = {
            field.name
            for field in children
        }

        self.assertEqual(
            names,
            {"id", "details"},
        )

    def test_nested_children(self):

        children = self.resolver.get_children(
            "#/properties/details"
        )

        names = {
            field.name
            for field in children
        }

        self.assertEqual(
            names,
            {"name", "description"},
        )

    def test_field_cache(self):

        first = self.resolver.resolve(
            "#/properties/id"
        )

        second = self.resolver.resolve(
            "#/properties/id"
        )

        self.assertIs(first, second)

    def test_invalid_field(self):

        with self.assertRaises(CompilationError):

            self.resolver.resolve(
                "#/properties/nonexistent"
            )

    def test_invalid_pointer_escape(self):

        with self.assertRaises(CompilationError):

            pointer_to_path(
                "#/properties/invalid~2field"
            )

    def test_invalid_pointer_structure(self):

        with self.assertRaises(CompilationError):

            pointer_to_path(
                "#/properties/details/items/name"
            )

    def test_root_is_not_addressable(self):

        with self.assertRaises(CompilationError):

            self.resolver.resolve("#")

    def test_scalar_traversal_rejected(self):

        with self.assertRaises(CompilationError):

            self.resolver.resolve(
                "#/properties/id/properties/name"
            )

    def test_array_element_pointer_rejected(self):

        with self.assertRaises(CompilationError):

            self.resolver.resolve(
                "#/properties/values/items/0"
            )

    def test_invalid_root_schema(self):

        with self.assertRaises(CompilationError):

            SchemaResolver({
                "type": "array",
                "items": {
                    "type": "string"
                }
            })

    def test_unsupported_schema_reference(self):

        with self.assertRaises(CompilationError):

            SchemaResolver({
                "type": "object",
                "$ref": "#/$defs/example",
            })

    def test_unsupported_nested_composition(self):

        resolver = SchemaResolver({
            "type": "object",
            "properties": {
                "value": {
                    "oneOf": [
                        {"type": "string"},
                        {"type": "integer"},
                    ]
                }
            }
        })

        with self.assertRaises(CompilationError):

            resolver.resolve(
                "#/properties/value"
            )

    def test_declared_types(self):

        self.assertEqual(
            get_declared_types({
                "type": ["string", "null"]
            }),
            ("string", "null"),
        )

    def test_enum_nullability(self):

        self.assertFalse(
            allows_null({
                "type": ["string", "null"],
                "enum": ["A", "B"],
            })
        )

        self.assertTrue(
            allows_null({
                "type": ["string", "null"],
                "enum": ["A", None],
            })
        )

    def test_const_nullability(self):

        self.assertFalse(
            allows_null({
                "const": "A"
            })
        )

        self.assertTrue(
            allows_null({
                "const": None
            })
        )


# ==================================================
# SECTION 3: TYPE SYSTEM
# To be added
# ==================================================


# ==================================================
# SECTION 4: EXECUTION PLANNER
# To be added
# ==================================================


# ==================================================
# SECTION 5: SEMANTIC VALIDATOR
# To be added
# ==================================================


# ==================================================
# SECTION 6: TRANSFORMATION HANDLERS
# All 81 transformations to be added
# ==================================================


# ==================================================
# SECTION 7: TARGET BUILDER
# To be added
# ==================================================


# ==================================================
# SECTION 8: SCRIPT GENERATOR
# To be added
# ==================================================


# ==================================================
# SECTION 3: TYPE SYSTEM
# ==================================================

from app.compiler.type_system import (
    TypeSystem,
    LogicalType,
    FieldType,
)


class TestTypeSystem(unittest.TestCase):

    def setUp(self):

        self.context = create_test_context()

        self.types = TypeSystem(
            self.context.data_type_registry
        )

    # --------------------------------------------------
    # JSON Schema resolution
    # --------------------------------------------------

    def test_schema_primitive_types(self):

        cases = {
            "string": "string",
            "integer": "long",
            "number": "double",
            "boolean": "boolean",
            "null": "null",
        }

        for json_type, expected in cases.items():

            with self.subTest(type=json_type):

                result = self.types.from_schema(
                    {"type": json_type}
                )

                self.assertEqual(
                    result.name,
                    expected,
                )

    def test_nullable_schema(self):

        result = self.types.from_schema({
            "type": ["string", "null"]
        })

        self.assertEqual(result.name, "string")
        self.assertTrue(result.nullable)

    def test_numeric_union(self):

        result = self.types.from_schema({
            "type": ["integer", "number"]
        })

        self.assertEqual(result.name, "double")

    def test_incompatible_union(self):

        result = self.types.from_schema({
            "type": ["integer", "string"]
        })

        self.assertEqual(result.name, "unknown")

    def test_temporal_schema(self):

        date = self.types.from_schema({
            "type": "string",
            "format": "date",
        })

        timestamp = self.types.from_schema({
            "type": "string",
            "format": "date-time",
        })

        self.assertEqual(date.name, "date")

        self.assertEqual(
            timestamp.name,
            "timestamp",
        )

    def test_array_schema(self):

        result = self.types.from_schema({
            "type": "array",
            "items": {
                "type": ["integer", "null"]
            }
        })

        self.assertEqual(result.name, "array")

        self.assertEqual(
            result.element_type.name,
            "long",
        )

        self.assertTrue(
            result.element_type.nullable
        )

    def test_nested_object_schema(self):

        result = self.types.from_schema(
            TEST_SCHEMA
        )

        details = result.get_field(
            "details"
        ).data_type

        name = details.get_field(
            "name"
        ).data_type

        self.assertEqual(name.name, "string")

    def test_effective_source_nullability(self):

        resolver = SchemaResolver(TEST_SCHEMA)

        field = resolver.resolve(
            "#/properties/optional_object"
            "/properties/value"
        )

        source = self.types.from_field(
            field,
            source=True,
        )

        target = self.types.from_field(
            field,
            source=False,
        )

        self.assertTrue(source.nullable)
        self.assertFalse(target.nullable)

    def test_map_schema(self):

        result = self.types.from_schema({
            "type": "object",
            "additionalProperties": {
                "type": "string"
            }
        })

        self.assertEqual(result.name, "map")
        self.assertEqual(
            result.key_type.name,
            "string",
        )

        self.assertEqual(
            result.value_type.name,
            "string",
        )

    def test_mixed_object_rejected(self):

        with self.assertRaises(CompilationError):

            self.types.from_schema({
                "type": "object",
                "properties": {
                    "id": {"type": "string"}
                },
                "additionalProperties": {
                    "type": "integer"
                },
            })

    # --------------------------------------------------
    # Literal and descriptor types
    # --------------------------------------------------

    def test_literal_types(self):

        cases = [
            (True, "boolean"),
            (12, "integer"),
            (2 ** 40, "long"),
            (1.25, "double"),
            ("123", "string"),
            (None, "null"),
        ]

        for value, expected in cases:

            with self.subTest(value=value):

                actual = self.types.from_literal(
                    value
                )

                self.assertEqual(
                    actual.name,
                    expected,
                )

    def test_literal_array(self):

        result = self.types.from_literal(
            [1, 2, None]
        )

        self.assertEqual(result.name, "array")

        self.assertEqual(
            result.element_type.name,
            "integer",
        )

        self.assertTrue(
            result.element_type.nullable
        )

    def test_large_integer_rejected(self):

        with self.assertRaises(CompilationError):

            self.types.from_literal(2 ** 64)

    def test_non_finite_literal_rejected(self):

        with self.assertRaises(CompilationError):

            self.types.from_literal(float("nan"))

    def test_decimal_descriptor(self):

        result = self.types.from_descriptor({
            "type": "decimal",
            "parameters": {
                "precision": 12,
                "scale": 2,
            }
        })

        self.assertEqual(
            result.describe(),
            "decimal(12,2)",
        )

    def test_decimal_descriptor_defaults(self):

        result = self.types.from_descriptor({
            "type": "decimal"
        })

        self.assertEqual(result.precision, 18)
        self.assertEqual(result.scale, 2)

    def test_invalid_decimal_descriptor(self):

        with self.assertRaises(CompilationError):

            self.types.decimal(5, 6)

        with self.assertRaises(CompilationError):

            self.types.decimal(39, 2)

    def test_array_descriptor(self):

        result = self.types.from_descriptor({
            "type": "array",
            "parameters": {
                "element_type": {
                    "type": "string"
                },
                "contains_null": False,
            }
        })

        self.assertEqual(
            result.element_type.name,
            "string",
        )

        self.assertFalse(
            result.element_type.nullable
        )

    def test_object_descriptor(self):

        result = self.types.from_descriptor({
            "type": "object",
            "parameters": {
                "fields": [
                    {
                        "name": "id",
                        "type": {
                            "type": "long"
                        },
                    }
                ]
            }
        })

        self.assertEqual(
            result.get_field("id").data_type.name,
            "long",
        )

    def test_missing_array_element_rejected(self):

        with self.assertRaises(CompilationError):

            self.types.from_descriptor({
                "type": "array"
            })

    def test_unknown_execution_rejected(self):

        with self.assertRaises(CompilationError):

            self.types.require_executable(
                self.types.unknown()
            )

    # --------------------------------------------------
    # Compatibility
    # --------------------------------------------------

    def test_port_type_groups(self):

        integer = self.types.primitive(
            "integer"
        )

        self.assertTrue(
            self.types.accepts(
                integer,
                ["numeric"],
            )
        )

        self.assertTrue(
            self.types.accepts(
                integer,
                ["integral"],
            )
        )

        self.assertFalse(
            self.types.accepts(
                integer,
                ["string"],
            )
        )

    def test_implicit_widening(self):

        self.assertTrue(
            self.types.is_compatible(
                self.types.primitive("integer"),
                self.types.primitive("long"),
            )
        )

        self.assertFalse(
            self.types.is_compatible(
                self.types.primitive("long"),
                self.types.primitive("double"),
            )
        )

    def test_no_implicit_string_conversion(self):

        self.assertFalse(
            self.types.is_compatible(
                self.types.primitive("string"),
                self.types.primitive("integer"),
            )
        )

    def test_explicit_cast(self):

        self.assertTrue(
            self.types.can_cast(
                self.types.primitive("string"),
                self.types.primitive("integer"),
            )
        )

    def test_nullable_compatibility(self):

        source = self.types.primitive(
            "string",
            nullable=True,
        )

        target = self.types.primitive(
            "string"
        )

        self.assertFalse(
            self.types.is_compatible(
                source,
                target,
            )
        )

    def test_array_compatibility(self):

        source = self.types.array(
            self.types.primitive("integer")
        )

        target = self.types.array(
            self.types.primitive("long")
        )

        self.assertTrue(
            self.types.is_compatible(
                source,
                target,
            )
        )

    def test_decimal_compatibility(self):

        self.assertTrue(
            self.types.is_compatible(
                self.types.decimal(10, 2),
                self.types.decimal(12, 4),
            )
        )

        self.assertFalse(
            self.types.is_compatible(
                self.types.decimal(12, 4),
                self.types.decimal(10, 2),
            )
        )

    def test_extra_object_fields_rejected(self):

        source = self.types.object([
            FieldType(
                "id",
                self.types.primitive("long"),
            ),
            FieldType(
                "extra",
                self.types.primitive("string"),
            ),
        ])

        target = self.types.object([
            FieldType(
                "id",
                self.types.primitive("long"),
            )
        ])

        self.assertFalse(
            self.types.is_compatible(
                source,
                target,
            )
        )

    # --------------------------------------------------
    # Common and numeric result types
    # --------------------------------------------------

    def test_common_numeric_type(self):

        result = self.types.common_type([
            self.types.primitive("integer"),
            self.types.primitive("long"),
        ])

        self.assertEqual(result.name, "long")

    def test_common_nullable_type(self):

        result = self.types.common_type([
            self.types.primitive("string"),
            self.types.primitive("null"),
        ])

        self.assertEqual(result.name, "string")
        self.assertTrue(result.nullable)

    def test_lossy_common_type_rejected(self):

        with self.assertRaises(CompilationError):

            self.types.common_type([
                self.types.primitive("long"),
                self.types.primitive("double"),
            ])

    def test_incompatible_common_type(self):

        with self.assertRaises(CompilationError):

            self.types.common_type([
                self.types.primitive("string"),
                self.types.primitive("integer"),
            ])

    def test_decimal_common_type(self):

        result = self.types.common_type([
            self.types.decimal(10, 2),
            self.types.decimal(12, 4),
        ])

        self.assertEqual(result.precision, 12)
        self.assertEqual(result.scale, 4)

    def test_integer_division(self):

        result = self.types.numeric_result(
            "divide",
            [
                self.types.primitive("integer"),
                self.types.primitive("integer"),
            ],
        )

        self.assertEqual(result.name, "double")
        self.assertTrue(result.nullable)

    def test_decimal_addition(self):

        result = self.types.numeric_result(
            "add",
            [
                self.types.decimal(10, 2),
                self.types.decimal(8, 3),
            ],
        )

        self.assertEqual(result.precision, 12)
        self.assertEqual(result.scale, 3)

    def test_decimal_multiplication(self):

        result = self.types.numeric_result(
            "multiply",
            [
                self.types.decimal(10, 2),
                self.types.decimal(8, 3),
            ],
        )

        self.assertEqual(result.precision, 19)
        self.assertEqual(result.scale, 5)

    def test_decimal_division(self):

        result = self.types.numeric_result(
            "divide",
            [
                self.types.decimal(10, 2),
                self.types.decimal(8, 3),
            ],
        )

        self.assertEqual(result.precision, 22)
        self.assertEqual(result.scale, 11)

    def test_decimal_precision_overflow(self):

        with self.assertRaises(CompilationError):

            self.types.numeric_result(
                "multiply",
                [
                    self.types.decimal(30, 2),
                    self.types.decimal(30, 2),
                ],
            )

    # --------------------------------------------------
    # Transformation output strategies
    # --------------------------------------------------

    def resolve_output(
        self,
        operation_id,
        inputs,
        parameters=None,
        **kwargs,
    ):

        operation = self.context.get_operation(
            operation_id,
            1,
        )

        return self.types.resolve_output_type(
            operation,
            inputs,
            parameters or {},
            **kwargs,
        )

    def test_fixed_output_type(self):

        result = self.resolve_output(
            "string.upper",
            {
                "value": [
                    self.types.primitive("string")
                ]
            },
        )

        self.assertEqual(result.name, "string")

    def test_direct_output_type(self):

        result = self.resolve_output(
            "basic.direct",
            {
                "value": [
                    self.types.primitive("long")
                ]
            },
        )

        self.assertEqual(result.name, "long")

    def test_cast_output_type(self):

        result = self.resolve_output(
            "basic.cast",
            {
                "value": [
                    self.types.primitive("string")
                ]
            },
            {
                "target_type": {
                    "type": "long"
                }
            },
        )

        self.assertEqual(result.name, "long")

    def test_coalesce_output_type(self):

        result = self.resolve_output(
            "basic.coalesce",
            {
                "values": [
                    self.types.primitive(
                        "string",
                        nullable=True,
                    ),
                    self.types.primitive("string"),
                ]
            },
        )

        self.assertEqual(result.name, "string")
        self.assertFalse(result.nullable)

    def test_array_extract_output(self):

        array = self.types.array(
            self.types.primitive("string")
        )

        result = self.resolve_output(
            "array.extract",
            {
                "value": [array],
                "index": [
                    self.types.primitive("integer")
                ],
            },
        )

        self.assertEqual(result.name, "string")
        self.assertTrue(result.nullable)

    def test_construct_array_output(self):

        result = self.resolve_output(
            "array.construct",
            {
                "values": [
                    self.types.primitive("integer"),
                    self.types.primitive("long"),
                ]
            },
        )

        self.assertEqual(result.name, "array")

        self.assertEqual(
            result.element_type.name,
            "long",
        )

    def test_construct_object_output(self):

        result = self.resolve_output(
            "structural.object",
            {
                "fields": [
                    self.types.primitive("string"),
                    self.types.primitive("long"),
                ]
            },
            metadata={
                "fields": [
                    {"field_name": "name"},
                    {"field_name": "quantity"},
                ]
            },
        )

        self.assertEqual(result.name, "object")

        self.assertEqual(
            result.get_field(
                "quantity"
            ).data_type.name,
            "long",
        )

    def test_parse_json_output(self):

        result = self.resolve_output(
            "structural.parse_json",
            {
                "value": [
                    self.types.primitive("string")
                ]
            },
            {
                "schema": {
                    "type": "object",
                    "parameters": {
                        "fields": [
                            {
                                "name": "quantity",
                                "type": {
                                    "type": "long"
                                },
                            }
                        ]
                    }
                }
            },
        )

        self.assertEqual(result.name, "object")

    def test_nested_field_output(self):

        value = self.types.from_schema({
            "type": "object",
            "properties": {
                "details": {
                    "type": "object",
                    "properties": {
                        "weight": {
                            "type": "number"
                        }
                    }
                }
            }
        })

        result = self.resolve_output(
            "structural.field",
            {"value": [value]},
            {
                "path": ["details", "weight"]
            },
        )

        self.assertEqual(result.name, "double")
        self.assertTrue(result.nullable)

    def test_numeric_output_strategy(self):

        result = self.resolve_output(
            "numeric.add",
            {
                "left": [
                    self.types.primitive("integer")
                ],
                "right": [
                    self.types.primitive("long")
                ],
            },
        )

        self.assertEqual(result.name, "long")

    def test_concat_nullability(self):

        result = self.resolve_output(
            "string.concat",
            {
                "values": [
                    self.types.primitive(
                        "string",
                        nullable=True,
                    ),
                    self.types.primitive(
                        "string",
                        nullable=True,
                    ),
                ]
            },
            {"delimiter": " "},
        )

        self.assertFalse(result.nullable)

    def test_return_null_policy(self):

        result = self.resolve_output(
            "datetime.parse_date",
            {
                "value": [
                    self.types.primitive("string")
                ]
            },
            {"format": "yyyyMMdd"},
            error_policy="return_null",
        )

        self.assertEqual(result.name, "date")
        self.assertTrue(result.nullable)

    # --------------------------------------------------
    # Spark type representations
    # --------------------------------------------------

    def test_spark_primitive_type(self):

        result = self.types.to_spark_json(
            self.types.primitive("long")
        )

        self.assertEqual(result, "long")

    def test_spark_decimal_type(self):

        result = self.types.to_spark_json(
            self.types.decimal(12, 2)
        )

        self.assertEqual(
            result,
            "decimal(12,2)",
        )

    def test_spark_array_type(self):

        result = self.types.to_spark_json(
            self.types.array(
                self.types.primitive(
                    "string",
                    nullable=True,
                )
            )
        )

        self.assertEqual(
            result,
            {
                "type": "array",
                "elementType": "string",
                "containsNull": True,
            }
        )

    def test_spark_struct_type(self):

        value = self.types.from_schema({
            "type": "object",
            "required": ["id"],
            "properties": {
                "id": {"type": "integer"}
            }
        })

        result = self.types.to_spark_json(
            value
        )

        self.assertEqual(
            result["type"],
            "struct",
        )

        self.assertEqual(
            result["fields"][0]["type"],
            "long",
        )

        self.assertFalse(
            result["fields"][0]["nullable"]
        )

    def test_raw_temporal_schema(self):

        value = self.types.primitive("date")

        self.assertEqual(
            self.types.to_spark_json(value),
            "date",
        )

        self.assertEqual(
            self.types.to_spark_json(
                value,
                raw_json=True,
            ),
            "string",
        )


# ==================================================
# SECTION 4: EXECUTION PLANNER
# ==================================================

from app.compiler.execution_planner import (
    ExecutionPlanner,
    ExecutionPlan,
    PlannedNode,
)

from app.models.mapping_config import (
    TransformationNode,
    SourceBinding,
    NodeBinding,
    LiteralBinding,
)


class TestExecutionPlanner(unittest.TestCase):

    def setUp(self):

        self.context = create_test_context()

    # --------------------------------------------------
    # Test helpers
    # --------------------------------------------------

    def source(self, pointer):

        return SourceBinding(
            kind="source",
            ref=pointer,
        )

    def reference(self, node_id):

        return NodeBinding(
            kind="node",
            ref=node_id,
        )

    def literal(self, value):

        return LiteralBinding(
            kind="literal",
            value=value,
        )

    def node(
        self,
        node_id,
        operation="basic.direct",
        bindings=None,
        target=None,
        parameters=None,
        version=1,
    ):

        definition = self.context.get_operation(
            operation,
            1,
        )

        behavior = definition["behavior"]

        return TransformationNode(
            id=node_id,
            operation=operation,
            version=version,
            bindings=bindings or {},
            parameters=parameters or {},
            null_policy=behavior[
                "default_null_policy"
            ],
            error_policy=behavior[
                "default_error_policy"
            ],
            target=target,
        )

    def direct(
        self,
        node_id,
        binding,
        target=None,
    ):

        return self.node(
            node_id,
            bindings={
                "value": [binding]
            },
            target=target,
        )

    def build(self, nodes):

        self.context.mapping_config.nodes = nodes

        return ExecutionPlanner(
            self.context
        ).build()

    def assert_plan_error(
        self,
        nodes,
        message,
    ):

        with self.assertRaises(
            CompilationError
        ) as caught:

            self.build(nodes)

        self.assertIn(
            message.lower(),
            caught.exception.message.lower(),
        )

        return caught.exception

    # --------------------------------------------------
    # Valid execution plans
    # --------------------------------------------------

    def test_single_direct_mapping(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            )
        ])

        self.assertIsInstance(
            plan,
            ExecutionPlan,
        )

        self.assertEqual(plan.node_count, 1)
        self.assertEqual(plan.target_count, 1)
        self.assertEqual(plan.intermediate_count, 0)

        self.assertEqual(
            plan.get_execution_order(),
            ("n1",),
        )

    def test_independent_mappings(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.source(
                    "#/properties/details/properties/name"
                ),
                "#/properties/details/properties/name",
            ),
        ])

        self.assertEqual(plan.node_count, 2)

        self.assertEqual(
            plan.execution_levels,
            (("n1", "n2"),),
        )

        self.assertEqual(
            plan.max_dependency_depth,
            0,
        )

    def test_sequential_chain(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.node(
                "n2",
                operation="string.trim",
                bindings={
                    "value": [
                        self.reference("n1")
                    ]
                },
            ),
            self.node(
                "n3",
                operation="string.upper",
                bindings={
                    "value": [
                        self.reference("n2")
                    ]
                },
                target="#/properties/id",
            ),
        ])

        self.assertEqual(
            plan.get_execution_order(),
            ("n1", "n2", "n3"),
        )

        self.assertEqual(
            plan.execution_levels,
            (
                ("n1",),
                ("n2",),
                ("n3",),
            ),
        )

        self.assertEqual(
            plan.intermediate_count,
            2,
        )

        self.assertEqual(
            plan.max_dependency_depth,
            2,
        )

    def test_multiple_input_dependencies(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.source(
                    "#/properties/details/properties/name"
                ),
            ),
            self.node(
                "n3",
                operation="string.concat",
                bindings={
                    "values": [
                        self.reference("n1"),
                        self.reference("n2"),
                    ]
                },
                parameters={
                    "delimiter": " "
                },
                target="#/properties/id",
            ),
        ])

        self.assertEqual(
            plan.get_node("n3").dependencies,
            ("n1", "n2"),
        )

        self.assertEqual(
            plan.execution_levels,
            (
                ("n1", "n2"),
                ("n3",),
            ),
        )

    def test_shared_intermediate_result(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.node(
                "n2",
                operation="string.upper",
                bindings={
                    "value": [
                        self.reference("n1")
                    ]
                },
                target="#/properties/id",
            ),
            self.direct(
                "n3",
                self.reference("n1"),
                "#/properties/details/properties/name",
            ),
        ])

        shared = plan.get_node("n1")

        self.assertTrue(shared.is_shared)

        self.assertEqual(
            shared.dependents,
            ("n2", "n3"),
        )

        self.assertEqual(
            plan.shared_node_count,
            1,
        )

    def test_target_node_reused_as_dependency(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.reference("n1"),
                "#/properties/details/properties/name",
            ),
        ])

        first = plan.get_node("n1")

        self.assertFalse(first.is_intermediate)
        self.assertFalse(first.is_terminal)

        self.assertEqual(plan.target_count, 2)

    def test_repeated_node_binding_preserved(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.node(
                "n2",
                operation="string.concat",
                bindings={
                    "values": [
                        self.reference("n1"),
                        self.reference("n1"),
                    ]
                },
                parameters={
                    "delimiter": "-"
                },
                target="#/properties/id",
            ),
        ])

        second = plan.get_node("n2")

        # Dependency edges are deduplicated.

        self.assertEqual(
            second.dependencies,
            ("n1",),
        )

        # Original binding occurrences are preserved.

        self.assertEqual(
            len(second.node.bindings["values"]),
            2,
        )

    def test_literal_binding(self):

        plan = self.build([
            self.direct(
                "n1",
                self.literal("Example"),
                "#/properties/id",
            )
        ])

        self.assertEqual(
            plan.required_source_fields,
            (),
        )

        self.assertEqual(
            plan.get_node("n1").dependencies,
            (),
        )

    def test_zero_input_transformation(self):

        plan = self.build([
            self.node(
                "n1",
                operation="basic.constant",
                parameters={
                    "value": "Example",
                    "value_type": {
                        "type": "string"
                    },
                },
                target="#/properties/id",
            )
        ])

        self.assertEqual(plan.node_count, 1)

        self.assertEqual(
            plan.required_source_fields,
            (),
        )

        self.assertEqual(
            plan.execution_levels,
            (("n1",),),
        )

    def test_source_fields_deduplicated(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.source("#/properties/id"),
                "#/properties/details/properties/name",
            ),
        ])

        self.assertEqual(
            plan.required_source_fields,
            ("#/properties/id",),
        )

    def test_nested_source_and_target(self):

        pointer = (
            "#/properties/details/properties/name"
        )

        plan = self.build([
            self.direct(
                "n1",
                self.source(pointer),
                pointer,
            )
        ])

        self.assertEqual(
            plan.required_source_fields,
            (pointer,),
        )

        self.assertEqual(
            plan.target_assignments[pointer],
            "n1",
        )

    def test_whole_array_mapping(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/values"),
                "#/properties/values",
            )
        ])

        self.assertEqual(
            plan.target_count,
            1,
        )

    def test_whole_object_mapping(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/details"),
                "#/properties/details",
            )
        ])

        self.assertEqual(
            plan.target_count,
            1,
        )

    def test_escaped_field_pointer(self):

        pointer = (
            "#/properties/field~1with~0symbols"
        )

        plan = self.build([
            self.direct(
                "n1",
                self.source(pointer),
                pointer,
            )
        ])

        self.assertEqual(
            plan.required_source_fields,
            (pointer,),
        )

    def test_literal_dot_field_name(self):

        pointer = "#/properties/field.with.dot"

        plan = self.build([
            self.direct(
                "n1",
                self.source(pointer),
                pointer,
            )
        ])

        self.assertEqual(
            plan.target_assignments[pointer],
            "n1",
        )

    # --------------------------------------------------
    # Node and dependency validation
    # --------------------------------------------------

    def test_empty_mapping_rejected(self):

        self.assert_plan_error(
            [],
            "no transformation nodes",
        )

    def test_duplicate_node_ids_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/details/properties/name",
            ),
        ], "duplicate transformation node ID")

    def test_missing_node_reference_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.reference("missing"),
                "#/properties/id",
            )
        ], "does not exist")

    def test_self_reference_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.reference("n1"),
                "#/properties/id",
            )
        ], "cannot consume its own output")

    def test_forward_reference_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.reference("n2"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.source("#/properties/id"),
            ),
        ], "must appear earlier")

    def test_two_node_cycle_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.reference("n2"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.reference("n1"),
            ),
        ], "circular transformation dependency")

    def test_three_node_cycle_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.reference("n3"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.reference("n1"),
            ),
            self.direct(
                "n3",
                self.reference("n2"),
            ),
        ], "circular transformation dependency")

    def test_unknown_operation_rejected(self):

        node = TransformationNode(
            id="n1",
            operation="invalid.operation",
            version=1,
            bindings={},
            target="#/properties/id",
        )

        self.assert_plan_error(
            [node],
            "unknown transformation",
        )

    def test_unknown_operation_version_rejected(self):

        node = self.node(
            "n1",
            bindings={
                "value": [
                    self.source("#/properties/id")
                ]
            },
            target="#/properties/id",
            version=999,
        )

        self.assert_plan_error(
            [node],
            "unknown transformation",
        )

    # --------------------------------------------------
    # Binding validation
    # --------------------------------------------------

    def test_unknown_input_port_rejected(self):

        node = self.node(
            "n1",
            bindings={
                "invalid_port": [
                    self.source("#/properties/id")
                ]
            },
            target="#/properties/id",
        )

        self.assert_plan_error(
            [node],
            "unknown transformation input ports",
        )

    def test_missing_required_binding_rejected(self):

        node = self.node(
            "n1",
            bindings={},
            target="#/properties/id",
        )

        self.assert_plan_error(
            [node],
            "requires at least",
        )

    def test_excess_bindings_rejected(self):

        node = self.node(
            "n1",
            bindings={
                "value": [
                    self.source("#/properties/id"),
                    self.source("#/properties/id"),
                ]
            },
            target="#/properties/id",
        )

        self.assert_plan_error(
            [node],
            "accepts at most",
        )

    def test_literal_permission_enforced(self):

        # Use a controlled registry variation to
        # test the planner's literal permission rule.

        definition = self.context.get_operation(
            "basic.direct",
            1,
        )

        definition["inputs"][0][
            "allow_literal"
        ] = False

        self.assert_plan_error([
            self.direct(
                "n1",
                self.literal("Example"),
                "#/properties/id",
            )
        ], "does not permit literal bindings")

    def test_invalid_source_pointer_rejected(self):

        error = self.assert_plan_error([
            self.direct(
                "n1",
                self.source("#/properties/missing"),
                "#/properties/id",
            )
        ], "invalid source binding")

        self.assertEqual(
            error.field_pointer,
            "#/properties/missing",
        )

        self.assertEqual(
            error.node_id,
            "n1",
        )

    def test_array_element_binding_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.source(
                    "#/properties/values/items/0"
                ),
                "#/properties/id",
            )
        ], "invalid source binding")

    # --------------------------------------------------
    # Target assignment validation
    # --------------------------------------------------

    def test_invalid_target_pointer_rejected(self):

        error = self.assert_plan_error([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/missing",
            )
        ], "invalid target assignment")

        self.assertEqual(
            error.field_pointer,
            "#/properties/missing",
        )

    def test_duplicate_target_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
            self.direct(
                "n2",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
        ], "already assigned")

    def test_parent_child_target_overlap_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.source("#/properties/details"),
                "#/properties/details",
            ),
            self.direct(
                "n2",
                self.source(
                    "#/properties/details/properties/name"
                ),
                "#/properties/details/properties/name",
            ),
        ], "overlapping target assignments")

    def test_child_parent_target_overlap_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.source(
                    "#/properties/details/properties/name"
                ),
                "#/properties/details/properties/name",
            ),
            self.direct(
                "n2",
                self.source("#/properties/details"),
                "#/properties/details",
            ),
        ], "overlapping target assignments")

    def test_sibling_target_assignments_allowed(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/details/properties/name",
            ),
            self.direct(
                "n2",
                self.source("#/properties/id"),
                "#/properties/details/properties/description",
            ),
        ])

        self.assertEqual(plan.target_count, 2)

    def test_no_target_assignments_rejected(self):

        self.assert_plan_error([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            )
        ], "no target assignments")

    # --------------------------------------------------
    # Output reachability
    # --------------------------------------------------

    def test_unused_intermediate_rejected(self):

        self.assert_plan_error([
            self.direct(
                "unused",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
        ], "do not contribute")

    def test_unused_chain_rejected(self):

        error = self.assert_plan_error([
            self.direct(
                "unused_1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "unused_2",
                self.reference("unused_1"),
            ),
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
        ], "do not contribute")

        self.assertIn(
            "unused_1",
            error.message,
        )

        self.assertIn(
            "unused_2",
            error.message,
        )

    # --------------------------------------------------
    # Execution plan interfaces
    # --------------------------------------------------

    def test_planned_node_properties(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.reference("n1"),
                "#/properties/id",
            ),
        ])

        first = plan.get_node("n1")
        second = plan.get_node("n2")

        self.assertIsInstance(
            first,
            PlannedNode,
        )

        self.assertEqual(
            first.handler_id,
            "basic.direct.v1",
        )

        self.assertEqual(
            first.execution_index,
            0,
        )

        self.assertEqual(
            second.execution_index,
            1,
        )

        self.assertTrue(first.is_intermediate)
        self.assertFalse(first.is_terminal)

        self.assertFalse(second.is_intermediate)
        self.assertTrue(second.is_terminal)

    def test_target_node_lookup(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            )
        ])

        node = plan.get_target_node(
            "#/properties/id"
        )

        self.assertEqual(
            node.node_id,
            "n1",
        )

    def test_unknown_plan_node_lookup(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            )
        ])

        with self.assertRaises(
            CompilationError
        ):

            plan.get_node("missing")

    def test_unknown_target_lookup(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            )
        ])

        with self.assertRaises(
            CompilationError
        ):

            plan.get_target_node(
                "#/properties/missing"
            )

    def test_intermediate_and_target_node_lookup(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.reference("n1"),
                "#/properties/id",
            ),
        ])

        self.assertEqual(
            tuple(
                node.node_id
                for node in plan.get_intermediate_nodes()
            ),
            ("n1",),
        )

        self.assertEqual(
            tuple(
                node.node_id
                for node in plan.get_target_nodes()
            ),
            ("n2",),
        )

    def test_shared_node_lookup(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.reference("n1"),
                "#/properties/id",
            ),
            self.direct(
                "n3",
                self.reference("n1"),
                "#/properties/details/properties/name",
            ),
        ])

        self.assertEqual(
            tuple(
                node.node_id
                for node in plan.get_shared_nodes()
            ),
            ("n1",),
        )

    def test_plan_indexes_read_only(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
                "#/properties/id",
            )
        ])

        with self.assertRaises(TypeError):

            plan.node_index["n2"] = None

        with self.assertRaises(TypeError):

            plan.target_assignments[
                "#/properties/id"
            ] = "n2"

    def test_plan_diagnostics(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.reference("n1"),
                "#/properties/id",
            ),
        ])

        result = plan.to_dict()

        self.assertEqual(
            result["node_count"],
            2,
        )

        self.assertEqual(
            result["target_count"],
            1,
        )

        self.assertEqual(
            result["intermediate_count"],
            1,
        )

        self.assertEqual(
            result["execution_order"],
            ["n1", "n2"],
        )

        self.assertEqual(
            result["execution_levels"],
            [["n1"], ["n2"]],
        )

        # Diagnostic output must be JSON serializable.

        json.dumps(result)

    def test_diagnostics_exclude_literal_values(self):

        secret = "TEST_PRIVATE_LITERAL_123"

        plan = self.build([
            self.direct(
                "n1",
                self.literal(secret),
                "#/properties/id",
            )
        ])

        serialized = json.dumps(
            plan.to_dict()
        )

        self.assertNotIn(
            secret,
            serialized,
        )

    # --------------------------------------------------
    # Determinism and larger graphs
    # --------------------------------------------------

    def test_deterministic_execution_plan(self):

        nodes = [
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.reference("n1"),
                "#/properties/id",
            ),
        ]

        first = self.build(nodes)
        second = self.build(nodes)

        self.assertEqual(
            first.to_dict(),
            second.to_dict(),
        )

    def test_configured_order_preserved(self):

        plan = self.build([
            self.direct(
                "z_node",
                self.source("#/properties/id"),
                "#/properties/id",
            ),
            self.direct(
                "a_node",
                self.source("#/properties/id"),
                "#/properties/details/properties/name",
            ),
        ])

        self.assertEqual(
            plan.get_execution_order(),
            ("z_node", "a_node"),
        )

    def test_long_transformation_chain(self):

        node_count = 1000

        nodes = [
            self.direct(
                "n0",
                self.source("#/properties/id"),
            )
        ]

        for index in range(1, node_count):

            target = (
                "#/properties/id"
                if index == node_count - 1
                else None
            )

            nodes.append(
                self.direct(
                    f"n{index}",
                    self.reference(
                        f"n{index - 1}"
                    ),
                    target,
                )
            )

        plan = self.build(nodes)

        self.assertEqual(
            plan.node_count,
            node_count,
        )

        self.assertEqual(
            plan.max_dependency_depth,
            node_count - 1,
        )

        self.assertEqual(
            plan.intermediate_count,
            node_count - 1,
        )

        self.assertEqual(
            plan.target_count,
            1,
        )

    def test_diamond_dependency_graph(self):

        plan = self.build([
            self.direct(
                "n1",
                self.source("#/properties/id"),
            ),
            self.direct(
                "n2",
                self.reference("n1"),
            ),
            self.direct(
                "n3",
                self.reference("n1"),
            ),
            self.node(
                "n4",
                operation="string.concat",
                bindings={
                    "values": [
                        self.reference("n2"),
                        self.reference("n3"),
                    ]
                },
                parameters={
                    "delimiter": " "
                },
                target="#/properties/id",
            ),
        ])

        self.assertEqual(
            plan.execution_levels,
            (
                ("n1",),
                ("n2", "n3"),
                ("n4",),
            ),
        )

        self.assertEqual(
            plan.get_node("n1").dependents,
            ("n2", "n3"),
        )

        self.assertEqual(
            plan.get_node("n4").dependencies,
            ("n2", "n3"),
        )

        self.assertEqual(
            plan.shared_node_count,
            1,
        )


# ==================================================
# SECTION 5: SEMANTIC VALIDATOR TESTS
# ==================================================

from copy import deepcopy

from app.compiler.execution_planner import (
    ExecutionPlanner,
)

from app.compiler.semantic_validator import (
    SemanticValidator,
    ValidatedExecutionPlan,
)

from app.models.mapping_config import (
    TransformationNode,
)


class TestSemanticValidator(unittest.TestCase):

    def setUp(self):

        self.source_schema = {
            "type": "object",

            "required": [
                "id",
                "name",
                "age",
                "active",
                "tags",
                "scores",
                "matrix",
                "attributes",
                "details",
                "date_text",
            ],

            "properties": {
                "id": {
                    "type": "string",
                },

                "name": {
                    "type": "string",
                },

                "age": {
                    "type": "integer",
                },

                "active": {
                    "type": "boolean",
                },

                "nickname": {
                    "type": ["string", "null"],
                },

                "amount": {
                    "type": "number",
                },

                "tags": {
                    "type": "array",

                    "items": {
                        "type": "string",
                    },
                },

                "scores": {
                    "type": "array",

                    "items": {
                        "type": "integer",
                    },
                },

                "matrix": {
                    "type": "array",

                    "items": {
                        "type": "array",

                        "items": {
                            "type": "integer",
                        },
                    },
                },

                "attributes": {
                    "type": "object",

                    "additionalProperties": {
                        "type": "string",
                    },
                },

                "details": {
                    "type": "object",

                    "required": [
                        "city",
                    ],

                    "properties": {
                        "city": {
                            "type": "string",
                        },

                        "country": {
                            "type": "string",
                        },
                    },
                },

                "date_text": {
                    "type": "string",
                    "format": "date",
                },

                "nullable_tags": {
                    "type": "array",

                    "items": {
                        "type": [
                            "string",
                            "null",
                        ],
                    },
                },

                "map_array": {
                    "type": "array",

                    "items": {
                        "type": "object",

                        "additionalProperties": {
                            "type": "string",
                        },
                    },
                },
            },
        }

        self.target_schema = {
            "type": "object",

            "required": [
                "result",
            ],

            "properties": {
                "result": {
                    "type": "string",
                },
            },
        }

    # ==============================================
    # TEST HELPERS
    # ==============================================

    def source(
        self,
        field,
        metadata=None,
    ):

        pointer = (
            field
            if field.startswith("#/")
            else f"#/properties/{field}"
        )

        return {
            "kind": "source",
            "ref": pointer,
            "metadata": metadata or {},
        }

    def reference(
        self,
        node_id,
        metadata=None,
    ):

        return {
            "kind": "node",
            "ref": node_id,
            "metadata": metadata or {},
        }

    def literal(
        self,
        value,
        metadata=None,
    ):

        return {
            "kind": "literal",
            "value": value,
            "metadata": metadata or {},
        }

    def node(
        self,
        operation,
        bindings=None,
        parameters=None,
        *,
        node_id="n1",
        target="#/properties/result",
        null_policy=None,
        error_policy=None,
    ):

        registry = load_registry(
            "transformation_registry.json"
        )

        definition = next(
            item

            for item in registry[
                "transformations"
            ]

            if item["id"] == operation
        )

        behavior = definition["behavior"]

        return TransformationNode(
            id=node_id,

            operation=operation,

            version=1,

            bindings=bindings or {},

            parameters=parameters or {},

            null_policy=(
                null_policy
                if null_policy is not None
                else behavior[
                    "default_null_policy"
                ]
            ),

            error_policy=(
                error_policy
                if error_policy is not None
                else behavior[
                    "default_error_policy"
                ]
            ),

            target=target,
        )

    def make_context(
        self,
        nodes,
        *,
        source_schema=None,
        target_schema=None,
    ):

        source_id = uuid4()

        target_id = uuid4()

        source_config = SimpleNamespace(
            source_id=source_id,

            version=1,

            schema_=deepcopy(
                source_schema
                if source_schema is not None
                else self.source_schema
            ),
        )

        target_config = SimpleNamespace(
            target_id=target_id,

            version=1,

            schema_=deepcopy(
                target_schema
                if target_schema is not None
                else self.target_schema
            ),
        )

        mapping_config = SimpleNamespace(
            source=SimpleNamespace(
                source_id=source_id,
                version=1,
            ),

            target=SimpleNamespace(
                target_id=target_id,
                version=1,
            ),

            data_type_registry_version="1.0.0",

            transformation_registry_version=(
                "1.0.0"
            ),

            nodes=list(nodes),
        )

        return CompilationContext(
            source_config=source_config,

            target_config=target_config,

            mapping_config=mapping_config,

            data_type_registry=load_registry(
                "data_type_registry.json"
            ),

            transformation_registry=load_registry(
                "transformation_registry.json"
            ),
        )

    def target_of(self, schema):

        return {
            "type": "object",

            "required": [
                "result",
            ],

            "properties": {
                "result": schema,
            },
        }

    def validate(
        self,
        nodes,
        *,
        source_schema=None,
        target_schema=None,
    ):

        context = self.make_context(
            nodes,

            source_schema=source_schema,

            target_schema=target_schema,
        )

        plan = ExecutionPlanner(
            context
        ).build()

        return SemanticValidator(
            context
        ).validate(plan)

    def assert_semantic_error(
        self,
        nodes,
        *,
        target_schema=None,
        source_schema=None,
    ):

        with self.assertRaises(
            CompilationError
        ) as caught:

            self.validate(
                nodes,

                target_schema=target_schema,

                source_schema=source_schema,
            )

        self.assertEqual(
            caught.exception.stage,
            "semantic_validation",
        )

        return caught.exception

    # ==============================================
    # BASIC VALIDATION AND PLAN CONTRACT
    # ==============================================

    def test_single_direct_mapping(self):

        node = self.node(
            "basic.direct",

            {
                "value": [
                    self.source("id"),
                ],
            },
        )

        result = self.validate([node])

        self.assertIsInstance(
            result,
            ValidatedExecutionPlan,
        )

        self.assertEqual(
            result.node_count,
            1,
        )

        self.assertEqual(
            result.target_count,
            1,
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_source_type_index(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        self.assertEqual(
            result.source_types[
                "#/properties/id"
            ].name,

            "string",
        )

    def test_target_type_index(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        self.assertEqual(
            result.target_types[
                "#/properties/result"
            ].name,

            "string",
        )

    def test_validated_node_lookup(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        node = result.get_node("n1")

        self.assertEqual(
            node.node_id,
            "n1",
        )

        self.assertEqual(
            node.handler_id,
            "basic.direct.v1",
        )

        self.assertEqual(
            node.operation,
            "basic.direct",
        )

    def test_unknown_validated_node_rejected(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        with self.assertRaises(
            CompilationError
        ):

            result.get_node("missing")

    def test_read_only_node_index(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        with self.assertRaises(TypeError):

            result.node_index["another"] = (
                result.nodes[0]
            )

    def test_plan_identity_mismatch(self):

        node = self.node(
            "basic.direct",

            {
                "value": [
                    self.source("id"),
                ],
            },
        )

        context = self.make_context([node])

        plan = ExecutionPlanner(
            context
        ).build()

        context.mapping_config.nodes = [
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("name"),
                    ],
                },
            ),
        ]

        with self.assertRaises(
            CompilationError
        ) as caught:

            SemanticValidator(
                context
            ).validate(plan)

        self.assertEqual(
            caught.exception.stage,
            "semantic_validation",
        )

    # ==============================================
    # TYPE PROPAGATION
    # ==============================================

    def test_string_transformation_chain(self):

        nodes = [
            self.node(
                "string.trim",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                node_id="trim",

                target=None,
            ),

            self.node(
                "string.upper",

                {
                    "value": [
                        self.reference("trim"),
                    ],
                },

                node_id="upper",
            ),
        ]

        result = self.validate(nodes)

        self.assertEqual(
            result.get_output_type("trim").name,
            "string",
        )

        self.assertEqual(
            result.get_output_type("upper").name,
            "string",
        )

        self.assertEqual(
            result.get_node(
                "upper"
            ).get_input_types("value")[0].name,

            "string",
        )

    def test_numeric_transformation_chain(self):

        nodes = [
            self.node(
                "numeric.add",

                {
                    "left": [
                        self.source("age"),
                    ],

                    "right": [
                        self.literal(10),
                    ],
                },

                node_id="addition",

                target=None,
            ),

            self.node(
                "numeric.multiply",

                {
                    "left": [
                        self.reference(
                            "addition"
                        ),
                    ],

                    "right": [
                        self.literal(2),
                    ],
                },

                node_id="multiplication",
            ),
        ]

        result = self.validate(
            nodes,

            target_schema=self.target_of({
                "type": "integer",
            }),
        )

        self.assertEqual(
            result.get_output_type(
                "addition"
            ).name,

            "long",
        )

        self.assertEqual(
            result.get_output_type(
                "multiplication"
            ).name,

            "long",
        )

    def test_invalid_string_input(self):

        self.assert_semantic_error([
            self.node(
                "string.upper",

                {
                    "value": [
                        self.source("age"),
                    ],
                },
            ),
        ])

    def test_invalid_numeric_input(self):

        self.assert_semantic_error(
            [
                self.node(
                    "numeric.add",

                    {
                        "left": [
                            self.source("name"),
                        ],

                        "right": [
                            self.literal(5),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "integer",
            }),
        )

    def test_invalid_boolean_input(self):

        self.assert_semantic_error(
            [
                self.node(
                    "logical.not",

                    {
                        "value": [
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

    def test_incompatible_target_type(self):

        self.assert_semantic_error([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("age"),
                    ],
                },
            ),
        ])

    def test_incompatible_chain_output(self):

        nodes = [
            self.node(
                "string.length",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                node_id="length",

                target=None,
            ),

            self.node(
                "string.upper",

                {
                    "value": [
                        self.reference("length"),
                    ],
                },

                node_id="upper",
            ),
        ]

        error = self.assert_semantic_error(
            nodes
        )

        self.assertEqual(
            error.node_id,
            "upper",
        )

    def test_nested_source_binding(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source(
                            "#/properties/details"
                            "/properties/city"
                        ),
                    ],
                },
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_temporal_source_is_raw_string(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("date_text"),
                    ],
                },
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_explicit_date_parsing(self):

        result = self.validate(
            [
                self.node(
                    "datetime.parse_date",

                    {
                        "value": [
                            self.source(
                                "date_text"
                            ),
                        ],
                    },

                    {
                        "format": "yyyy-MM-dd",
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "string",
                "format": "date",
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "date",
        )

    # ==============================================
    # PARAMETER VALIDATION
    # ==============================================

    def test_parameter_default_materialized(self):

        node = self.node(
            "string.concat",

            {
                "values": [
                    self.source("id"),
                    self.source("name"),
                ],
            },
        )

        result = self.validate([node])

        self.assertEqual(
            result.nodes[0].parameters[
                "delimiter"
            ],

            " ",
        )

    def test_original_parameters_unchanged(self):

        node = self.node(
            "string.concat",

            {
                "values": [
                    self.source("id"),
                    self.source("name"),
                ],
            },
        )

        original = deepcopy(
            node.parameters
        )

        self.validate([node])

        self.assertEqual(
            node.parameters,
            original,
        )

    def test_explicit_parameter_preserved(self):

        result = self.validate([
            self.node(
                "string.concat",

                {
                    "values": [
                        self.source("id"),
                        self.source("name"),
                    ],
                },

                {
                    "delimiter": "-",
                },
            ),
        ])

        self.assertEqual(
            result.nodes[0].parameters[
                "delimiter"
            ],

            "-",
        )

    def test_missing_required_parameter(self):

        self.assert_semantic_error([
            self.node(
                "string.substring",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                {
                    "start": 1,
                },
            ),
        ])

    def test_unknown_parameter_rejected(self):

        self.assert_semantic_error([
            self.node(
                "string.upper",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                {
                    "unexpected": True,
                },
            ),
        ])

    def test_invalid_parameter_type(self):

        self.assert_semantic_error([
            self.node(
                "string.concat",

                {
                    "values": [
                        self.source("id"),
                        self.source("name"),
                    ],
                },

                {
                    "delimiter": 10,
                },
            ),
        ])

    def test_parameter_minimum_violation(self):

        self.assert_semantic_error([
            self.node(
                "string.substring",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                {
                    "start": 0,
                    "length": 3,
                },
            ),
        ])

    def test_invalid_descriptor_parameter(self):

        self.assert_semantic_error([
            self.node(
                "basic.cast",

                {
                    "value": [
                        self.source("age"),
                    ],
                },

                {
                    "target_type": {
                        "type": "unsupported",
                    },
                },
            ),
        ])

    # ==============================================
    # POLICY VALIDATION
    # ==============================================

    def test_invalid_null_policy(self):

        self.assert_semantic_error([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },

                null_policy="unsupported",
            ),
        ])

    def test_invalid_error_policy(self):

        self.assert_semantic_error([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },

                error_policy="unsupported",
            ),
        ])

    # ==============================================
    # BINDING METADATA VALIDATION
    # ==============================================

    def test_unexpected_binding_metadata(self):

        self.assert_semantic_error([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source(
                            "id",

                            {
                                "unexpected": True,
                            },
                        ),
                    ],
                },
            ),
        ])

    def test_required_binding_metadata(self):

        self.assert_semantic_error([
            self.node(
                "structural.object",

                {
                    "fields": [
                        self.source("name"),
                    ],
                },
            ),
        ])

    def test_invalid_binding_metadata_type(self):

        self.assert_semantic_error([
            self.node(
                "structural.object",

                {
                    "fields": [
                        self.source(
                            "name",

                            {
                                "field_name": 10,
                            },
                        ),
                    ],
                },
            ),
        ])

    # ==============================================
    # CONSTRAINT 1: ALLOWED CAST
    # ==============================================

    def test_allowed_explicit_cast(self):

        result = self.validate([
            self.node(
                "basic.cast",

                {
                    "value": [
                        self.source("age"),
                    ],
                },

                {
                    "target_type": {
                        "type": "string",
                    },
                },
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_disallowed_explicit_cast(self):

        self.assert_semantic_error([
            self.node(
                "basic.cast",

                {
                    "value": [
                        self.source("tags"),
                    ],
                },

                {
                    "target_type": {
                        "type": "string",
                    },
                },
            ),
        ])

    # ==============================================
    # CONSTRAINT 2: LITERAL MATCHES TYPE
    # ==============================================

    def test_valid_constant(self):

        result = self.validate([
            self.node(
                "basic.constant",

                parameters={
                    "value": "hello",

                    "value_type": {
                        "type": "string",
                    },
                },
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_invalid_constant_type(self):

        self.assert_semantic_error([
            self.node(
                "basic.constant",

                parameters={
                    "value": 123,

                    "value_type": {
                        "type": "string",
                    },
                },
            ),
        ])

    def test_boolean_is_not_integer_constant(self):

        self.assert_semantic_error(
            [
                self.node(
                    "basic.constant",

                    parameters={
                        "value": True,

                        "value_type": {
                            "type": "integer",
                        },
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "integer",
            }),
        )

    def test_integer_constant_overflow(self):

        self.assert_semantic_error(
            [
                self.node(
                    "basic.constant",

                    parameters={
                        "value": 2 ** 31,

                        "value_type": {
                            "type": "integer",
                        },
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "integer",
            }),
        )

    def test_valid_integer_constant(self):

        result = self.validate(
            [
                self.node(
                    "basic.constant",

                    parameters={
                        "value": 42,

                        "value_type": {
                            "type": "integer",
                        },
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "integer",
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "integer",
        )

    # ==============================================
    # CONSTRAINT 3: COMMON TYPE
    # ==============================================

    def test_compatible_comparison(self):

        result = self.validate(
            [
                self.node(
                    "logical.gt",

                    {
                        "left": [
                            self.source("age"),
                        ],

                        "right": [
                            self.literal(18),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "boolean",
        )

    def test_incompatible_comparison(self):

        self.assert_semantic_error(
            [
                self.node(
                    "logical.eq",

                    {
                        "left": [
                            self.source("age"),
                        ],

                        "right": [
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

    # ==============================================
    # CONSTRAINT 4: TYPED UNIQUE MAPPING ENTRIES
    # ==============================================

    def value_map_node(
        self,
        entries,
        **extra_parameters,
    ):

        return self.node(
            "logical.value_map",

            {
                "value": [
                    self.source("name"),
                ],
            },

            {
                "entries": entries,

                "output_type": {
                    "type": "string",
                },

                **extra_parameters,
            },
        )

    def test_valid_value_mapping(self):

        result = self.validate([
            self.value_map_node(
                [
                    {
                        "key": "A",
                        "value": "Active",
                    },

                    {
                        "key": "I",
                        "value": "Inactive",
                    },
                ],

                fallback="Unknown",
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_duplicate_value_mapping_keys(self):

        self.assert_semantic_error([
            self.value_map_node([
                {
                    "key": "A",
                    "value": "Active",
                },

                {
                    "key": "A",
                    "value": "Another",
                },
            ]),
        ])

    def test_invalid_value_mapping_key_type(self):

        self.assert_semantic_error([
            self.value_map_node([
                {
                    "key": 1,
                    "value": "Active",
                },
            ]),
        ])

    def test_invalid_value_mapping_output_type(self):

        self.assert_semantic_error([
            self.value_map_node([
                {
                    "key": "A",
                    "value": 123,
                },
            ]),
        ])

    def test_invalid_value_mapping_fallback(self):

        self.assert_semantic_error([
            self.value_map_node(
                [
                    {
                        "key": "A",
                        "value": "Active",
                    },
                ],

                fallback=False,
            ),
        ])

    # ==============================================
    # CONSTRAINT 5: LIST MATCHES INPUT
    # ==============================================

    def test_valid_membership_list(self):

        result = self.validate(
            [
                self.node(
                    "logical.in",

                    {
                        "value": [
                            self.source("name"),
                        ],
                    },

                    {
                        "values": [
                            "Alice",
                            "Bob",
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "boolean",
        )

    def test_invalid_membership_list(self):

        self.assert_semantic_error(
            [
                self.node(
                    "logical.in",

                    {
                        "value": [
                            self.source("name"),
                        ],
                    },

                    {
                        "values": [
                            "Alice",
                            100,
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

    # ==============================================
    # CONSTRAINT 6: EQUALITY COMPARABLE ELEMENT
    # ==============================================

    def test_valid_array_distinct(self):

        result = self.validate(
            [
                self.node(
                    "array.distinct",

                    {
                        "value": [
                            self.source("tags"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "string",
                },
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "array",
        )

    def test_noncomparable_array_element(self):

        self.assert_semantic_error(
            [
                self.node(
                    "array.distinct",

                    {
                        "value": [
                            self.source(
                                "map_array"
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "object",

                    "additionalProperties": {
                        "type": "string",
                    },
                },
            }),
        )

    # ==============================================
    # CONSTRAINT 7: ORDERABLE ELEMENT
    # ==============================================

    def test_valid_array_sort(self):

        result = self.validate(
            [
                self.node(
                    "array.sort",

                    {
                        "value": [
                            self.source("scores"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "integer",
                },
            }),
        )

        self.assertEqual(
            result.get_output_type(
                "n1"
            ).element_type.name,

            "long",
        )

    def test_nonorderable_array_element(self):

        self.assert_semantic_error(
            [
                self.node(
                    "array.sort",

                    {
                        "value": [
                            self.source("matrix"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "array",

                    "items": {
                        "type": "integer",
                    },
                },
            }),
        )

    # ==============================================
    # CONSTRAINT 8: ARRAY ELEMENT TYPE
    # ==============================================

    def test_valid_array_join(self):

        result = self.validate([
            self.node(
                "array.join",

                {
                    "value": [
                        self.source("tags"),
                    ],
                },

                {
                    "delimiter": ",",
                },
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )

    def test_invalid_array_join_element(self):

        self.assert_semantic_error([
            self.node(
                "array.join",

                {
                    "value": [
                        self.source("scores"),
                    ],
                },
            ),
        ])

    def test_valid_array_flatten(self):

        result = self.validate(
            [
                self.node(
                    "array.flatten",

                    {
                        "value": [
                            self.source("matrix"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "integer",
                },
            }),
        )

        output = result.get_output_type(
            "n1"
        )

        self.assertEqual(
            output.name,
            "array",
        )

        self.assertEqual(
            output.element_type.name,
            "long",
        )

    def test_invalid_array_flatten(self):

        self.assert_semantic_error(
            [
                self.node(
                    "array.flatten",

                    {
                        "value": [
                            self.source("tags"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "string",
                },
            }),
        )

    # ==============================================
    # CONSTRAINT 9: ELEMENT COMPATIBLE
    # ==============================================

    def test_valid_array_contains(self):

        result = self.validate(
            [
                self.node(
                    "array.contains",

                    {
                        "value": [
                            self.source("tags"),
                        ],

                        "element": [
                            self.literal("test"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "boolean",
        )

    def test_invalid_array_contains_element(self):

        self.assert_semantic_error(
            [
                self.node(
                    "array.contains",

                    {
                        "value": [
                            self.source("tags"),
                        ],

                        "element": [
                            self.literal(10),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "boolean",
            }),
        )

    # ==============================================
    # CONSTRAINT 10: UNIQUE BINDING NAMES
    # ==============================================

    def test_valid_object_construction(self):

        result = self.validate(
            [
                self.node(
                    "structural.object",

                    {
                        "fields": [
                            self.source(
                                "name",

                                {
                                    "field_name": (
                                        "fullName"
                                    ),
                                },
                            ),

                            self.source(
                                "age",

                                {
                                    "field_name": (
                                        "age"
                                    ),
                                },
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "object",

                "required": [
                    "fullName",
                    "age",
                ],

                "properties": {
                    "fullName": {
                        "type": "string",
                    },

                    "age": {
                        "type": "integer",
                    },
                },
            }),
        )

        output = result.get_output_type(
            "n1"
        )

        self.assertEqual(
            output.name,
            "object",
        )

        self.assertEqual(
            len(output.fields),
            2,
        )

    def test_duplicate_object_field_names(self):

        self.assert_semantic_error([
            self.node(
                "structural.object",

                {
                    "fields": [
                        self.source(
                            "name",

                            {
                                "field_name": "x",
                            },
                        ),

                        self.source(
                            "id",

                            {
                                "field_name": "x",
                            },
                        ),
                    ],
                },
            ),
        ])

    # ==============================================
    # CONSTRAINT 11: EQUAL OCCURRENCES
    # ==============================================

    def map_target(self):

        return self.target_of({
            "type": "object",

            "additionalProperties": {
                "type": "string",
            },
        })

    def test_valid_map_construction(self):

        result = self.validate(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.literal("a"),
                            self.literal("b"),
                        ],

                        "values": [
                            self.source("id"),
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "map",
        )

    def test_unequal_map_occurrences(self):

        self.assert_semantic_error(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.literal("a"),
                            self.literal("b"),
                        ],

                        "values": [
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

    # ==============================================
    # CONSTRAINT 12: NON-NULL UNIQUE MAP KEYS
    # ==============================================

    def test_duplicate_literal_map_keys(self):

        self.assert_semantic_error(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.literal("a"),
                            self.literal("a"),
                        ],

                        "values": [
                            self.source("id"),
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

    def test_duplicate_dynamic_map_keys(self):

        self.assert_semantic_error(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.source("id"),
                            self.source("id"),
                        ],

                        "values": [
                            self.source("id"),
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

    def test_null_map_key_rejected(self):

        self.assert_semantic_error(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.literal(None),
                        ],

                        "values": [
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

    def test_dynamic_map_key_runtime_check(self):

        result = self.validate(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.source("id"),
                            self.source("name"),
                        ],

                        "values": [
                            self.literal("x"),
                            self.literal("y"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

        kinds = {
            check.kind

            for check in result.runtime_checks
        }

        self.assertIn(
            "non_null_unique_map_keys",
            kinds,
        )

    def test_static_map_no_dynamic_key_check(self):

        result = self.validate(
            [
                self.node(
                    "structural.map",

                    {
                        "keys": [
                            self.literal("a"),
                        ],

                        "values": [
                            self.source("name"),
                        ],
                    },
                ),
            ],

            target_schema=self.map_target(),
        )

        kinds = {
            check.kind

            for check in result.runtime_checks
        }

        self.assertNotIn(
            "non_null_unique_map_keys",
            kinds,
        )

    # ==============================================
    # CONSTRAINT 13: PARAMETER TYPE IN
    # ==============================================

    def test_valid_parse_json_descriptor(self):

        result = self.validate(
            [
                self.node(
                    "structural.parse_json",

                    {
                        "value": [
                            self.source("name"),
                        ],
                    },

                    {
                        "schema": {
                            "type": "array",

                            "parameters": {
                                "element_type": {
                                    "type": (
                                        "string"
                                    ),
                                },

                                "contains_null": (
                                    False
                                ),
                            },
                        },
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "string",
                },
            }),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "array",
        )

    def test_invalid_parse_json_descriptor(self):

        self.assert_semantic_error([
            self.node(
                "structural.parse_json",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                {
                    "schema": {
                        "type": "string",
                    },
                },
            ),
        ])

    # ==============================================
    # NULLABILITY AND RUNTIME CHECKS
    # ==============================================

    def test_nonnullable_source_to_target(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        self.assertFalse(
            result.get_output_type(
                "n1"
            ).nullable
        )

        self.assertEqual(
            result.runtime_check_count,
            0,
        )

    def test_nullable_source_to_nonnullable_target(
        self,
    ):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("nickname"),
                    ],
                },
            ),
        ])

        self.assertTrue(
            result.get_output_type(
                "n1"
            ).nullable
        )

        self.assertIn(
            "target_nullability",

            {
                check.kind

                for check in result.runtime_checks
            },
        )

    def test_nullable_source_to_nullable_target(
        self,
    ):

        result = self.validate(
            [
                self.node(
                    "basic.direct",

                    {
                        "value": [
                            self.source(
                                "nickname"
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": [
                    "string",
                    "null",
                ],
            }),
        )

        self.assertNotIn(
            "target_nullability",

            {
                check.kind

                for check in result.runtime_checks
            },
        )

    def test_null_only_nonnullable_target_rejected(
        self,
    ):

        self.assert_semantic_error([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.literal(None),
                    ],
                },
            ),
        ])

    def test_coalesce_removes_nullability(self):

        result = self.validate([
            self.node(
                "basic.coalesce",

                {
                    "values": [
                        self.source("nickname"),

                        self.literal(
                            "Unknown"
                        ),
                    ],
                },
            ),
        ])

        self.assertFalse(
            result.get_output_type(
                "n1"
            ).nullable
        )

    def test_return_null_policy_runtime_check(
        self,
    ):

        result = self.validate([
            self.node(
                "basic.cast",

                {
                    "value": [
                        self.source("age"),
                    ],
                },

                {
                    "target_type": {
                        "type": "string",
                    },
                },

                error_policy="return_null",
            ),
        ])

        self.assertTrue(
            result.get_output_type(
                "n1"
            ).nullable
        )

        self.assertIn(
            "target_nullability",

            {
                check.kind

                for check in result.runtime_checks
            },
        )

    def test_floating_point_runtime_check(self):

        result = self.validate(
            [
                self.node(
                    "basic.direct",

                    {
                        "value": [
                            self.source("amount"),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "number",
            }),
        )

        self.assertIn(
            "finite_json_numbers",

            {
                check.kind

                for check in result.runtime_checks
            },
        )

    def test_nullable_array_element_runtime_check(
        self,
    ):

        result = self.validate(
            [
                self.node(
                    "basic.direct",

                    {
                        "value": [
                            self.source(
                                "nullable_tags"
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "array",

                "items": {
                    "type": "string",
                },
            }),
        )

        self.assertIn(
            "target_nullability",

            {
                check.kind

                for check in result.runtime_checks
            },
        )

    # ==============================================
    # REQUIRED TARGET FIELD COVERAGE
    # ==============================================

    def coverage_schema(self):

        return {
            "type": "object",

            "required": [
                "id",
                "name",
            ],

            "properties": {
                "id": {
                    "type": "string",
                },

                "name": {
                    "type": "object",

                    "required": [
                        "given",
                        "family",
                    ],

                    "properties": {
                        "given": {
                            "type": "string",
                        },

                        "family": {
                            "type": "string",
                        },

                        "middle": {
                            "type": "string",
                        },
                    },
                },

                "address": {
                    "type": "object",

                    "required": [
                        "city",
                        "country",
                    ],

                    "properties": {
                        "city": {
                            "type": "string",
                        },

                        "country": {
                            "type": "string",
                        },
                    },
                },
            },
        }

    def coverage_nodes(self):

        return [
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },

                node_id="id",

                target="#/properties/id",
            ),

            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                node_id="given",

                target=(
                    "#/properties/name"
                    "/properties/given"
                ),
            ),

            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                node_id="family",

                target=(
                    "#/properties/name"
                    "/properties/family"
                ),
            ),
        ]

    def test_complete_required_target_coverage(
        self,
    ):

        result = self.validate(
            self.coverage_nodes(),

            target_schema=(
                self.coverage_schema()
            ),
        )

        self.assertEqual(
            result.target_count,
            3,
        )

    def test_missing_required_root_field(self):

        nodes = self.coverage_nodes()[1:]

        self.assert_semantic_error(
            nodes,

            target_schema=(
                self.coverage_schema()
            ),
        )

    def test_missing_required_nested_field(self):

        nodes = self.coverage_nodes()[:2]

        error = self.assert_semantic_error(
            nodes,

            target_schema=(
                self.coverage_schema()
            ),
        )

        self.assertEqual(
            error.field_pointer,

            "#/properties/name"
            "/properties/family",
        )

    def test_missing_required_object(self):

        nodes = self.coverage_nodes()[:1]

        self.assert_semantic_error(
            nodes,

            target_schema=(
                self.coverage_schema()
            ),
        )

    def test_unmapped_optional_object_allowed(
        self,
    ):

        result = self.validate(
            self.coverage_nodes(),

            target_schema=(
                self.coverage_schema()
            ),
        )

        self.assertFalse(
            any(
                pointer.startswith(
                    "#/properties/address"
                )

                for pointer
                in result.target_types
            )
        )

    def test_partial_optional_object_rejected(
        self,
    ):

        nodes = self.coverage_nodes()

        nodes.append(
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.literal("Vizag"),
                    ],
                },

                node_id="city",

                target=(
                    "#/properties/address"
                    "/properties/city"
                ),
            )
        )

        error = self.assert_semantic_error(
            nodes,

            target_schema=(
                self.coverage_schema()
            ),
        )

        self.assertEqual(
            error.field_pointer,

            "#/properties/address"
            "/properties/country",
        )

    def test_complete_optional_object_allowed(
        self,
    ):

        nodes = self.coverage_nodes()

        nodes.extend([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.literal("Vizag"),
                    ],
                },

                node_id="city",

                target=(
                    "#/properties/address"
                    "/properties/city"
                ),
            ),

            self.node(
                "basic.direct",

                {
                    "value": [
                        self.literal("India"),
                    ],
                },

                node_id="country",

                target=(
                    "#/properties/address"
                    "/properties/country"
                ),
            ),
        ])

        result = self.validate(
            nodes,

            target_schema=(
                self.coverage_schema()
            ),
        )

        self.assertEqual(
            result.target_count,
            5,
        )

    def test_whole_object_assignment(self):

        result = self.validate(
            [
                self.node(
                    "basic.direct",

                    {
                        "value": [
                            self.source(
                                "details"
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of(
                deepcopy(
                    self.source_schema[
                        "properties"
                    ]["details"]
                )
            ),
        )

        self.assertEqual(
            result.get_output_type("n1").name,
            "object",
        )

    def test_whole_object_missing_required_field(
        self,
    ):

        self.assert_semantic_error(
            [
                self.node(
                    "basic.direct",

                    {
                        "value": [
                            self.source(
                                "details"
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "object",

                "required": [
                    "city",
                    "postalCode",
                ],

                "properties": {
                    "city": {
                        "type": "string",
                    },

                    "country": {
                        "type": "string",
                    },

                    "postalCode": {
                        "type": "string",
                    },
                },
            }),
        )

    def test_whole_object_extra_fields_rejected(
        self,
    ):

        self.assert_semantic_error(
            [
                self.node(
                    "basic.direct",

                    {
                        "value": [
                            self.source(
                                "details"
                            ),
                        ],
                    },
                ),
            ],

            target_schema=self.target_of({
                "type": "object",

                "required": [
                    "city",
                ],

                "properties": {
                    "city": {
                        "type": "string",
                    },
                },
            }),
        )

    # ==============================================
    # REGISTRY COVERAGE
    # ==============================================

    def test_all_registry_constraints_supported(
        self,
    ):

        registry = load_registry(
            "transformation_registry.json"
        )

        actual_rules = {
            constraint["rule"]

            for operation
            in registry["transformations"]

            if operation.get("enabled", False)

            for constraint
            in operation.get(
                "constraints",
                [],
            )
        }

        self.assertEqual(
            len(actual_rules),
            13,
        )

        self.assertEqual(
            actual_rules,

            SemanticValidator
            .SUPPORTED_CONSTRAINT_RULES,
        )

    def test_unknown_registry_constraint_rejected(
        self,
    ):

        context = self.make_context([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        operation = context.get_operation(
            "basic.direct",
            1,
        )

        operation["constraints"].append({
            "rule": "unknown_constraint",
        })

        plan = ExecutionPlanner(
            context
        ).build()

        with self.assertRaises(
            CompilationError
        ) as caught:

            SemanticValidator(
                context
            ).validate(plan)

        self.assertEqual(
            caught.exception.stage,
            "semantic_validation",
        )

    # ==============================================
    # DIAGNOSTICS AND ERROR CONTEXT
    # ==============================================

    def test_error_contains_node_context(self):

        error = self.assert_semantic_error([
            self.node(
                "string.upper",

                {
                    "value": [
                        self.source("age"),
                    ],
                },

                node_id="invalid_node",
            ),
        ])

        self.assertEqual(
            error.node_id,
            "invalid_node",
        )

        self.assertEqual(
            error.operation,
            "string.upper",
        )

    def test_target_error_contains_pointer(self):

        error = self.assert_semantic_error([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("age"),
                    ],
                },
            ),
        ])

        self.assertEqual(
            error.field_pointer,

            "#/properties/result",
        )

    def test_plan_diagnostics(self):

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source("id"),
                    ],
                },
            ),
        ])

        diagnostics = result.to_dict()

        self.assertEqual(
            diagnostics["node_count"],
            1,
        )

        self.assertEqual(
            diagnostics["target_count"],
            1,
        )

        self.assertEqual(
            len(diagnostics["nodes"]),
            1,
        )

        self.assertEqual(
            diagnostics["nodes"][0][
                "operation"
            ],

            "basic.direct",
        )

    def test_diagnostics_exclude_literal_values(
        self,
    ):

        sensitive_value = (
            "TEST_PRIVATE_LITERAL_12345"
        )

        result = self.validate([
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.literal(
                            sensitive_value
                        ),
                    ],
                },
            ),
        ])

        diagnostics = json.dumps(
            result.to_dict()
        )

        self.assertNotIn(
            sensitive_value,
            diagnostics,
        )

    def test_deterministic_semantic_validation(
        self,
    ):

        nodes = [
            self.node(
                "string.trim",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                node_id="trim",

                target=None,
            ),

            self.node(
                "string.upper",

                {
                    "value": [
                        self.reference("trim"),
                    ],
                },

                node_id="upper",
            ),
        ]

        first = self.validate(nodes)

        second = self.validate(nodes)

        self.assertEqual(
            first.to_dict(),
            second.to_dict(),
        )

    # ==============================================
    # END-TO-END SEMANTIC INTEGRATION
    # ==============================================

    def test_patient_normalization_mapping(self):

        source_schema = {
            "type": "object",

            "required": [
                "patientId",
                "identity",
            ],

            "properties": {
                "patientId": {
                    "type": "string",
                },

                "identity": {
                    "type": "object",

                    "required": [
                        "firstName",
                        "lastName",
                    ],

                    "properties": {
                        "firstName": {
                            "type": "string",
                        },

                        "lastName": {
                            "type": "string",
                        },
                    },
                },
            },
        }

        target_schema = {
            "type": "object",

            "required": [
                "patientId",
                "name",
            ],

            "properties": {
                "patientId": {
                    "type": "string",
                },

                "name": {
                    "type": "object",

                    "required": [
                        "given",
                        "family",
                    ],

                    "properties": {
                        "given": {
                            "type": "string",
                        },

                        "family": {
                            "type": "string",
                        },
                    },
                },
            },
        }

        nodes = [
            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source(
                            "patientId"
                        ),
                    ],
                },

                node_id="patient_id",

                target=(
                    "#/properties/patientId"
                ),
            ),

            self.node(
                "string.concat",

                {
                    "values": [
                        self.source(
                            "#/properties/identity"
                            "/properties/firstName"
                        ),

                        self.source(
                            "#/properties/identity"
                            "/properties/lastName"
                        ),
                    ],
                },

                {
                    "delimiter": " ",
                },

                node_id="given_name",

                null_policy="skip",

                target=(
                    "#/properties/name"
                    "/properties/given"
                ),
            ),

            self.node(
                "basic.direct",

                {
                    "value": [
                        self.source(
                            "#/properties/identity"
                            "/properties/lastName"
                        ),
                    ],
                },

                node_id="family_name",

                target=(
                    "#/properties/name"
                    "/properties/family"
                ),
            ),
        ]

        result = self.validate(
            nodes,

            source_schema=source_schema,

            target_schema=target_schema,
        )

        self.assertEqual(
            result.node_count,
            3,
        )

        self.assertEqual(
            result.target_count,
            3,
        )

        self.assertEqual(
            len(result.source_types),
            3,
        )

        for node in result.nodes:

            self.assertEqual(
                node.output_type.name,
                "string",
            )

    def test_branching_transformation_graph(self):

        target_schema = {
            "type": "object",

            "required": [
                "upperName",
                "lowerName",
            ],

            "properties": {
                "upperName": {
                    "type": "string",
                },

                "lowerName": {
                    "type": "string",
                },
            },
        }

        nodes = [
            self.node(
                "string.trim",

                {
                    "value": [
                        self.source("name"),
                    ],
                },

                node_id="trim",

                target=None,
            ),

            self.node(
                "string.upper",

                {
                    "value": [
                        self.reference("trim"),
                    ],
                },

                node_id="upper",

                target=(
                    "#/properties/upperName"
                ),
            ),

            self.node(
                "string.lower",

                {
                    "value": [
                        self.reference("trim"),
                    ],
                },

                node_id="lower",

                target=(
                    "#/properties/lowerName"
                ),
            ),
        ]

        result = self.validate(
            nodes,

            target_schema=target_schema,
        )

        self.assertEqual(
            result.node_count,
            3,
        )

        self.assertEqual(
            result.target_count,
            2,
        )

        self.assertEqual(
            result.get_node(
                "upper"
            ).get_input_types("value")[0],

            result.get_output_type("trim"),
        )

        self.assertEqual(
            result.get_node(
                "lower"
            ).get_input_types("value")[0],

            result.get_output_type("trim"),
        )

    def test_conditional_transformation(self):

        result = self.validate([
            self.node(
                "logical.if_else",

                {
                    "condition": [
                        self.source("active"),
                    ],

                    "true_value": [
                        self.literal("Active"),
                    ],

                    "false_value": [
                        self.literal("Inactive"),
                    ],
                },
            ),
        ])

        self.assertEqual(
            result.get_output_type("n1").name,
            "string",
        )


# ==================================================
# SECTION 6: CONFIGURATION RESOLVER TESTS
# ==================================================

from datetime import datetime, timezone
from unittest.mock import Mock, patch

from botocore.exceptions import (
    ClientError,
    EndpointConnectionError,
)

from app.compiler.configuration_resolver import (
    ConfigurationResolver,
    resolve_compilation_context,
)

from app.models.source_config import SourceConfig
from app.models.target_config import TargetConfig
from app.models.mapping_config import MappingConfig

from app.services.mapping_config_service import (
    MappingConfigNotFound,
    MappingConfigStorageError,
)

from app.services.source_config_service import (
    SourceConfigNotFound,
    SourceConfigStorageError,
)

from app.services.target_config_service import (
    TargetConfigNotFound,
    TargetConfigStorageError,
)


class TestConfigurationResolver(unittest.TestCase):

    # ==============================================
    # TEST FIXTURES
    # ==============================================

    def setUp(self):

        self.source_id = uuid4()
        self.target_id = uuid4()
        self.mapping_id = uuid4()

        self.source_version = 2
        self.target_version = 3
        self.mapping_version = 4

        now = datetime.now(timezone.utc)

        self.source_config = SourceConfig(
            source_id=self.source_id,

            version=self.source_version,

            parent_version=1,

            name="Test Source",

            description="Source fixture",

            schema={
                "type": "object",

                "required": ["id"],

                "properties": {
                    "id": {
                        "type": "string",
                    },
                },
            },

            created_at=now,

            updated_at=now,
        )

        self.target_config = TargetConfig(
            target_id=self.target_id,

            version=self.target_version,

            parent_version=2,

            name="Test Target",

            description="Target fixture",

            schema={
                "type": "object",

                "required": ["result"],

                "properties": {
                    "result": {
                        "type": "string",
                    },
                },
            },

            created_at=now,

            updated_at=now,
        )

        self.mapping_config = MappingConfig(
            mapping_id=self.mapping_id,

            version=self.mapping_version,

            parent_version=3,

            name="Test Mapping",

            description="Mapping fixture",

            source={
                "source_id": self.source_id,

                "version": self.source_version,
            },

            target={
                "target_id": self.target_id,

                "version": self.target_version,
            },

            data_type_registry_version="1.0.0",

            transformation_registry_version="1.0.0",

            nodes=[
                {
                    "id": "n1",

                    "operation": "basic.direct",

                    "version": 1,

                    "bindings": {
                        "value": [
                            {
                                "kind": "source",

                                "ref": (
                                    "#/properties/id"
                                ),

                                "metadata": {},
                            },
                        ],
                    },

                    "parameters": {},

                    "null_policy": "native",

                    "error_policy": "fail",

                    "target": (
                        "#/properties/result"
                    ),
                },
            ],

            created_at=now,

            updated_at=now,
        )

        self.data_type_registry = load_registry(
            "data_type_registry.json"
        )

        self.transformation_registry = load_registry(
            "transformation_registry.json"
        )

        self.mapping_loader = Mock(
            return_value=self.mapping_config
        )

        self.source_loader = Mock(
            return_value=self.source_config
        )

        self.target_loader = Mock(
            return_value=self.target_config
        )

        self.registry_loader = Mock(
            return_value=(
                self.data_type_registry,

                self.transformation_registry,
            )
        )

        self.resolver = ConfigurationResolver(
            mapping_loader=self.mapping_loader,

            source_loader=self.source_loader,

            target_loader=self.target_loader,

            registry_loader=self.registry_loader,
        )

    # ==============================================
    # TEST HELPERS
    # ==============================================

    def resolve(self):

        return self.resolver.resolve(
            self.mapping_id,

            self.mapping_version,
        )

    def assert_resolution_error(
        self,
        message=None,
    ):

        with self.assertRaises(
            CompilationError
        ) as caught:

            self.resolve()

        error = caught.exception

        self.assertEqual(
            error.stage,

            "configuration_resolution",
        )

        if message is not None:

            self.assertIn(
                message.lower(),

                str(error).lower(),
            )

        return error

    def assert_no_loader_calls(self):

        self.mapping_loader.assert_not_called()

        self.source_loader.assert_not_called()

        self.target_loader.assert_not_called()

        self.registry_loader.assert_not_called()

    @staticmethod
    def make_client_error(code):

        return ClientError(
            {
                "Error": {
                    "Code": code,

                    "Message": "Simulated S3 error",
                },
            },

            "GetObject",
        )

    # ==============================================
    # SUCCESSFUL CONFIGURATION RESOLUTION
    # ==============================================

    def test_resolve_valid_configuration(self):

        context = self.resolve()

        self.assertIsInstance(
            context,

            CompilationContext,
        )

    def test_mapping_configuration_loaded(self):

        context = self.resolve()

        self.assertEqual(
            context.mapping_config,

            self.mapping_config,
        )

    def test_source_configuration_loaded(self):

        context = self.resolve()

        self.assertEqual(
            context.source_config,

            self.source_config,
        )

    def test_target_configuration_loaded(self):

        context = self.resolve()

        self.assertEqual(
            context.target_config,

            self.target_config,
        )

    def test_source_schema_available(self):

        context = self.resolve()

        self.assertEqual(
            context.source_schema,

            self.source_config.schema_,
        )

    def test_target_schema_available(self):

        context = self.resolve()

        self.assertEqual(
            context.target_schema,

            self.target_config.schema_,
        )

    def test_registries_loaded(self):

        context = self.resolve()

        self.assertEqual(
            context.data_type_registry,

            self.data_type_registry,
        )

        self.assertEqual(
            context.transformation_registry,

            self.transformation_registry,
        )

    def test_string_uuid_accepted(self):

        context = self.resolver.resolve(
            str(self.mapping_id),

            self.mapping_version,
        )

        self.assertEqual(
            context.mapping_config.mapping_id,

            self.mapping_id,
        )

        self.mapping_loader.assert_called_once_with(
            self.mapping_id,

            self.mapping_version,
        )

    # ==============================================
    # EXACT VERSION RESOLUTION
    # ==============================================

    def test_exact_mapping_version_requested(self):

        self.resolve()

        self.mapping_loader.assert_called_once_with(
            self.mapping_id,

            self.mapping_version,
        )

    def test_exact_source_version_requested(self):

        self.resolve()

        self.source_loader.assert_called_once_with(
            self.source_id,

            self.source_version,
        )

    def test_exact_target_version_requested(self):

        self.resolve()

        self.target_loader.assert_called_once_with(
            self.target_id,

            self.target_version,
        )

    def test_registry_loader_called_once(self):

        self.resolve()

        self.registry_loader.assert_called_once_with()

    def test_loader_execution_order(self):

        calls = []

        def mapping_loader(config_id, version):

            calls.append("mapping")

            return self.mapping_config

        def source_loader(config_id, version):

            calls.append("source")

            return self.source_config

        def target_loader(config_id, version):

            calls.append("target")

            return self.target_config

        def registry_loader():

            calls.append("registries")

            return (
                self.data_type_registry,

                self.transformation_registry,
            )

        resolver = ConfigurationResolver(
            mapping_loader=mapping_loader,

            source_loader=source_loader,

            target_loader=target_loader,

            registry_loader=registry_loader,
        )

        resolver.resolve(
            self.mapping_id,

            self.mapping_version,
        )

        self.assertEqual(
            calls,

            [
                "mapping",
                "source",
                "target",
                "registries",
            ],
        )

    # ==============================================
    # INPUT VALIDATION
    # ==============================================

    def test_invalid_uuid_rejected(self):

        with self.assertRaises(
            CompilationError
        ):

            self.resolver.resolve(
                "invalid-uuid",

                1,
            )

        self.assert_no_loader_calls()

    def test_empty_uuid_rejected(self):

        with self.assertRaises(
            CompilationError
        ):

            self.resolver.resolve(
                "",

                1,
            )

        self.assert_no_loader_calls()

    def test_non_string_uuid_rejected(self):

        for value in (
            None,
            123,
            True,
            [],
            {},
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    CompilationError
                ):

                    self.resolver.resolve(
                        value,

                        1,
                    )

        self.assert_no_loader_calls()

    def test_zero_version_rejected(self):

        with self.assertRaises(
            CompilationError
        ):

            self.resolver.resolve(
                self.mapping_id,

                0,
            )

        self.assert_no_loader_calls()

    def test_negative_version_rejected(self):

        with self.assertRaises(
            CompilationError
        ):

            self.resolver.resolve(
                self.mapping_id,

                -1,
            )

        self.assert_no_loader_calls()

    def test_boolean_version_rejected(self):

        for value in (True, False):

            with self.subTest(value=value):

                with self.assertRaises(
                    CompilationError
                ):

                    self.resolver.resolve(
                        self.mapping_id,

                        value,
                    )

        self.assert_no_loader_calls()

    def test_non_integer_version_rejected(self):

        for value in (
            None,
            "1",
            1.0,
            [],
            {},
        ):

            with self.subTest(value=value):

                with self.assertRaises(
                    CompilationError
                ):

                    self.resolver.resolve(
                        self.mapping_id,

                        value,
                    )

        self.assert_no_loader_calls()

    def test_version_argument_is_mandatory(self):

        with self.assertRaises(TypeError):

            self.resolver.resolve(
                self.mapping_id
            )

        self.assert_no_loader_calls()

    # ==============================================
    # CONFIGURATION NOT FOUND
    # ==============================================

    def test_mapping_config_not_found(self):

        self.mapping_loader.side_effect = (
            MappingConfigNotFound("Missing mapping")
        )

        self.assert_resolution_error(
            "was not found"
        )

        self.source_loader.assert_not_called()

        self.target_loader.assert_not_called()

        self.registry_loader.assert_not_called()

    def test_source_config_not_found(self):

        self.source_loader.side_effect = (
            SourceConfigNotFound("Missing source")
        )

        self.assert_resolution_error(
            "SourceConfig"
        )

        self.target_loader.assert_not_called()

        self.registry_loader.assert_not_called()

    def test_target_config_not_found(self):

        self.target_loader.side_effect = (
            TargetConfigNotFound("Missing target")
        )

        self.assert_resolution_error(
            "TargetConfig"
        )

        self.registry_loader.assert_not_called()

    # ==============================================
    # STORAGE ERROR HANDLING
    # ==============================================

    def test_mapping_storage_error(self):

        self.mapping_loader.side_effect = (
            MappingConfigStorageError(
                "Invalid mapping artifact"
            )
        )

        self.assert_resolution_error(
            "Unable to read MappingConfig"
        )

    def test_source_storage_error(self):

        self.source_loader.side_effect = (
            SourceConfigStorageError(
                "Invalid source artifact"
            )
        )

        self.assert_resolution_error(
            "Unable to read SourceConfig"
        )

    def test_target_storage_error(self):

        self.target_loader.side_effect = (
            TargetConfigStorageError(
                "Invalid target artifact"
            )
        )

        self.assert_resolution_error(
            "Unable to read TargetConfig"
        )

    def test_s3_no_such_key(self):

        self.mapping_loader.side_effect = (
            self.make_client_error("NoSuchKey")
        )

        self.assert_resolution_error(
            "was not found"
        )

    def test_s3_404_error(self):

        self.mapping_loader.side_effect = (
            self.make_client_error("404")
        )

        self.assert_resolution_error(
            "was not found"
        )

    def test_s3_access_denied(self):

        self.source_loader.side_effect = (
            self.make_client_error("AccessDenied")
        )

        self.assert_resolution_error(
            "Access denied"
        )

    def test_s3_403_error(self):

        self.target_loader.side_effect = (
            self.make_client_error("403")
        )

        self.assert_resolution_error(
            "Access denied"
        )

    def test_s3_internal_error(self):

        self.mapping_loader.side_effect = (
            self.make_client_error("InternalError")
        )

        self.assert_resolution_error(
            "InternalError"
        )

    def test_aws_connection_error(self):

        self.mapping_loader.side_effect = (
            EndpointConnectionError(
                endpoint_url=(
                    "https://s3.example.invalid"
                )
            )
        )

        self.assert_resolution_error(
            "AWS communication"
        )

    def test_invalid_artifact_value_error(self):

        self.mapping_loader.side_effect = (
            ValueError("Invalid JSON artifact")
        )

        self.assert_resolution_error(
            "Invalid configuration artifact"
        )

    def test_invalid_artifact_type_error(self):

        self.source_loader.side_effect = (
            TypeError("Invalid artifact")
        )

        self.assert_resolution_error(
            "Invalid configuration artifact"
        )

    def test_original_exception_preserved(self):

        original = MappingConfigNotFound(
            "Missing mapping"
        )

        self.mapping_loader.side_effect = (
            original
        )

        error = self.assert_resolution_error()

        self.assertIs(
            error.__cause__,

            original,
        )

    # ==============================================
    # ARTIFACT TYPE VALIDATION
    # ==============================================

    def test_invalid_mapping_artifact_type(self):

        self.mapping_loader.return_value = {}

        self.assert_resolution_error(
            "Unexpected artifact type"
        )

    def test_invalid_source_artifact_type(self):

        self.source_loader.return_value = None

        self.assert_resolution_error(
            "Unexpected artifact type"
        )

    def test_invalid_target_artifact_type(self):

        self.target_loader.return_value = (
            self.source_config
        )

        self.assert_resolution_error(
            "Unexpected artifact type"
        )

    # ==============================================
    # ARTIFACT IDENTITY VALIDATION
    # ==============================================

    def test_mapping_uuid_mismatch(self):

        self.mapping_loader.return_value = (
            self.mapping_config.model_copy(
                update={
                    "mapping_id": uuid4(),
                }
            )
        )

        self.assert_resolution_error(
            "MappingConfig identity mismatch"
        )

        self.source_loader.assert_not_called()

    def test_source_uuid_mismatch(self):

        self.source_loader.return_value = (
            self.source_config.model_copy(
                update={
                    "source_id": uuid4(),
                }
            )
        )

        self.assert_resolution_error(
            "SourceConfig identity mismatch"
        )

        self.target_loader.assert_not_called()

    def test_target_uuid_mismatch(self):

        self.target_loader.return_value = (
            self.target_config.model_copy(
                update={
                    "target_id": uuid4(),
                }
            )
        )

        self.assert_resolution_error(
            "TargetConfig identity mismatch"
        )

        self.registry_loader.assert_not_called()

    # ==============================================
    # ARTIFACT VERSION VALIDATION
    # ==============================================

    def test_mapping_version_mismatch(self):

        self.mapping_loader.return_value = (
            self.mapping_config.model_copy(
                update={
                    "version": 99,
                }
            )
        )

        self.assert_resolution_error(
            "MappingConfig version mismatch"
        )

    def test_source_version_mismatch(self):

        self.source_loader.return_value = (
            self.source_config.model_copy(
                update={
                    "version": 99,
                }
            )
        )

        self.assert_resolution_error(
            "SourceConfig version mismatch"
        )

    def test_target_version_mismatch(self):

        self.target_loader.return_value = (
            self.target_config.model_copy(
                update={
                    "version": 99,
                }
            )
        )

        self.assert_resolution_error(
            "TargetConfig version mismatch"
        )

    def test_no_fallback_to_latest_version(self):

        self.source_loader.side_effect = (
            SourceConfigNotFound(
                "Requested version missing"
            )
        )

        self.assert_resolution_error()

        self.source_loader.assert_called_once_with(
            self.source_id,

            self.source_version,
        )

    # ==============================================
    # REGISTRY ERROR HANDLING
    # ==============================================

    def test_registry_file_not_found(self):

        self.registry_loader.side_effect = (
            FileNotFoundError("Missing registry")
        )

        self.assert_resolution_error(
            "registry file was not found"
        )

    def test_registry_permission_error(self):

        self.registry_loader.side_effect = (
            PermissionError("Access denied")
        )

        self.assert_resolution_error(
            "Permission denied"
        )

    def test_invalid_registry_json(self):

        self.registry_loader.side_effect = (
            json.JSONDecodeError(
                "Invalid JSON",

                "{",

                0,
            )
        )

        self.assert_resolution_error(
            "invalid data"
        )

    def test_registry_os_error(self):

        self.registry_loader.side_effect = (
            OSError("Read failure")
        )

        self.assert_resolution_error(
            "Unable to read compiler"
        )

    def test_invalid_registry_container(self):

        self.registry_loader.return_value = (
            [
                self.data_type_registry,

                self.transformation_registry,
            ]
        )

        self.assert_resolution_error(
            "Registry loader must return"
        )

    def test_missing_registry_from_tuple(self):

        self.registry_loader.return_value = (
            self.data_type_registry,
        )

        self.assert_resolution_error(
            "Registry loader must return"
        )

    def test_invalid_data_type_registry(self):

        self.registry_loader.return_value = (
            [],

            self.transformation_registry,
        )

        self.assert_resolution_error(
            "Data type registry must"
        )

    def test_invalid_transformation_registry(self):

        self.registry_loader.return_value = (
            self.data_type_registry,

            None,
        )

        self.assert_resolution_error(
            "Transformation registry must"
        )

    # ==============================================
    # REGISTRY VERSION COMPATIBILITY
    # ==============================================

    def test_data_type_registry_version_mismatch(
        self,
    ):

        self.mapping_config.data_type_registry_version = (
            "99.0.0"
        )

        with self.assertRaises(
            CompilationError
        ):

            self.resolve()

    def test_transformation_registry_version_mismatch(
        self,
    ):

        self.mapping_config.transformation_registry_version = (
            "99.0.0"
        )

        with self.assertRaises(
            CompilationError
        ):

            self.resolve()

    def test_context_error_preserved(self):

        original = CompilationError(
            "Simulated context validation failure",

            stage="context_validation",
        )

        with patch(
            "app.compiler.configuration_resolver."
            "CompilationContext",

            side_effect=original,
        ):

            with self.assertRaises(
                CompilationError
            ) as caught:

                self.resolve()

        self.assertIs(
            caught.exception,

            original,
        )

    def test_invalid_context_contract_wrapped(self):

        with patch(
            "app.compiler.configuration_resolver."
            "CompilationContext",

            side_effect=KeyError("missing_field"),
        ):

            self.assert_resolution_error(
                "Unable to construct CompilationContext"
            )

    # ==============================================
    # CONFIGURATION ISOLATION
    # ==============================================

    def test_mapping_config_is_deep_copied(self):

        context = self.resolve()

        self.assertIsNot(
            context.mapping_config,

            self.mapping_config,
        )

        context.mapping_config.nodes[0].parameters[
            "temporary"
        ] = True

        self.assertNotIn(
            "temporary",

            self.mapping_config.nodes[0].parameters,
        )

    def test_source_config_is_deep_copied(self):

        context = self.resolve()

        self.assertIsNot(
            context.source_config,

            self.source_config,
        )

        context.source_schema["properties"]["id"][
            "type"
        ] = "integer"

        self.assertEqual(
            self.source_config.schema_[
                "properties"
            ]["id"]["type"],

            "string",
        )

    def test_target_config_is_deep_copied(self):

        context = self.resolve()

        self.assertIsNot(
            context.target_config,

            self.target_config,
        )

        context.target_schema["properties"][
            "result"
        ]["type"] = "integer"

        self.assertEqual(
            self.target_config.schema_[
                "properties"
            ]["result"]["type"],

            "string",
        )

    def test_data_type_registry_is_deep_copied(self):

        context = self.resolve()

        self.assertIsNot(
            context.data_type_registry,

            self.data_type_registry,
        )

        context.data_type_registry[
            "logical_types"
        ].clear()

        self.assertTrue(
            self.data_type_registry[
                "logical_types"
            ]
        )

    def test_transformation_registry_is_deep_copied(
        self,
    ):

        context = self.resolve()

        self.assertIsNot(
            context.transformation_registry,

            self.transformation_registry,
        )

        context.transformation_registry[
            "transformations"
        ].clear()

        self.assertEqual(
            len(
                self.transformation_registry[
                    "transformations"
                ]
            ),

            81,
        )

    def test_separate_compilations_are_isolated(self):

        first = self.resolve()

        first.source_schema["properties"]["id"][
            "type"
        ] = "integer"

        first.transformation_registry[
            "transformations"
        ].clear()

        second = self.resolve()

        self.assertEqual(
            second.source_schema[
                "properties"
            ]["id"]["type"],

            "string",
        )

        self.assertEqual(
            len(
                second.transformation_registry[
                    "transformations"
                ]
            ),

            81,
        )

    # ==============================================
    # DEFAULT PERSISTENCE SERVICE WIRING
    # ==============================================

    def test_default_loader_wiring(self):

        module = (
            "app.compiler.configuration_resolver."
        )

        with (
            patch(
                module + "get_mapping_config",

                self.mapping_loader,
            ),

            patch(
                module + "get_source_config",

                self.source_loader,
            ),

            patch(
                module + "get_target_config",

                self.target_loader,
            ),

            patch(
                module + "load_registries",

                self.registry_loader,
            ),
        ):

            resolver = ConfigurationResolver()

            context = resolver.resolve(
                self.mapping_id,

                self.mapping_version,
            )

        self.assertIsInstance(
            context,

            CompilationContext,
        )

        self.mapping_loader.assert_called_once_with(
            self.mapping_id,

            self.mapping_version,
        )

        self.source_loader.assert_called_once_with(
            self.source_id,

            self.source_version,
        )

        self.target_loader.assert_called_once_with(
            self.target_id,

            self.target_version,
        )

        self.registry_loader.assert_called_once_with()

    def test_public_convenience_function(self):

        module = (
            "app.compiler.configuration_resolver."
        )

        with (
            patch(
                module + "get_mapping_config",

                self.mapping_loader,
            ),

            patch(
                module + "get_source_config",

                self.source_loader,
            ),

            patch(
                module + "get_target_config",

                self.target_loader,
            ),

            patch(
                module + "load_registries",

                self.registry_loader,
            ),
        ):

            context = resolve_compilation_context(
                self.mapping_id,

                self.mapping_version,
            )

        self.assertIsInstance(
            context,

            CompilationContext,
        )

        self.assertEqual(
            context.mapping_config.mapping_id,

            self.mapping_id,
        )

    # ==============================================
    # COMPLETE STAGE 1 INTEGRATION
    # ==============================================

    def test_resolver_to_execution_planner(self):

        context = self.resolve()

        plan = ExecutionPlanner(
            context
        ).build()

        self.assertEqual(
            plan.node_count,

            1,
        )

        self.assertEqual(
            plan.target_count,

            1,
        )

        self.assertEqual(
            plan.get_execution_order(),

            ("n1",),
        )

    def test_resolver_to_semantic_validator(self):

        context = self.resolve()

        plan = ExecutionPlanner(
            context
        ).build()

        validated_plan = SemanticValidator(
            context
        ).validate(plan)

        self.assertIsInstance(
            validated_plan,

            ValidatedExecutionPlan,
        )

        self.assertEqual(
            validated_plan.node_count,

            1,
        )

        self.assertEqual(
            validated_plan.target_count,

            1,
        )

        self.assertEqual(
            validated_plan.get_output_type(
                "n1"
            ).name,

            "string",
        )

    def test_resolver_does_not_validate_semantics(self):

        # Configuration resolution must succeed
        # even if transformation semantics fail.
        # SemanticValidator owns that responsibility.

        self.target_config.schema_[
            "properties"
        ]["result"]["type"] = "integer"

        context = self.resolve()

        self.assertIsInstance(
            context,

            CompilationContext,
        )

        plan = ExecutionPlanner(
            context
        ).build()

        with self.assertRaises(
            CompilationError
        ) as caught:

            SemanticValidator(
                context
            ).validate(plan)

        self.assertEqual(
            caught.exception.stage,

            "semantic_validation",
        )

    def test_complete_stage_one_is_deterministic(self):

        first_context = self.resolve()

        first_plan = ExecutionPlanner(
            first_context
        ).build()

        first_validated = SemanticValidator(
            first_context
        ).validate(first_plan)

        second_context = self.resolve()

        second_plan = ExecutionPlanner(
            second_context
        ).build()

        second_validated = SemanticValidator(
            second_context
        ).validate(second_plan)

        self.assertEqual(
            first_validated.to_dict(),

            second_validated.to_dict(),
        )


if __name__ == "__main__":

    unittest.main(verbosity=2)
