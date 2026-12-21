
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


# ==================================================
# STAGE 2A - EXPRESSION IR TESTS
# ==================================================

import json

from dataclasses import FrozenInstanceError
from decimal import Decimal

from app.compiler import expressions as ir

from app.compiler.type_system import (
    LogicalType,
    FieldType,
)

from app.compiler.context import CompilationError


class TestExpressions(unittest.TestCase):

    def setUp(self):

        self.string = LogicalType(name="string")

        self.nullable_string = LogicalType(
            name="string",
            nullable=True,
        )

        self.integer = LogicalType(name="integer")

        self.long = LogicalType(name="long")

        self.double = LogicalType(name="double")

        self.boolean = LogicalType(name="boolean")

        self.nullable_boolean = LogicalType(
            name="boolean",
            nullable=True,
        )

        self.null_type = LogicalType(
            name="null",
            nullable=True,
        )

        self.decimal = LogicalType(
            name="decimal",
            precision=10,
            scale=2,
        )

        self.array_type = LogicalType(
            name="array",
            element_type=self.string,
        )

        self.nullable_element_array = LogicalType(
            name="array",
            element_type=self.nullable_string,
        )

        self.object_type = LogicalType(
            name="object",
            fields=(
                FieldType(
                    name="name",
                    data_type=self.string,
                    required=True,
                ),
                FieldType(
                    name="nickname",
                    data_type=self.nullable_string,
                    required=False,
                ),
            ),
        )

        self.map_type = LogicalType(
            name="map",
            key_type=self.string,
            value_type=self.string,
        )

        self.name = ir.column(
            ("identity", "firstName"),
            self.string,
        )

        self.age = ir.column(
            ("age",),
            self.integer,
        )

        self.active = ir.column(
            ("active",),
            self.boolean,
        )

    def assert_expression_error(self, callback):

        with self.assertRaises(
            CompilationError
        ) as captured:

            callback()

        self.assertEqual(
            captured.exception.stage,
            "expression_construction",
        )

    # ==============================================
    # 01 - BASE EXPRESSION AND TYPE VALIDATION
    # ==============================================

    def test_base_expression_cannot_be_instantiated(self):

        self.assert_expression_error(
            lambda: ir.Expression(
                data_type=self.string
            )
        )

    def test_invalid_logical_type_instance(self):

        self.assert_expression_error(
            lambda: ir.column(
                ("name",),
                "string",
            )
        )

    def test_unknown_logical_type_rejected(self):

        self.assert_expression_error(
            lambda: ir.column(
                ("name",),
                LogicalType(name="unknown"),
            )
        )

    def test_invalid_decimal_precision(self):

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(
                    name="decimal",
                    precision=39,
                    scale=2,
                )
            )
        )

    def test_invalid_decimal_scale(self):

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(
                    name="decimal",
                    precision=5,
                    scale=6,
                )
            )
        )

    def test_array_requires_element_type(self):

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(name="array")
            )
        )

    def test_map_requires_key_and_value_types(self):

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(name="map")
            )
        )

    def test_map_rejects_non_string_keys(self):

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(
                    name="map",
                    key_type=self.integer,
                    value_type=self.string,
                )
            )
        )

    def test_map_rejects_nullable_keys(self):

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(
                    name="map",
                    key_type=self.nullable_string,
                    value_type=self.string,
                )
            )
        )

    def test_duplicate_object_type_fields(self):

        field = FieldType(
            name="name",
            data_type=self.string,
            required=True,
        )

        self.assert_expression_error(
            lambda: ir.validate_expression_type(
                LogicalType(
                    name="object",
                    fields=(field, field),
                )
            )
        )

    # ==============================================
    # 02 - COLUMN EXPRESSIONS
    # ==============================================

    def test_column_expression_kind(self):

        self.assertEqual(
            self.name.kind,
            ir.ExpressionKind.COLUMN,
        )

    def test_column_expression_path(self):

        self.assertEqual(
            self.name.path,
            ("identity", "firstName"),
        )

    def test_column_expression_pointer(self):

        self.assertEqual(
            self.name.pointer,
            "#/properties/identity/properties/firstName",
        )

    def test_column_expression_spark_path(self):

        self.assertEqual(
            self.name.spark_path,
            "`identity`.`firstName`",
        )

    def test_column_escapes_special_field_names(self):

        expression = ir.column(
            ("a.b", "x`y"),
            self.string,
        )

        self.assertEqual(
            expression.spark_path,
            "`a.b`.`x``y`",
        )

    def test_column_escapes_json_pointer(self):

        expression = ir.column(
            ("a/b", "x~y"),
            self.string,
        )

        self.assertEqual(
            expression.pointer,
            "#/properties/a~1b/properties/x~0y",
        )

    def test_column_rejects_empty_path(self):

        self.assert_expression_error(
            lambda: ir.column(
                (),
                self.string,
            )
        )

    def test_column_rejects_non_string_segment(self):

        self.assert_expression_error(
            lambda: ir.column(
                ("identity", 10),
                self.string,
            )
        )

    def test_column_path_is_immutable(self):

        path = ["identity", "firstName"]

        expression = ir.column(
            path,
            self.string,
        )

        path.append("unexpected")

        self.assertEqual(
            expression.path,
            ("identity", "firstName"),
        )

    def test_column_rejects_plain_string_path(self):

        self.assert_expression_error(
            lambda: ir.column(
                "patientId",
                self.string,
            )
        )

    # ==============================================
    # 03 - LITERAL EXPRESSIONS
    # ==============================================

    def test_string_literal(self):

        expression = ir.literal(
            "patient",
            self.string,
        )

        self.assertEqual(
            expression.value,
            "patient",
        )

        self.assertEqual(
            expression.kind,
            ir.ExpressionKind.LITERAL,
        )

    def test_integer_literal(self):

        expression = ir.literal(
            42,
            self.integer,
        )

        self.assertEqual(
            expression.value,
            42,
        )

    def test_boolean_literal(self):

        expression = ir.literal(
            True,
            self.boolean,
        )

        self.assertIs(
            expression.value,
            True,
        )

    def test_boolean_is_not_integer_literal(self):

        self.assert_expression_error(
            lambda: ir.literal(
                True,
                self.integer,
            )
        )

    def test_integer_lower_boundary(self):

        expression = ir.literal(
            -(2 ** 31),
            self.integer,
        )

        self.assertEqual(
            expression.value,
            -(2 ** 31),
        )

    def test_integer_upper_boundary(self):

        expression = ir.literal(
            2 ** 31 - 1,
            self.integer,
        )

        self.assertEqual(
            expression.value,
            2 ** 31 - 1,
        )

    def test_integer_overflow_rejected(self):

        self.assert_expression_error(
            lambda: ir.literal(
                2 ** 31,
                self.integer,
            )
        )

    def test_integer_underflow_rejected(self):

        self.assert_expression_error(
            lambda: ir.literal(
                -(2 ** 31) - 1,
                self.integer,
            )
        )

    def test_long_upper_boundary(self):

        expression = ir.literal(
            2 ** 63 - 1,
            self.long,
        )

        self.assertEqual(
            expression.value,
            2 ** 63 - 1,
        )

    def test_long_overflow_rejected(self):

        self.assert_expression_error(
            lambda: ir.literal(
                2 ** 63,
                self.long,
            )
        )

    def test_double_literal(self):

        expression = ir.literal(
            12.5,
            self.double,
        )

        self.assertEqual(
            expression.value,
            12.5,
        )

    def test_nan_literal_rejected(self):

        self.assert_expression_error(
            lambda: ir.literal(
                float("nan"),
                self.double,
            )
        )

    def test_infinity_literal_rejected(self):

        self.assert_expression_error(
            lambda: ir.literal(
                float("inf"),
                self.double,
            )
        )

    def test_decimal_literal(self):

        expression = ir.literal(
            Decimal("123.45"),
            self.decimal,
        )

        self.assertEqual(
            expression.value,
            Decimal("123.45"),
        )

    def test_decimal_scale_overflow(self):

        self.assert_expression_error(
            lambda: ir.literal(
                Decimal("123.456"),
                self.decimal,
            )
        )

    def test_decimal_precision_overflow(self):

        self.assert_expression_error(
            lambda: ir.literal(
                Decimal("123456789.12"),
                self.decimal,
            )
        )

    def test_non_finite_decimal_rejected(self):

        self.assert_expression_error(
            lambda: ir.literal(
                Decimal("NaN"),
                self.decimal,
            )
        )

    def test_nullable_literal(self):

        expression = ir.literal(
            None,
            self.nullable_string,
        )

        self.assertIsNone(
            expression.value
        )

    def test_non_nullable_literal_rejects_null(self):

        self.assert_expression_error(
            lambda: ir.literal(
                None,
                self.string,
            )
        )

    def test_null_type_accepts_null(self):

        expression = ir.literal(
            None,
            self.null_type,
        )

        self.assertIsNone(
            expression.value
        )

    def test_null_type_rejects_non_null_value(self):

        self.assert_expression_error(
            lambda: ir.literal(
                "unexpected",
                self.null_type,
            )
        )

    def test_incompatible_scalar_literal(self):

        self.assert_expression_error(
            lambda: ir.literal(
                "123",
                self.integer,
            )
        )

    def test_temporal_literal_requires_explicit_cast(self):

        self.assert_expression_error(
            lambda: ir.literal(
                "2026-12-21",
                LogicalType(name="date"),
            )
        )

    def test_array_literal(self):

        expression = ir.literal(
            ["a", "b"],
            self.array_type,
        )

        self.assertEqual(
            expression.value,
            ("a", "b"),
        )

    def test_empty_typed_array_literal(self):

        expression = ir.literal(
            [],
            self.array_type,
        )

        self.assertEqual(
            expression.value,
            (),
        )

    def test_array_literal_rejects_invalid_element(self):

        self.assert_expression_error(
            lambda: ir.literal(
                ["a", 10],
                self.array_type,
            )
        )

    def test_array_literal_rejects_null_element(self):

        self.assert_expression_error(
            lambda: ir.literal(
                ["a", None],
                self.array_type,
            )
        )

    def test_array_literal_accepts_nullable_element(self):

        expression = ir.literal(
            ["a", None],
            self.nullable_element_array,
        )

        self.assertEqual(
            expression.value,
            ("a", None),
        )

    def test_object_literal(self):

        expression = ir.literal(
            {
                "name": "Alice",
                "nickname": None,
            },
            self.object_type,
        )

        self.assertEqual(
            expression.value["name"],
            "Alice",
        )

    def test_object_literal_allows_missing_optional_field(self):

        expression = ir.literal(
            {"name": "Alice"},
            self.object_type,
        )

        self.assertNotIn(
            "nickname",
            expression.value,
        )

    def test_object_literal_rejects_missing_required_field(self):

        self.assert_expression_error(
            lambda: ir.literal(
                {"nickname": "A"},
                self.object_type,
            )
        )

    def test_object_literal_rejects_extra_field(self):

        self.assert_expression_error(
            lambda: ir.literal(
                {
                    "name": "Alice",
                    "unexpected": "value",
                },
                self.object_type,
            )
        )

    def test_map_literal(self):

        expression = ir.literal(
            {"department": "engineering"},
            self.map_type,
        )

        self.assertEqual(
            expression.value["department"],
            "engineering",
        )

    def test_map_literal_rejects_non_string_key(self):

        self.assert_expression_error(
            lambda: ir.literal(
                {10: "engineering"},
                self.map_type,
            )
        )

    def test_map_literal_rejects_invalid_value(self):

        self.assert_expression_error(
            lambda: ir.literal(
                {"department": 10},
                self.map_type,
            )
        )

    def test_empty_typed_map_literal(self):

        expression = ir.literal(
            {},
            self.map_type,
        )

        self.assertEqual(
            len(expression.value),
            0,
        )

    def test_literal_isolated_from_original_list(self):

        original = ["a", "b"]

        expression = ir.literal(
            original,
            self.array_type,
        )

        original.append("c")

        self.assertEqual(
            expression.value,
            ("a", "b"),
        )

    def test_literal_mapping_is_immutable(self):

        expression = ir.literal(
            {"name": "Alice"},
            self.object_type,
        )

        with self.assertRaises(TypeError):

            expression.value["name"] = "Bob"

    # ==============================================
    # 04 - NATIVE AND SCHEMA ARGUMENTS
    # ==============================================

    def test_native_integer_argument(self):

        argument = ir.native(10)

        self.assertEqual(
            argument.value,
            10,
        )

        self.assertNotIsInstance(
            argument,
            ir.Expression,
        )

    def test_native_string_argument(self):

        argument = ir.native(" ")

        self.assertEqual(
            argument.value,
            " ",
        )

    def test_native_options_mapping(self):

        argument = ir.native(
            {"mode": "FAILFAST"}
        )

        self.assertEqual(
            argument.value["mode"],
            "FAILFAST",
        )

    def test_native_nested_values_are_immutable(self):

        original = {
            "options": ["a", "b"]
        }

        argument = ir.native(original)

        original["options"].append("c")

        self.assertEqual(
            argument.value["options"],
            ("a", "b"),
        )

    def test_native_callable_rejected(self):

        self.assert_expression_error(
            lambda: ir.native(
                lambda: None
            )
        )

    def test_native_arbitrary_object_rejected(self):

        self.assert_expression_error(
            lambda: ir.native(object())
        )

    def test_native_argument_serialization(self):

        self.assertEqual(
            ir.native(10).to_dict(),
            {
                "kind": "native_argument",
                "value": 10,
            },
        )

    def test_object_schema_argument(self):

        argument = ir.schema_argument(
            self.object_type
        )

        self.assertEqual(
            argument.data_type,
            self.object_type,
        )

    def test_array_schema_argument(self):

        argument = ir.schema_argument(
            self.array_type
        )

        self.assertEqual(
            argument.data_type.name,
            "array",
        )

    def test_map_schema_argument(self):

        argument = ir.schema_argument(
            self.map_type
        )

        self.assertEqual(
            argument.data_type.name,
            "map",
        )

    def test_scalar_schema_argument_rejected(self):

        self.assert_expression_error(
            lambda: ir.schema_argument(
                self.string
            )
        )

    # ==============================================
    # 05 - NODE REFERENCES
    # ==============================================

    def test_node_reference(self):

        expression = ir.node_reference(
            "n1",
            self.string,
        )

        self.assertEqual(
            expression.node_id,
            "n1",
        )

        self.assertEqual(
            expression.kind,
            ir.ExpressionKind.NODE_REFERENCE,
        )

    def test_empty_node_reference_rejected(self):

        self.assert_expression_error(
            lambda: ir.node_reference(
                "",
                self.string,
            )
        )

    def test_node_reference_is_symbolic_leaf(self):

        expression = ir.node_reference(
            "n1",
            self.string,
        )

        self.assertEqual(
            expression.children,
            (),
        )

    # ==============================================
    # 06 - FUNCTION EXPRESSIONS
    # ==============================================

    def test_upper_function(self):

        expression = ir.function(
            "upper",
            self.name,
            data_type=self.string,
        )

        self.assertEqual(
            expression.function,
            "upper",
        )

        self.assertEqual(
            expression.children,
            (self.name,),
        )

    def test_substring_native_arguments(self):

        expression = ir.function(
            "substring",
            self.name,
            ir.native(1),
            ir.native(10),
            data_type=self.string,
        )

        self.assertEqual(
            len(expression.arguments),
            3,
        )

        self.assertIsInstance(
            expression.arguments[1],
            ir.NativeArgument,
        )

        self.assertEqual(
            expression.children,
            (self.name,),
        )

    def test_concat_variadic_arguments(self):

        expression = ir.function(
            "concat_ws",
            ir.native(" "),
            self.name,
            ir.literal("Smith", self.string),
            data_type=self.string,
        )

        self.assertEqual(
            len(expression.arguments),
            3,
        )

        self.assertEqual(
            len(expression.children),
            2,
        )

    def test_zero_argument_function(self):

        expression = ir.function(
            "current_date",
            data_type=LogicalType(name="date"),
        )

        self.assertEqual(
            expression.arguments,
            (),
        )

    def test_function_schema_argument(self):

        expression = ir.function(
            "from_json",
            self.name,
            ir.schema_argument(self.object_type),
            data_type=self.object_type,
        )

        self.assertIsInstance(
            expression.arguments[1],
            ir.SchemaArgument,
        )

    def test_function_keyword_arguments(self):

        expression = ir.function(
            "from_json",
            self.name,
            ir.schema_argument(self.object_type),
            data_type=self.object_type,
            keyword_arguments={
                "options": ir.native({
                    "mode": "FAILFAST",
                })
            },
        )

        self.assertEqual(
            expression.keyword_arguments[0][0],
            "options",
        )

    def test_unknown_function_rejected(self):

        self.assert_expression_error(
            lambda: ir.function(
                "unknown_function",
                self.name,
                data_type=self.string,
            )
        )

    def test_eval_function_rejected(self):

        self.assert_expression_error(
            lambda: ir.function(
                "eval",
                self.name,
                data_type=self.string,
            )
        )

    def test_raw_function_argument_rejected(self):

        self.assert_expression_error(
            lambda: ir.function(
                "substring",
                self.name,
                1,
                10,
                data_type=self.string,
            )
        )

    def test_duplicate_keyword_arguments_rejected(self):

        self.assert_expression_error(
            lambda: ir.FunctionExpression(
                function="from_json",
                arguments=(self.name,),
                keyword_arguments=(
                    ("options", ir.native({})),
                    ("options", ir.native({})),
                ),
                data_type=self.object_type,
            )
        )

    def test_invalid_keyword_argument_name_rejected(self):

        self.assert_expression_error(
            lambda: ir.FunctionExpression(
                function="upper",
                arguments=(self.name,),
                keyword_arguments=(
                    ("invalid-name", ir.native(1)),
                ),
                data_type=self.string,
            )
        )

    def test_column_method(self):

        expression = ir.column_method(
            self.name,
            "contains",
            ir.native("Alice"),
            data_type=self.boolean,
        )

        self.assertEqual(
            expression.receiver,
            self.name,
        )

        self.assertEqual(
            expression.function,
            "contains",
        )

    def test_unknown_column_method_rejected(self):

        self.assert_expression_error(
            lambda: ir.column_method(
                self.name,
                "unknown_method",
                data_type=self.string,
            )
        )

    def test_dunder_column_method_rejected(self):

        self.assert_expression_error(
            lambda: ir.column_method(
                self.name,
                "__class__",
                data_type=self.string,
            )
        )

    # ==============================================
    # 07 - CAST EXPRESSIONS
    # ==============================================

    def test_strict_cast(self):

        expression = ir.cast(
            self.name,
            self.integer,
        )

        self.assertEqual(
            expression.mode,
            ir.CastMode.STRICT,
        )

        self.assertEqual(
            expression.data_type,
            self.integer,
        )

    def test_safe_cast(self):

        nullable_integer = LogicalType(
            name="integer",
            nullable=True,
        )

        expression = ir.cast(
            self.name,
            nullable_integer,
            mode=ir.CastMode.SAFE,
        )

        self.assertEqual(
            expression.mode,
            ir.CastMode.SAFE,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_safe_cast_requires_nullable_output(self):

        self.assert_expression_error(
            lambda: ir.cast(
                self.name,
                self.integer,
                mode=ir.CastMode.SAFE,
            )
        )

    def test_invalid_cast_mode_rejected(self):

        self.assert_expression_error(
            lambda: ir.cast(
                self.name,
                self.integer,
                mode="unknown",
            )
        )

    def test_cast_retains_operand(self):

        expression = ir.cast(
            self.age,
            self.long,
        )

        self.assertEqual(
            expression.children,
            (self.age,),
        )

    # ==============================================
    # 08 - BINARY AND UNARY EXPRESSIONS
    # ==============================================

    def test_numeric_addition(self):

        expression = ir.binary(
            ir.BinaryOperator.ADD,
            self.age,
            ir.literal(10, self.integer),
            self.integer,
        )

        self.assertEqual(
            expression.operator,
            ir.BinaryOperator.ADD,
        )

    def test_numeric_arithmetic_rejects_string(self):

        self.assert_expression_error(
            lambda: ir.binary(
                ir.BinaryOperator.ADD,
                self.name,
                self.age,
                self.integer,
            )
        )

    def test_numeric_arithmetic_rejects_boolean_output(self):

        self.assert_expression_error(
            lambda: ir.binary(
                ir.BinaryOperator.ADD,
                self.age,
                self.age,
                self.boolean,
            )
        )

    def test_comparison_expression(self):

        expression = ir.binary(
            ir.BinaryOperator.GREATER_THAN,
            self.age,
            ir.literal(18, self.integer),
            self.boolean,
        )

        self.assertEqual(
            expression.data_type,
            self.boolean,
        )

    def test_comparison_requires_boolean_output(self):

        self.assert_expression_error(
            lambda: ir.binary(
                ir.BinaryOperator.EQUAL,
                self.age,
                self.age,
                self.integer,
            )
        )

    def test_boolean_and(self):

        expression = ir.binary(
            ir.BinaryOperator.AND,
            self.active,
            ir.literal(True, self.boolean),
            self.boolean,
        )

        self.assertEqual(
            expression.operator,
            ir.BinaryOperator.AND,
        )

    def test_boolean_or(self):

        expression = ir.binary(
            ir.BinaryOperator.OR,
            self.active,
            ir.literal(False, self.boolean),
            self.boolean,
        )

        self.assertEqual(
            expression.operator,
            ir.BinaryOperator.OR,
        )

    def test_boolean_operator_rejects_numeric_operand(self):

        self.assert_expression_error(
            lambda: ir.binary(
                ir.BinaryOperator.AND,
                self.active,
                self.age,
                self.boolean,
            )
        )

    def test_invalid_binary_operator_rejected(self):

        self.assert_expression_error(
            lambda: ir.binary(
                "**",
                self.age,
                self.age,
                self.integer,
            )
        )

    def test_unary_not(self):

        expression = ir.unary(
            ir.UnaryOperator.NOT,
            self.active,
            self.boolean,
        )

        self.assertEqual(
            expression.children,
            (self.active,),
        )

    def test_unary_not_rejects_numeric_operand(self):

        self.assert_expression_error(
            lambda: ir.unary(
                ir.UnaryOperator.NOT,
                self.age,
                self.boolean,
            )
        )

    def test_unary_negation(self):

        expression = ir.unary(
            ir.UnaryOperator.NEGATE,
            self.age,
            self.integer,
        )

        self.assertEqual(
            expression.operator,
            ir.UnaryOperator.NEGATE,
        )

    def test_unary_negation_rejects_string(self):

        self.assert_expression_error(
            lambda: ir.unary(
                ir.UnaryOperator.NEGATE,
                self.name,
                self.string,
            )
        )

    def test_invalid_unary_operator_rejected(self):

        self.assert_expression_error(
            lambda: ir.unary(
                "unknown",
                self.age,
                self.integer,
            )
        )

    # ==============================================
    # 09 - CONDITIONAL EXPRESSIONS
    # ==============================================

    def test_if_else_expression(self):

        expression = ir.conditional(
            self.active,
            ir.literal("yes", self.string),
            ir.literal("no", self.string),
            self.string,
        )

        self.assertEqual(
            len(expression.branches),
            1,
        )

        self.assertEqual(
            expression.otherwise.value,
            "no",
        )

    def test_multiple_conditional_branches(self):

        expression = ir.ConditionalExpression(
            branches=(
                ir.ConditionalBranch(
                    self.active,
                    ir.literal("A", self.string),
                ),
                ir.ConditionalBranch(
                    ir.literal(False, self.boolean),
                    ir.literal("B", self.string),
                ),
            ),
            otherwise=ir.literal(
                "C",
                self.string,
            ),
            data_type=self.string,
        )

        self.assertEqual(
            len(expression.branches),
            2,
        )

        self.assertEqual(
            len(expression.children),
            5,
        )

    def test_empty_conditional_branches_rejected(self):

        self.assert_expression_error(
            lambda: ir.ConditionalExpression(
                branches=(),
                otherwise=self.name,
                data_type=self.string,
            )
        )

    def test_conditional_requires_boolean_condition(self):

        self.assert_expression_error(
            lambda: ir.conditional(
                self.age,
                self.name,
                self.name,
                self.string,
            )
        )

    def test_conditional_rejects_incompatible_branch(self):

        self.assert_expression_error(
            lambda: ir.conditional(
                self.active,
                self.name,
                self.age,
                self.string,
            )
        )

    def test_conditional_accepts_nullable_result(self):

        expression = ir.conditional(
            self.active,
            self.name,
            ir.literal(None, self.null_type),
            self.nullable_string,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_conditional_rejects_null_non_nullable_output(self):

        self.assert_expression_error(
            lambda: ir.conditional(
                self.active,
                self.name,
                ir.literal(None, self.null_type),
                self.string,
            )
        )

    def test_conditional_rejects_nullable_branch(self):

        self.assert_expression_error(
            lambda: ir.conditional(
                self.active,
                ir.column(
                    ("nickname",),
                    self.nullable_string,
                ),
                self.name,
                self.string,
            )
        )

    def test_conditional_accepts_failure_branch(self):

        expression = ir.conditional(
            self.active,
            self.name,
            ir.failure(
                "Invalid patient",
                self.string,
            ),
            self.string,
        )

        self.assertIsInstance(
            expression.otherwise,
            ir.FailureExpression,
        )

    # ==============================================
    # 10 - FIELD EXPRESSIONS
    # ==============================================

    def test_extract_object_field(self):

        source = ir.column(
            ("details",),
            self.object_type,
        )

        expression = ir.FieldExpression(
            value=source,
            field_name="name",
            data_type=self.string,
        )

        self.assertEqual(
            expression.field_name,
            "name",
        )

    def test_extract_optional_field(self):

        expression = ir.FieldExpression(
            value=ir.column(
                ("details",),
                self.object_type,
            ),
            field_name="nickname",
            data_type=self.nullable_string,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_extract_unknown_field_rejected(self):

        self.assert_expression_error(
            lambda: ir.FieldExpression(
                value=ir.column(
                    ("details",),
                    self.object_type,
                ),
                field_name="unknown",
                data_type=self.string,
            )
        )

    def test_extract_field_from_scalar_rejected(self):

        self.assert_expression_error(
            lambda: ir.FieldExpression(
                value=self.name,
                field_name="name",
                data_type=self.string,
            )
        )

    def test_extract_field_type_mismatch(self):

        self.assert_expression_error(
            lambda: ir.FieldExpression(
                value=ir.column(
                    ("details",),
                    self.object_type,
                ),
                field_name="name",
                data_type=self.integer,
            )
        )

    def test_optional_field_requires_nullable_output(self):

        self.assert_expression_error(
            lambda: ir.FieldExpression(
                value=ir.column(
                    ("details",),
                    self.object_type,
                ),
                field_name="nickname",
                data_type=self.string,
            )
        )

    def test_nullable_parent_requires_nullable_field_output(self):

        nullable_object = LogicalType(
            name="object",
            nullable=True,
            fields=self.object_type.fields,
        )

        self.assert_expression_error(
            lambda: ir.FieldExpression(
                value=ir.column(
                    ("details",),
                    nullable_object,
                ),
                field_name="name",
                data_type=self.string,
            )
        )

    # ==============================================
    # 11 - ARRAY EXPRESSIONS
    # ==============================================

    def test_construct_array(self):

        expression = ir.ArrayExpression(
            elements=(
                self.name,
                ir.literal("Smith", self.string),
            ),
            data_type=self.array_type,
        )

        self.assertEqual(
            len(expression.elements),
            2,
        )

    def test_construct_empty_array(self):

        expression = ir.ArrayExpression(
            elements=(),
            data_type=self.array_type,
        )

        self.assertEqual(
            expression.children,
            (),
        )

    def test_array_expression_requires_array_type(self):

        self.assert_expression_error(
            lambda: ir.ArrayExpression(
                elements=(self.name,),
                data_type=self.string,
            )
        )

    def test_array_expression_rejects_incompatible_element(self):

        self.assert_expression_error(
            lambda: ir.ArrayExpression(
                elements=(self.name, self.age),
                data_type=self.array_type,
            )
        )

    def test_array_expression_rejects_null_element(self):

        self.assert_expression_error(
            lambda: ir.ArrayExpression(
                elements=(
                    self.name,
                    ir.literal(None, self.null_type),
                ),
                data_type=self.array_type,
            )
        )

    def test_array_expression_accepts_null_element(self):

        expression = ir.ArrayExpression(
            elements=(
                self.name,
                ir.literal(None, self.null_type),
            ),
            data_type=self.nullable_element_array,
        )

        self.assertEqual(
            len(expression.elements),
            2,
        )

    def test_array_expression_rejects_nullable_element(self):

        self.assert_expression_error(
            lambda: ir.ArrayExpression(
                elements=(
                    ir.column(
                        ("nickname",),
                        self.nullable_string,
                    ),
                ),
                data_type=self.array_type,
            )
        )

    def test_array_expression_freezes_elements(self):

        elements = [self.name]

        expression = ir.ArrayExpression(
            elements=elements,
            data_type=self.array_type,
        )

        elements.append(self.name)

        self.assertEqual(
            len(expression.elements),
            1,
        )

    # ==============================================
    # 12 - STRUCT EXPRESSIONS
    # ==============================================

    def make_struct_fields(self):

        return (
            ir.NamedExpression(
                "name",
                self.name,
            ),
            ir.NamedExpression(
                "nickname",
                ir.literal(
                    None,
                    self.nullable_string,
                ),
            ),
        )

    def test_construct_struct(self):

        expression = ir.StructExpression(
            fields=self.make_struct_fields(),
            data_type=self.object_type,
        )

        self.assertEqual(
            len(expression.fields),
            2,
        )

    def test_struct_preserves_field_order(self):

        expression = ir.StructExpression(
            fields=self.make_struct_fields(),
            data_type=self.object_type,
        )

        self.assertEqual(
            tuple(
                field.name
                for field in expression.fields
            ),
            ("name", "nickname"),
        )

    def test_struct_rejects_duplicate_fields(self):

        field = ir.NamedExpression(
            "name",
            self.name,
        )

        self.assert_expression_error(
            lambda: ir.StructExpression(
                fields=(field, field),
                data_type=self.object_type,
            )
        )

    def test_struct_rejects_wrong_field_order(self):

        self.assert_expression_error(
            lambda: ir.StructExpression(
                fields=tuple(
                    reversed(
                        self.make_struct_fields()
                    )
                ),
                data_type=self.object_type,
            )
        )

    def test_struct_rejects_missing_field(self):

        self.assert_expression_error(
            lambda: ir.StructExpression(
                fields=(
                    ir.NamedExpression(
                        "name",
                        self.name,
                    ),
                ),
                data_type=self.object_type,
            )
        )

    def test_struct_rejects_field_type_mismatch(self):

        self.assert_expression_error(
            lambda: ir.StructExpression(
                fields=(
                    ir.NamedExpression(
                        "name",
                        self.age,
                    ),
                    self.make_struct_fields()[1],
                ),
                data_type=self.object_type,
            )
        )

    def test_struct_requires_object_type(self):

        self.assert_expression_error(
            lambda: ir.StructExpression(
                fields=self.make_struct_fields(),
                data_type=self.string,
            )
        )

    def test_struct_rejects_nullable_required_field(self):

        self.assert_expression_error(
            lambda: ir.StructExpression(
                fields=(
                    ir.NamedExpression(
                        "name",
                        ir.column(
                            ("name",),
                            self.nullable_string,
                        ),
                    ),
                    self.make_struct_fields()[1],
                ),
                data_type=self.object_type,
            )
        )

    # ==============================================
    # 13 - MAP EXPRESSIONS
    # ==============================================

    def test_construct_map(self):

        expression = ir.MapExpression(
            entries=(
                ir.MapEntry(
                    ir.literal("name", self.string),
                    self.name,
                ),
            ),
            data_type=self.map_type,
        )

        self.assertEqual(
            len(expression.entries),
            1,
        )

        self.assertEqual(
            len(expression.children),
            2,
        )

    def test_construct_empty_map(self):

        expression = ir.MapExpression(
            entries=(),
            data_type=self.map_type,
        )

        self.assertEqual(
            expression.children,
            (),
        )

    def test_map_rejects_non_string_key(self):

        self.assert_expression_error(
            lambda: ir.MapEntry(
                self.age,
                self.name,
            )
        )

    def test_map_rejects_null_literal_key(self):

        self.assert_expression_error(
            lambda: ir.MapExpression(
                entries=(
                    ir.MapEntry(
                        ir.literal(
                            None,
                            self.nullable_string,
                        ),
                        self.name,
                    ),
                ),
                data_type=self.map_type,
            )
        )

    def test_map_rejects_duplicate_literal_keys(self):

        key = ir.literal(
            "name",
            self.string,
        )

        self.assert_expression_error(
            lambda: ir.MapExpression(
                entries=(
                    ir.MapEntry(key, self.name),
                    ir.MapEntry(key, self.name),
                ),
                data_type=self.map_type,
            )
        )

    def test_map_rejects_incompatible_value(self):

        self.assert_expression_error(
            lambda: ir.MapExpression(
                entries=(
                    ir.MapEntry(
                        ir.literal("age", self.string),
                        self.age,
                    ),
                ),
                data_type=self.map_type,
            )
        )

    def test_map_accepts_dynamic_key(self):

        expression = ir.MapExpression(
            entries=(
                ir.MapEntry(
                    ir.column(
                        ("dynamicKey",),
                        self.nullable_string,
                    ),
                    self.name,
                ),
            ),
            data_type=self.map_type,
        )

        self.assertEqual(
            len(expression.entries),
            1,
        )

    def test_map_rejects_nullable_value(self):

        self.assert_expression_error(
            lambda: ir.MapExpression(
                entries=(
                    ir.MapEntry(
                        ir.literal("name", self.string),
                        ir.literal(
                            None,
                            self.nullable_string,
                        ),
                    ),
                ),
                data_type=self.map_type,
            )
        )

    def test_map_requires_map_type(self):

        self.assert_expression_error(
            lambda: ir.MapExpression(
                entries=(),
                data_type=self.string,
            )
        )

    # ==============================================
    # 14 - ALIAS AND FAILURE EXPRESSIONS
    # ==============================================

    def test_alias_expression(self):

        expression = ir.alias(
            self.name,
            "given",
        )

        self.assertEqual(
            expression.name,
            "given",
        )

        self.assertEqual(
            expression.data_type,
            self.string,
        )

    def test_alias_cannot_change_type(self):

        self.assert_expression_error(
            lambda: ir.AliasExpression(
                value=self.name,
                name="given",
                data_type=self.integer,
            )
        )

    def test_failure_expression(self):

        expression = ir.failure(
            "Invalid input",
            self.string,
        )

        self.assertEqual(
            expression.kind,
            ir.ExpressionKind.FAILURE,
        )

        self.assertEqual(
            expression.message,
            "Invalid input",
        )

    def test_failure_requires_message(self):

        self.assert_expression_error(
            lambda: ir.failure(
                "",
                self.string,
            )
        )

    # ==============================================
    # 15 - TYPE SHAPE UTILITIES
    # ==============================================

    def test_same_type_shape_ignores_nullability(self):

        self.assertTrue(
            ir.same_type_shape(
                self.string,
                self.nullable_string,
            )
        )

    def test_same_type_shape_rejects_widening(self):

        self.assertFalse(
            ir.same_type_shape(
                self.integer,
                self.long,
            )
        )

    def test_same_type_shape_checks_decimal_scale(self):

        self.assertFalse(
            ir.same_type_shape(
                self.decimal,
                LogicalType(
                    name="decimal",
                    precision=10,
                    scale=3,
                ),
            )
        )

    def test_same_type_shape_recurses_into_arrays(self):

        self.assertTrue(
            ir.same_type_shape(
                self.array_type,
                self.nullable_element_array,
            )
        )

    def test_same_type_shape_rejects_array_element_mismatch(self):

        self.assertFalse(
            ir.same_type_shape(
                self.array_type,
                LogicalType(
                    name="array",
                    element_type=self.integer,
                ),
            )
        )

    def test_same_type_shape_checks_object_field_order(self):

        reversed_object = LogicalType(
            name="object",
            fields=tuple(
                reversed(self.object_type.fields)
            ),
        )

        self.assertFalse(
            ir.same_type_shape(
                self.object_type,
                reversed_object,
            )
        )

    def test_same_type_shape_checks_map_value_type(self):

        self.assertFalse(
            ir.same_type_shape(
                self.map_type,
                LogicalType(
                    name="map",
                    key_type=self.string,
                    value_type=self.integer,
                ),
            )
        )

    # ==============================================
    # 16 - SERIALIZATION AND IMMUTABILITY
    # ==============================================

    def test_column_serialization(self):

        result = self.name.to_dict()

        self.assertEqual(
            result["kind"],
            "column",
        )

        self.assertEqual(
            result["path"],
            ["identity", "firstName"],
        )

        self.assertEqual(
            result["data_type"]["type"],
            "string",
        )

    def test_decimal_serialization_preserves_precision(self):

        expression = ir.literal(
            Decimal("123.40"),
            self.decimal,
        )

        self.assertEqual(
            expression.to_dict()["value"],
            "123.40",
        )

    def test_complex_literal_serialization(self):

        expression = ir.literal(
            {
                "name": "Alice",
                "nickname": None,
            },
            self.object_type,
        )

        result = expression.to_dict()

        self.assertEqual(
            result["value"],
            {
                "name": "Alice",
                "nickname": None,
            },
        )

    def test_function_serialization_is_json_compatible(self):

        expression = ir.function(
            "substring",
            self.name,
            ir.native(1),
            ir.native(10),
            data_type=self.string,
        )

        serialized = json.dumps(
            expression.to_dict(),
            allow_nan=False,
        )

        result = json.loads(serialized)

        self.assertEqual(
            result["function"],
            "substring",
        )

    def test_expression_serialization_is_deterministic(self):

        expression = ir.function(
            "upper",
            self.name,
            data_type=self.string,
        )

        first = json.dumps(
            expression.to_dict()
        )

        second = json.dumps(
            expression.to_dict()
        )

        self.assertEqual(
            first,
            second,
        )

    def test_expression_is_frozen(self):

        with self.assertRaises(
            FrozenInstanceError
        ):

            self.name.path = ("changed",)

    def test_native_argument_is_frozen(self):

        argument = ir.native(10)

        with self.assertRaises(
            FrozenInstanceError
        ):

            argument.value = 20

    def test_nested_logical_type_serialization(self):

        result = ir.logical_type_to_dict(
            self.object_type
        )

        self.assertEqual(
            result["type"],
            "object",
        )

        self.assertEqual(
            result["fields"][0]["name"],
            "name",
        )

        self.assertTrue(
            result["fields"][1]["data_type"]["nullable"]
        )

    def test_freeze_and_thaw_nested_values(self):

        original = {
            "values": [
                1,
                True,
                None,
                {"name": "Alice"},
            ]
        }

        frozen = ir.freeze_value(original)

        restored = ir.thaw_value(frozen)

        self.assertEqual(
            restored,
            original,
        )

    def test_serialized_value_does_not_mutate_expression(self):

        expression = ir.literal(
            ["a", "b"],
            self.array_type,
        )

        serialized = expression.to_dict()

        serialized["value"].append("c")

        self.assertEqual(
            expression.value,
            ("a", "b"),
        )

    # ==============================================
    # 17 - EXPRESSION GRAPH TRAVERSAL
    # ==============================================

    def test_walk_expression_preorder(self):

        trimmed = ir.function(
            "trim",
            self.name,
            data_type=self.string,
        )

        upper = ir.function(
            "upper",
            trimmed,
            data_type=self.string,
        )

        self.assertEqual(
            ir.walk_expression(upper),
            (upper, trimmed, self.name),
        )

    def test_walk_expression_preserves_shared_occurrences(self):

        expression = ir.function(
            "concat_ws",
            ir.native(" "),
            self.name,
            self.name,
            data_type=self.string,
        )

        self.assertEqual(
            ir.get_expression_count(expression),
            3,
        )

    def test_unique_traversal_deduplicates_shared_objects(self):

        expression = ir.function(
            "concat_ws",
            ir.native(" "),
            self.name,
            self.name,
            data_type=self.string,
        )

        self.assertEqual(
            ir.get_expression_count(
                expression,
                unique=True,
            ),
            2,
        )

    def test_source_path_extraction(self):

        last_name = ir.column(
            ("identity", "lastName"),
            self.nullable_string,
        )

        expression = ir.function(
            "concat_ws",
            ir.native(" "),
            self.name,
            last_name,
            self.name,
            data_type=self.string,
        )

        self.assertEqual(
            ir.get_source_paths(expression),
            (
                ("identity", "firstName"),
                ("identity", "lastName"),
            ),
        )

    def test_node_reference_extraction(self):

        first = ir.node_reference(
            "n1",
            self.string,
        )

        second = ir.node_reference(
            "n2",
            self.string,
        )

        expression = ir.function(
            "concat_ws",
            ir.native(" "),
            first,
            second,
            first,
            data_type=self.string,
        )

        self.assertEqual(
            ir.get_node_references(expression),
            ("n1", "n2"),
        )

    def test_symbolic_references_are_not_expanded(self):

        expression = ir.node_reference(
            "n1",
            self.string,
        )

        self.assertEqual(
            ir.get_source_paths(expression),
            (),
        )

        self.assertEqual(
            ir.get_expression_depth(expression),
            1,
        )

    def test_expression_depth(self):

        expression = ir.function(
            "upper",
            ir.function(
                "trim",
                self.name,
                data_type=self.string,
            ),
            data_type=self.string,
        )

        self.assertEqual(
            ir.get_expression_depth(expression),
            3,
        )

    def test_conditional_traversal(self):

        expression = ir.conditional(
            self.active,
            self.name,
            ir.literal("unknown", self.string),
            self.string,
        )

        self.assertEqual(
            ir.get_expression_count(expression),
            4,
        )

    def test_struct_traversal(self):

        expression = ir.StructExpression(
            fields=self.make_struct_fields(),
            data_type=self.object_type,
        )

        self.assertEqual(
            ir.get_expression_count(expression),
            3,
        )

    def test_map_traversal(self):

        expression = ir.MapExpression(
            entries=(
                ir.MapEntry(
                    ir.literal("name", self.string),
                    self.name,
                ),
            ),
            data_type=self.map_type,
        )

        self.assertEqual(
            ir.get_expression_count(expression),
            3,
        )

    # ==============================================
    # 18 - COMPOSITE EXPRESSION SCENARIOS
    # ==============================================

    def test_patient_name_transformation(self):

        last_name = ir.column(
            ("identity", "lastName"),
            self.nullable_string,
        )

        expression = ir.function(
            "concat_ws",
            ir.native(" "),
            self.name,
            last_name,
            data_type=self.string,
        )

        result = expression.to_dict()

        self.assertEqual(
            result["function"],
            "concat_ws",
        )

        self.assertEqual(
            len(ir.get_source_paths(expression)),
            2,
        )

        self.assertFalse(
            expression.data_type.nullable
        )

    def test_symbolic_transformation_chain(self):

        node1 = ir.function(
            "trim",
            self.name,
            data_type=self.string,
        )

        node2 = ir.function(
            "upper",
            ir.node_reference("n1", self.string),
            data_type=self.string,
        )

        node3 = ir.function(
            "concat_ws",
            ir.native(" "),
            ir.node_reference("n2", self.string),
            ir.literal("Smith", self.string),
            data_type=self.string,
        )

        self.assertEqual(
            ir.get_node_references(node1),
            (),
        )

        self.assertEqual(
            ir.get_node_references(node2),
            ("n1",),
        )

        self.assertEqual(
            ir.get_node_references(node3),
            ("n2",),
        )

    def test_numeric_runtime_failure_guard(self):

        negative = ir.binary(
            ir.BinaryOperator.LESS_THAN,
            self.age,
            ir.literal(0, self.integer),
            self.boolean,
        )

        expression = ir.conditional(
            negative,
            ir.failure(
                "Negative square root input",
                self.double,
            ),
            ir.function(
                "sqrt",
                self.age,
                data_type=self.double,
            ),
            self.double,
        )

        self.assertIsInstance(
            expression.branches[0].value,
            ir.FailureExpression,
        )

        self.assertEqual(
            expression.data_type,
            self.double,
        )

    def test_value_mapping_expression(self):

        condition = ir.binary(
            ir.BinaryOperator.EQUAL,
            self.name,
            ir.literal("A", self.string),
            self.boolean,
        )

        expression = ir.conditional(
            condition,
            ir.literal("Active", self.string),
            ir.literal("Unknown", self.string),
            self.string,
        )

        result = expression.to_dict()

        self.assertEqual(
            result["kind"],
            "conditional",
        )

        self.assertEqual(
            result["branches"][0]["value"]["value"],
            "Active",
        )

    def test_nested_target_object_expression(self):

        patient_type = LogicalType(
            name="object",
            fields=(
                FieldType(
                    name="given",
                    data_type=self.string,
                    required=True,
                ),
                FieldType(
                    name="family",
                    data_type=self.nullable_string,
                    required=True,
                ),
            ),
        )

        expression = ir.StructExpression(
            fields=(
                ir.NamedExpression(
                    "given",
                    self.name,
                ),
                ir.NamedExpression(
                    "family",
                    ir.column(
                        ("identity", "lastName"),
                        self.nullable_string,
                    ),
                ),
            ),
            data_type=patient_type,
        )

        aliased = ir.alias(
            expression,
            "name",
        )

        self.assertEqual(
            aliased.name,
            "name",
        )

        self.assertEqual(
            len(ir.get_source_paths(aliased)),
            2,
        )

        self.assertEqual(
            ir.get_expression_depth(aliased),
            3,
        )

    def test_parse_json_expression_with_options(self):

        expression = ir.function(
            "from_json",
            ir.column(
                ("payload",),
                self.string,
            ),
            ir.schema_argument(
                self.object_type
            ),
            data_type=self.object_type,
            keyword_arguments={
                "options": ir.native({
                    "mode": "FAILFAST",
                })
            },
        )

        result = expression.to_dict()

        self.assertEqual(
            result["arguments"][1]["kind"],
            "schema_argument",
        )

        self.assertEqual(
            result["keyword_arguments"][0][1]["value"],
            {"mode": "FAILFAST"},
        )


# ==================================================
# STAGE 2A - HANDLER BASE TESTS
# ==================================================

from dataclasses import replace
from types import MappingProxyType

from app.compiler.handlers.base import (
    HANDLER_STAGE,
    HandlerInput,
    HandlerContext,
    HandlerResult,
    TransformationHandler,
    handler_error,
    validate_handler_result,
    mutable_value,
)

from app.compiler.semantic_validator import (
    ResolvedBinding,
    RuntimeCheck,
    SemanticValidator,
)

from app.compiler.execution_planner import (
    ExecutionPlanner,
)

from app.compiler.type_system import (
    LogicalType,
    TypeSystem,
    FieldType,
)

from app.compiler import expressions as ir


class TestHandlerBase(unittest.TestCase):

    # ==============================================
    # TEST FIXTURE
    # ==============================================

    def setUp(self):

        self.fixture = TestSemanticValidator()

        self.fixture.setUp()

        self.string = LogicalType(
            name="string"
        )

        self.nullable_string = LogicalType(
            name="string",
            nullable=True,
        )

        self.integer = LogicalType(
            name="integer"
        )

        self.long = LogicalType(
            name="long"
        )

        self.double = LogicalType(
            name="double"
        )

        self.boolean = LogicalType(
            name="boolean"
        )

        self.null_type = LogicalType(
            name="null",
            nullable=True,
        )

        self.name = ir.column(
            ("name",),
            self.string,
        )

        self.context = self.make_direct_context()

    def make_context(
        self,
        nodes,
        *,
        target_schema=None,
        node_id=None,
    ):
        """
        Build a real compilation context and
        validated execution plan using Stage 1.

        Convert resolved bindings into Stage 2
        expression objects.
        """

        compilation_context = (
            self.fixture.make_context(
                nodes,
                target_schema=target_schema,
            )
        )

        execution_plan = ExecutionPlanner(
            compilation_context
        ).build()

        validated_plan = SemanticValidator(
            compilation_context
        ).validate(
            execution_plan
        )

        if node_id is None:

            validated_node = (
                validated_plan.nodes[-1]
            )

        else:

            validated_node = (
                validated_plan.get_node(
                    node_id
                )
            )

        types = TypeSystem(
            compilation_context.data_type_registry
        )

        inputs = {}

        for port_id, bindings in (
            validated_node.bindings.items()
        ):

            resolved = []

            for binding in bindings:

                if binding.kind == "source":

                    expression = ir.column(
                        binding.source_field.path,
                        binding.data_type,
                    )

                elif binding.kind == "node":

                    expression = ir.node_reference(
                        binding.reference,
                        binding.data_type,
                    )

                elif binding.kind == "literal":

                    expression = ir.literal(
                        binding.binding.value,
                        binding.data_type,
                    )

                else:

                    self.fail(
                        "Unexpected binding kind: "
                        f"{binding.kind}"
                    )

                resolved.append(
                    HandlerInput(
                        binding=binding,
                        expression=expression,
                    )
                )

            inputs[port_id] = tuple(
                resolved
            )

        return HandlerContext(
            node=validated_node,
            inputs=inputs,
            types=types,
        )

    def make_direct_context(self):

        node = self.fixture.node(
            "basic.direct",
            bindings={
                "value": [
                    self.fixture.source("name")
                ]
            },
        )

        return self.make_context(
            [node]
        )

    def make_concat_context(self):

        node = self.fixture.node(
            "string.concat",
            bindings={
                "values": [
                    self.fixture.source("name"),
                    self.fixture.literal("Smith"),
                ]
            },
            parameters={
                "delimiter": " ",
            },
        )

        return self.make_context(
            [node]
        )

    def make_cast_context(
        self,
        *,
        error_policy="fail",
    ):

        node = self.fixture.node(
            "basic.cast",
            bindings={
                "value": [
                    self.fixture.source("name")
                ]
            },
            parameters={
                "target_type": {
                    "type": "long",
                }
            },
            error_policy=error_policy,
        )

        target_schema = (
            self.fixture.target_of(
                {
                    "type": [
                        "integer",
                        "null",
                    ]
                }
            )
        )

        return self.make_context(
            [node],
            target_schema=target_schema,
        )

    def make_nullable_context(self):

        node = self.fixture.node(
            "basic.direct",
            bindings={
                "value": [
                    self.fixture.source(
                        "nickname"
                    )
                ]
            },
        )

        return self.make_context(
            [node],
            target_schema=(
                self.fixture.target_of(
                    {
                        "type": [
                            "string",
                            "null",
                        ]
                    }
                )
            ),
        )

    def assert_handler_error(
        self,
        callback,
        *,
        context=None,
    ):

        with self.assertRaises(
            CompilationError
        ) as captured:

            callback()

        error = captured.exception

        self.assertEqual(
            error.stage,
            HANDLER_STAGE,
        )

        if context is not None:

            self.assertEqual(
                error.node_id,
                context.node_id,
            )

            self.assertEqual(
                error.operation,
                context.operation,
            )

        return error

    # ==============================================
    # 01 - HANDLER INPUT
    # ==============================================

    def test_handler_input_creation(self):

        item = self.context.get_input(
            "value"
        )

        self.assertIsInstance(
            item,
            HandlerInput,
        )

        self.assertIsInstance(
            item.binding,
            ResolvedBinding,
        )

        self.assertIsInstance(
            item.expression,
            ir.ColumnExpression,
        )

    def test_handler_input_port_id(self):

        item = self.context.get_input(
            "value"
        )

        self.assertEqual(
            item.port_id,
            "value",
        )

    def test_handler_input_occurrence(self):

        item = self.context.get_input(
            "value"
        )

        self.assertEqual(
            item.occurrence,
            item.binding.occurrence,
        )

    def test_handler_input_source_kind(self):

        item = self.context.get_input(
            "value"
        )

        self.assertEqual(
            item.kind,
            "source",
        )

        self.assertTrue(
            item.is_source
        )

        self.assertFalse(
            item.is_node
        )

        self.assertFalse(
            item.is_literal
        )

    def test_handler_input_reference(self):

        item = self.context.get_input(
            "value"
        )

        self.assertEqual(
            item.reference,
            "#/properties/name",
        )

    def test_handler_input_type(self):

        item = self.context.get_input(
            "value"
        )

        self.assertEqual(
            item.data_type,
            self.string,
        )

    def test_handler_input_literal_kind(self):

        context = self.make_concat_context()

        item = context.get_input_at(
            "values",
            1,
        )

        self.assertTrue(
            item.is_literal
        )

        self.assertFalse(
            item.is_source
        )

        self.assertFalse(
            item.is_node
        )

        self.assertEqual(
            item.expression.value,
            "Smith",
        )

    def test_handler_input_invalid_binding(self):

        self.assert_handler_error(
            lambda: HandlerInput(
                binding=None,
                expression=self.name,
            )
        )

    def test_handler_input_invalid_expression(self):

        binding = self.context.get_input(
            "value"
        ).binding

        self.assert_handler_error(
            lambda: HandlerInput(
                binding=binding,
                expression="not an expression",
            )
        )

    def test_handler_input_type_mismatch(self):

        binding = self.context.get_input(
            "value"
        ).binding

        self.assert_handler_error(
            lambda: HandlerInput(
                binding=binding,
                expression=ir.literal(
                    10,
                    self.integer,
                ),
            )
        )

    def test_handler_input_is_frozen(self):

        item = self.context.get_input(
            "value"
        )

        with self.assertRaises(
            FrozenInstanceError
        ):

            item.expression = self.name

    # ==============================================
    # 02 - HANDLER CONTEXT CONSTRUCTION
    # ==============================================

    def test_context_creation(self):

        self.assertIsInstance(
            self.context,
            HandlerContext,
        )

    def test_context_invalid_node(self):

        self.assert_handler_error(
            lambda: HandlerContext(
                node=None,
                inputs={},
                types=self.context.types,
            )
        )

    def test_context_invalid_type_system(self):

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs=self.context.inputs,
                types=None,
            ),
            context=self.context,
        )

    def test_context_invalid_inputs_mapping(self):

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs=[],
                types=self.context.types,
            ),
            context=self.context,
        )

    def test_context_rejects_unknown_port(self):

        inputs = dict(
            self.context.inputs
        )

        inputs["unknown"] = ()

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs=inputs,
                types=self.context.types,
            ),
            context=self.context,
        )

    def test_context_rejects_missing_required_input(self):

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs={},
                types=self.context.types,
            ),
            context=self.context,
        )

    def test_context_rejects_wrong_cardinality(self):

        item = self.context.get_input(
            "value"
        )

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs={
                    "value": (
                        item,
                        item,
                    )
                },
                types=self.context.types,
            ),
            context=self.context,
        )

    def test_context_rejects_non_sequence_port(self):

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs={
                    "value": "invalid",
                },
                types=self.context.types,
            ),
            context=self.context,
        )

    def test_context_rejects_invalid_input_item(self):

        self.assert_handler_error(
            lambda: HandlerContext(
                node=self.context.node,
                inputs={
                    "value": (
                        self.name,
                    )
                },
                types=self.context.types,
            ),
            context=self.context,
        )

    def test_context_rejects_reordered_bindings(self):

        context = self.make_concat_context()

        inputs = {
            "values": tuple(
                reversed(
                    context.get_inputs(
                        "values"
                    )
                )
            )
        }

        self.assert_handler_error(
            lambda: HandlerContext(
                node=context.node,
                inputs=inputs,
                types=context.types,
            ),
            context=context,
        )

    def test_context_freezes_input_mapping(self):

        with self.assertRaises(TypeError):

            self.context.inputs["new"] = ()

    def test_context_isolates_input_collections(self):

        original = {
            "value": list(
                self.context.get_inputs(
                    "value"
                )
            )
        }

        context = HandlerContext(
            node=self.context.node,
            inputs=original,
            types=self.context.types,
        )

        original["value"].clear()

        self.assertEqual(
            context.input_count("value"),
            1,
        )

    def test_context_is_frozen(self):

        with self.assertRaises(
            FrozenInstanceError
        ):

            self.context.node = None

    # ==============================================
    # 03 - NODE INFORMATION
    # ==============================================

    def test_context_node_id(self):

        self.assertEqual(
            self.context.node_id,
            self.context.node.node_id,
        )

    def test_context_operation(self):

        self.assertEqual(
            self.context.operation,
            "basic.direct",
        )

    def test_context_handler_id(self):

        self.assertEqual(
            self.context.handler_id,
            "basic.direct.v1",
        )

    def test_context_operation_version(self):

        self.assertEqual(
            self.context.operation_version,
            1,
        )

    def test_context_target(self):

        self.assertEqual(
            self.context.target,
            "#/properties/result",
        )

    def test_context_output_type(self):

        self.assertEqual(
            self.context.output_type,
            self.string,
        )

    def test_context_target_type(self):

        self.assertEqual(
            self.context.target_type,
            self.string,
        )

    def test_context_terminal_node(self):

        self.assertTrue(
            self.context.is_terminal
        )

        self.assertFalse(
            self.context.is_intermediate
        )

    def test_context_intermediate_node(self):

        first = self.fixture.node(
            "string.trim",
            bindings={
                "value": [
                    self.fixture.source("name")
                ]
            },
            node_id="n1",
            target=None,
        )

        second = self.fixture.node(
            "string.upper",
            bindings={
                "value": [
                    self.fixture.reference("n1")
                ]
            },
            node_id="n2",
        )

        context = self.make_context(
            [first, second],
            node_id="n1",
        )

        self.assertTrue(
            context.is_intermediate
        )

        self.assertFalse(
            context.is_terminal
        )

        self.assertIsNone(
            context.target_type
        )

    # ==============================================
    # 04 - POLICY ACCESS
    # ==============================================

    def test_native_null_policy(self):

        self.assertEqual(
            self.context.null_policy,
            "native",
        )

        self.assertTrue(
            self.context.uses_native_null_policy
        )

    def test_skip_null_policy(self):

        context = self.make_concat_context()

        self.assertEqual(
            context.null_policy,
            "skip",
        )

        self.assertTrue(
            context.skips_nulls
        )

    def test_first_non_null_policy(self):

        node = self.fixture.node(
            "basic.coalesce",
            bindings={
                "values": [
                    self.fixture.source(
                        "nickname"
                    ),
                    self.fixture.source(
                        "name"
                    ),
                ]
            },
        )

        context = self.make_context(
            [node]
        )

        self.assertTrue(
            context.uses_first_non_null
        )

    def test_fail_error_policy(self):

        self.assertTrue(
            self.context.fails_on_error
        )

        self.assertFalse(
            self.context.returns_null_on_error
        )

    def test_return_null_error_policy(self):

        context = self.make_cast_context(
            error_policy="return_null"
        )

        self.assertTrue(
            context.returns_null_on_error
        )

        self.assertFalse(
            context.fails_on_error
        )

    # ==============================================
    # 05 - ERROR CONTEXT
    # ==============================================

    def test_handler_error_stage(self):

        error = self.context.error(
            "Example failure"
        )

        self.assertEqual(
            error.stage,
            HANDLER_STAGE,
        )

    def test_handler_error_node_id(self):

        error = self.context.error(
            "Example failure"
        )

        self.assertEqual(
            error.node_id,
            self.context.node_id,
        )

    def test_handler_error_operation(self):

        error = self.context.error(
            "Example failure"
        )

        self.assertEqual(
            error.operation,
            self.context.operation,
        )

    def test_handler_error_target_pointer(self):

        error = self.context.error(
            "Example failure"
        )

        self.assertEqual(
            error.field_pointer,
            self.context.target,
        )

    def test_require_true(self):

        self.assertIsNone(
            self.context.require(
                True,
                "Must not fail",
            )
        )

    def test_require_false(self):

        self.assert_handler_error(
            lambda: self.context.require(
                False,
                "Expected failure",
            ),
            context=self.context,
        )

    # ==============================================
    # 06 - INPUT ACCESS
    # ==============================================

    def test_has_port(self):

        self.assertTrue(
            self.context.has_port("value")
        )

        self.assertFalse(
            self.context.has_port("unknown")
        )

    def test_has_input(self):

        self.assertTrue(
            self.context.has_input("value")
        )

    def test_input_count(self):

        self.assertEqual(
            self.context.input_count(
                "value"
            ),
            1,
        )

    def test_get_single_input(self):

        item = self.context.get_input(
            "value"
        )

        self.assertIsInstance(
            item,
            HandlerInput,
        )

    def test_get_variadic_inputs(self):

        context = self.make_concat_context()

        self.assertEqual(
            len(
                context.get_inputs(
                    "values"
                )
            ),
            2,
        )

    def test_get_unknown_port(self):

        self.assert_handler_error(
            lambda: self.context.get_inputs(
                "unknown"
            ),
            context=self.context,
        )

    def test_single_input_rejects_variadic_port(self):

        context = self.make_concat_context()

        self.assert_handler_error(
            lambda: context.get_input(
                "values"
            ),
            context=context,
        )

    def test_get_optional_input_present(self):

        item = self.context.get_optional_input(
            "value"
        )

        self.assertIsInstance(
            item,
            HandlerInput,
        )

    def test_get_optional_input_absent(self):

        node = replace(
            self.context.node,
            bindings={
                **self.context.node.bindings,
                "optional": (),
            },
        )

        context = HandlerContext(
            node=node,
            inputs=self.context.inputs,
            types=self.context.types,
        )

        self.assertIsNone(
            context.get_optional_input(
                "optional"
            )
        )

        self.assertFalse(
            context.has_input(
                "optional"
            )
        )

    def test_optional_input_rejects_multiple_bindings(self):

        context = self.make_concat_context()

        self.assert_handler_error(
            lambda: context.get_optional_input(
                "values"
            ),
            context=context,
        )

    def test_get_input_at(self):

        context = self.make_concat_context()

        item = context.get_input_at(
            "values",
            1,
        )

        self.assertEqual(
            item.expression.value,
            "Smith",
        )

    def test_negative_input_index_rejected(self):

        self.assert_handler_error(
            lambda: self.context.get_input_at(
                "value",
                -1,
            ),
            context=self.context,
        )

    def test_out_of_bounds_input_index_rejected(self):

        self.assert_handler_error(
            lambda: self.context.get_input_at(
                "value",
                10,
            ),
            context=self.context,
        )

    def test_boolean_input_index_rejected(self):

        self.assert_handler_error(
            lambda: self.context.get_input_at(
                "value",
                True,
            ),
            context=self.context,
        )

    # ==============================================
    # 07 - EXPRESSION AND TYPE ACCESS
    # ==============================================

    def test_get_expression(self):

        expression = self.context.get_expression(
            "value"
        )

        self.assertIsInstance(
            expression,
            ir.ColumnExpression,
        )

        self.assertEqual(
            expression.path,
            ("name",),
        )

    def test_get_expressions(self):

        context = self.make_concat_context()

        expressions = context.get_expressions(
            "values"
        )

        self.assertEqual(
            len(expressions),
            2,
        )

        self.assertIsInstance(
            expressions[1],
            ir.LiteralExpression,
        )

    def test_get_optional_expression(self):

        expression = (
            self.context.get_optional_expression(
                "value"
            )
        )

        self.assertEqual(
            expression,
            self.context.get_expression(
                "value"
            ),
        )

    def test_get_optional_expression_absent(self):

        node = replace(
            self.context.node,
            bindings={
                **self.context.node.bindings,
                "optional": (),
            },
        )

        context = HandlerContext(
            node=node,
            inputs=self.context.inputs,
            types=self.context.types,
        )

        self.assertIsNone(
            context.get_optional_expression(
                "optional"
            )
        )

    def test_get_expression_at(self):

        context = self.make_concat_context()

        expression = context.get_expression_at(
            "values",
            1,
        )

        self.assertEqual(
            expression.value,
            "Smith",
        )

    def test_get_input_type(self):

        self.assertEqual(
            self.context.get_input_type(
                "value"
            ),
            self.string,
        )

    def test_get_input_types(self):

        context = self.make_concat_context()

        self.assertEqual(
            context.get_input_types(
                "values"
            ),
            (
                self.string,
                self.string,
            ),
        )

    # ==============================================
    # 08 - BINDING METADATA
    # ==============================================

    def make_object_context(self):

        node = self.fixture.node(
            "structural.object",
            bindings={
                "fields": [
                    self.fixture.source(
                        "name",
                        metadata={
                            "field_name": "fullName"
                        },
                    ),
                    self.fixture.source(
                        "age",
                        metadata={
                            "field_name": "age"
                        },
                    ),
                ]
            },
        )

        target_schema = (
            self.fixture.target_of(
                {
                    "type": "object",
                    "properties": {
                        "fullName": {
                            "type": "string"
                        },
                        "age": {
                            "type": "integer"
                        },
                    },
                    "required": [
                        "fullName",
                        "age",
                    ],
                    "additionalProperties": False,
                }
            )
        )

        return self.make_context(
            [node],
            target_schema=target_schema,
        )

    def test_empty_binding_metadata(self):

        metadata = (
            self.context.get_binding_metadata(
                "value"
            )
        )

        self.assertEqual(
            dict(metadata),
            {},
        )

    def test_binding_metadata_access(self):

        context = self.make_object_context()

        metadata = context.get_binding_metadata(
            "fields",
            0,
        )

        self.assertEqual(
            metadata["field_name"],
            "fullName",
        )

    def test_binding_metadata_index(self):

        context = self.make_object_context()

        self.assertEqual(
            context.get_metadata_value(
                "fields",
                "field_name",
                index=1,
            ),
            "age",
        )

    def test_binding_metadata_default(self):

        self.assertEqual(
            self.context.get_metadata_value(
                "value",
                "missing",
                default="fallback",
            ),
            "fallback",
        )

    def test_missing_binding_metadata_rejected(self):

        self.assert_handler_error(
            lambda: self.context.get_metadata_value(
                "value",
                "missing",
            ),
            context=self.context,
        )

    def test_binding_metadata_is_immutable(self):

        context = self.make_object_context()

        metadata = context.get_binding_metadata(
            "fields"
        )

        with self.assertRaises(TypeError):

            metadata["field_name"] = "changed"

    # ==============================================
    # 09 - PARAMETER ACCESS
    # ==============================================

    def make_parameter_context(
        self,
        parameters,
    ):
        """
        Synthetic validated-node fixture for
        testing parameter access independently
        of individual registry parameter schemas.
        """

        node = replace(
            self.context.node,
            parameters=parameters,
        )

        return HandlerContext(
            node=node,
            inputs=self.context.inputs,
            types=self.context.types,
        )

    def test_has_parameter(self):

        context = self.make_concat_context()

        self.assertTrue(
            context.has_parameter(
                "delimiter"
            )
        )

        self.assertFalse(
            context.has_parameter(
                "unknown"
            )
        )

    def test_get_parameter(self):

        context = self.make_concat_context()

        self.assertEqual(
            context.get_parameter(
                "delimiter"
            ),
            " ",
        )

    def test_get_parameter_default(self):

        self.assertEqual(
            self.context.get_parameter(
                "missing",
                "fallback",
            ),
            "fallback",
        )

    def test_get_parameter_none_default(self):

        self.assertIsNone(
            self.context.get_parameter(
                "missing",
                None,
            )
        )

    def test_missing_parameter_rejected(self):

        self.assert_handler_error(
            lambda: self.context.get_parameter(
                "missing"
            ),
            context=self.context,
        )

    def test_string_parameter(self):

        context = self.make_concat_context()

        self.assertEqual(
            context.get_string_parameter(
                "delimiter"
            ),
            " ",
        )

    def test_string_parameter_wrong_type(self):

        context = self.make_parameter_context(
            {"value": 10}
        )

        self.assert_handler_error(
            lambda: context.get_string_parameter(
                "value"
            ),
            context=context,
        )

    def test_integer_parameter(self):

        context = self.make_parameter_context(
            {"value": 10}
        )

        self.assertEqual(
            context.get_integer_parameter(
                "value"
            ),
            10,
        )

    def test_integer_parameter_rejects_boolean(self):

        context = self.make_parameter_context(
            {"value": True}
        )

        self.assert_handler_error(
            lambda: context.get_integer_parameter(
                "value"
            ),
            context=context,
        )

    def test_integer_parameter_rejects_float(self):

        context = self.make_parameter_context(
            {"value": 10.0}
        )

        self.assert_handler_error(
            lambda: context.get_integer_parameter(
                "value"
            ),
            context=context,
        )

    def test_boolean_parameter(self):

        context = self.make_parameter_context(
            {"value": True}
        )

        self.assertIs(
            context.get_boolean_parameter(
                "value"
            ),
            True,
        )

    def test_boolean_parameter_rejects_integer(self):

        context = self.make_parameter_context(
            {"value": 1}
        )

        self.assert_handler_error(
            lambda: context.get_boolean_parameter(
                "value"
            ),
            context=context,
        )

    def test_sequence_parameter(self):

        context = self.make_parameter_context(
            {"values": [1, 2, 3]}
        )

        self.assertEqual(
            context.get_sequence_parameter(
                "values"
            ),
            (1, 2, 3),
        )

    def test_sequence_parameter_rejects_string(self):

        context = self.make_parameter_context(
            {"values": "abc"}
        )

        self.assert_handler_error(
            lambda: context.get_sequence_parameter(
                "values"
            ),
            context=context,
        )

    def test_mapping_parameter(self):

        context = self.make_parameter_context(
            {
                "options": {
                    "mode": "FAILFAST",
                }
            }
        )

        self.assertEqual(
            context.get_mapping_parameter(
                "options"
            )["mode"],
            "FAILFAST",
        )

    def test_mapping_parameter_rejects_array(self):

        context = self.make_parameter_context(
            {"options": []}
        )

        self.assert_handler_error(
            lambda: context.get_mapping_parameter(
                "options"
            ),
            context=context,
        )

    def test_type_parameter(self):

        context = self.make_cast_context()

        data_type = context.get_type_parameter(
            "target_type"
        )

        self.assertEqual(
            data_type.name,
            "long",
        )

    def test_complex_type_parameter(self):

        context = self.make_parameter_context(
            {
                "schema": {
                    "type": "array",
                    "parameters": {
                        "element_type": {
                            "type": "string",
                        },
                        "contains_null": False,
                    },
                }
            }
        )

        data_type = context.get_type_parameter(
            "schema"
        )

        self.assertEqual(
            data_type.name,
            "array",
        )

        self.assertEqual(
            data_type.element_type.name,
            "string",
        )

    def test_invalid_type_parameter(self):

        context = self.make_parameter_context(
            {
                "schema": {
                    "type": "invalid_type",
                }
            }
        )

        self.assert_handler_error(
            lambda: context.get_type_parameter(
                "schema"
            ),
            context=context,
        )

    def test_parameters_are_immutable(self):

        context = self.make_concat_context()

        with self.assertRaises(TypeError):

            context.parameters["delimiter"] = "-"

    def test_nested_parameters_are_immutable(self):

        context = self.make_parameter_context(
            {
                "options": {
                    "values": [1, 2],
                }
            }
        )

        options = context.get_mapping_parameter(
            "options"
        )

        self.assertEqual(
            options["values"],
            (1, 2),
        )

        with self.assertRaises(TypeError):

            options["values"] = ()

    def test_parameter_snapshot_isolation(self):

        original = {
            "values": [1, 2],
        }

        context = self.make_parameter_context(
            original
        )

        original["values"].append(3)

        self.assertEqual(
            context.get_sequence_parameter(
                "values"
            ),
            (1, 2),
        )

    # ==============================================
    # 10 - TYPE CONSTRUCTION
    # ==============================================

    def test_primitive_type(self):

        data_type = self.context.primitive_type(
            "string"
        )

        self.assertEqual(
            data_type,
            self.string,
        )

    def test_nullable_primitive_type(self):

        data_type = self.context.primitive_type(
            "string",
            nullable=True,
        )

        self.assertEqual(
            data_type,
            self.nullable_string,
        )

    def test_invalid_primitive_type(self):

        self.assert_handler_error(
            lambda: self.context.primitive_type(
                "invalid_type"
            ),
            context=self.context,
        )

    def test_common_type_same_types(self):

        common = self.context.common_type(
            (
                ir.literal(1, self.integer),
                ir.literal(2, self.integer),
            )
        )

        self.assertEqual(
            common,
            self.integer,
        )

    def test_common_type_numeric_widening(self):

        common = self.context.common_type(
            (
                ir.literal(1, self.integer),
                ir.literal(2, self.long),
            )
        )

        self.assertEqual(
            common,
            self.long,
        )

    def test_common_type_nullable_input(self):

        common = self.context.common_type(
            (
                self.name,
                ir.literal(
                    None,
                    self.nullable_string,
                ),
            )
        )

        self.assertTrue(
            common.nullable
        )

        self.assertEqual(
            common.name,
            "string",
        )

    def test_common_type_incompatible_inputs(self):

        self.assert_handler_error(
            lambda: self.context.common_type(
                (
                    self.name,
                    ir.literal(
                        1,
                        self.integer,
                    ),
                )
            ),
            context=self.context,
        )

    def test_common_type_empty_sequence(self):

        self.assert_handler_error(
            lambda: self.context.common_type(
                ()
            ),
            context=self.context,
        )

    def test_common_type_invalid_expression(self):

        self.assert_handler_error(
            lambda: self.context.common_type(
                ("not an expression",)
            ),
            context=self.context,
        )

    # ==============================================
    # 11 - LITERAL CONSTRUCTION
    # ==============================================

    def test_make_explicit_string_literal(self):

        expression = self.context.make_literal(
            "Alice",
            self.string,
        )

        self.assertEqual(
            expression.value,
            "Alice",
        )

        self.assertEqual(
            expression.data_type,
            self.string,
        )

    def test_make_inferred_integer_literal(self):

        expression = self.context.make_literal(
            10
        )

        self.assertEqual(
            expression.data_type,
            self.integer,
        )

    def test_make_inferred_boolean_literal(self):

        expression = self.context.make_literal(
            True
        )

        self.assertEqual(
            expression.data_type,
            self.boolean,
        )

    def test_make_inferred_string_literal(self):

        expression = self.context.make_literal(
            "Alice"
        )

        self.assertEqual(
            expression.data_type,
            self.string,
        )

    def test_make_inferred_null_literal(self):

        expression = self.context.make_literal(
            None
        )

        self.assertEqual(
            expression.data_type.name,
            "null",
        )

        self.assertIsNone(
            expression.value
        )

    def test_make_typed_null(self):

        expression = self.context.make_null(
            self.integer
        )

        self.assertEqual(
            expression.data_type.name,
            "integer",
        )

        self.assertTrue(
            expression.data_type.nullable
        )

        self.assertIsNone(
            expression.value
        )

    def test_make_null_uses_output_type(self):

        expression = self.context.make_null()

        self.assertEqual(
            expression.data_type,
            self.nullable_string,
        )

    def test_make_invalid_literal(self):

        self.assert_handler_error(
            lambda: self.context.make_literal(
                "invalid",
                self.integer,
            ),
            context=self.context,
        )

    def test_make_typed_empty_array(self):

        array_type = LogicalType(
            name="array",
            element_type=self.string,
        )

        expression = self.context.make_literal(
            [],
            array_type,
        )

        self.assertEqual(
            expression.value,
            (),
        )

    def test_make_inferred_empty_array_rejected(self):

        self.assert_handler_error(
            lambda: self.context.make_literal(
                []
            ),
            context=self.context,
        )

    # ==============================================
    # 12 - IMPLICIT TYPE COERCION
    # ==============================================

    def test_coerce_identical_type(self):

        expression = self.context.coerce(
            self.name,
            self.string,
        )

        self.assertIs(
            expression,
            self.name,
        )

    def test_coerce_integer_to_long(self):

        source = ir.literal(
            10,
            self.integer,
        )

        expression = self.context.coerce(
            source,
            self.long,
        )

        self.assertIsInstance(
            expression,
            ir.CastExpression,
        )

        self.assertEqual(
            expression.data_type,
            self.long,
        )

    def test_coerce_integer_to_double(self):

        expression = self.context.coerce(
            ir.literal(10, self.integer),
            self.double,
        )

        self.assertEqual(
            expression.data_type,
            self.double,
        )

    def test_coerce_long_to_integer_rejected(self):

        self.assert_handler_error(
            lambda: self.context.coerce(
                ir.literal(10, self.long),
                self.integer,
            ),
            context=self.context,
        )

    def test_coerce_string_to_integer_rejected(self):

        self.assert_handler_error(
            lambda: self.context.coerce(
                self.name,
                self.integer,
            ),
            context=self.context,
        )

    def test_coerce_non_nullable_to_nullable(self):

        expression = self.context.coerce(
            self.name,
            self.nullable_string,
        )

        self.assertIs(
            expression,
            self.name,
        )

    def test_coerce_nullable_to_non_nullable_rejected(self):

        source = ir.column(
            ("nickname",),
            self.nullable_string,
        )

        self.assert_handler_error(
            lambda: self.context.coerce(
                source,
                self.string,
            ),
            context=self.context,
        )

    def test_coerce_null_to_nullable_type(self):

        source = ir.literal(
            None,
            self.null_type,
        )

        expression = self.context.coerce(
            source,
            self.nullable_string,
        )

        self.assertEqual(
            expression.data_type,
            self.nullable_string,
        )

        self.assertIsNone(
            expression.value
        )

    def test_coerce_null_to_non_nullable_rejected(self):

        self.assert_handler_error(
            lambda: self.context.coerce(
                ir.literal(
                    None,
                    self.null_type,
                ),
                self.string,
            ),
            context=self.context,
        )

    def test_coerce_preserves_source_nullability(self):

        source = ir.column(
            ("age",),
            self.integer.with_nullable(True),
        )

        expression = self.context.coerce(
            source,
            self.long.with_nullable(True),
        )

        self.assertTrue(
            expression.data_type.nullable
        )

        self.assertEqual(
            expression.data_type.name,
            "long",
        )

    def test_coerce_invalid_expression(self):

        self.assert_handler_error(
            lambda: self.context.coerce(
                "invalid",
                self.string,
            ),
            context=self.context,
        )

    def test_coerce_invalid_target_type(self):

        self.assert_handler_error(
            lambda: self.context.coerce(
                self.name,
                LogicalType(name="unknown"),
            ),
            context=self.context,
        )

    def test_coerce_many(self):

        expressions = self.context.coerce_many(
            (
                ir.literal(1, self.integer),
                ir.literal(2, self.long),
            ),
            self.long,
        )

        self.assertEqual(
            len(expressions),
            2,
        )

        self.assertTrue(
            all(
                expression.data_type == self.long
                for expression in expressions
            )
        )

    def test_coerce_many_empty_sequence(self):

        self.assertEqual(
            self.context.coerce_many(
                (),
                self.long,
            ),
            (),
        )

    def test_coerce_to_common_type(self):

        common, expressions = (
            self.context.coerce_to_common_type(
                (
                    ir.literal(
                        1,
                        self.integer,
                    ),
                    ir.literal(
                        2,
                        self.long,
                    ),
                )
            )
        )

        self.assertEqual(
            common,
            self.long,
        )

        self.assertEqual(
            len(expressions),
            2,
        )

        self.assertIsInstance(
            expressions[0],
            ir.CastExpression,
        )

    def test_complex_identical_type_coercion(self):

        array_type = LogicalType(
            name="array",
            element_type=self.string,
        )

        source = ir.literal(
            ["a", "b"],
            array_type,
        )

        expression = self.context.coerce(
            source,
            array_type,
        )

        self.assertIs(
            expression,
            source,
        )

    def test_complex_widening_requires_specialized_handler(self):

        source_type = LogicalType(
            name="array",
            element_type=self.integer,
        )

        target_type = LogicalType(
            name="array",
            element_type=self.long,
        )

        source = ir.literal(
            [1, 2],
            source_type,
        )

        self.assert_handler_error(
            lambda: self.context.coerce(
                source,
                target_type,
            ),
            context=self.context,
        )

    # ==============================================
    # 13 - EXPLICIT CASTING
    # ==============================================

    def test_explicit_string_to_integer_cast(self):

        expression = self.context.explicit_cast(
            self.name,
            self.integer,
        )

        self.assertIsInstance(
            expression,
            ir.CastExpression,
        )

        self.assertEqual(
            expression.data_type,
            self.integer,
        )

    def test_explicit_cast_uses_strict_mode(self):

        expression = self.context.explicit_cast(
            self.name,
            self.integer,
        )

        self.assertEqual(
            expression.mode,
            ir.CastMode.STRICT,
        )

    def test_explicit_cast_uses_safe_error_policy(self):

        context = self.make_cast_context(
            error_policy="return_null"
        )

        expression = context.explicit_cast(
            context.get_expression(
                "value"
            ),
            context.get_type_parameter(
                "target_type"
            ),
        )

        self.assertEqual(
            expression.mode,
            ir.CastMode.SAFE,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_explicit_cast_mode_override(self):

        expression = self.context.explicit_cast(
            self.name,
            self.integer,
            mode=ir.CastMode.SAFE,
        )

        self.assertEqual(
            expression.mode,
            ir.CastMode.SAFE,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_explicit_cast_preserves_nullability(self):

        source = ir.column(
            ("nickname",),
            self.nullable_string,
        )

        expression = self.context.explicit_cast(
            source,
            self.integer,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_explicit_cast_respects_nullable_target(self):

        expression = self.context.explicit_cast(
            self.name,
            self.integer.with_nullable(True),
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_explicit_cast_from_null(self):

        expression = self.context.explicit_cast(
            ir.literal(
                None,
                self.null_type,
            ),
            self.integer,
        )

        self.assertTrue(
            expression.data_type.nullable
        )

    def test_explicit_cast_unsupported_conversion(self):

        array_type = LogicalType(
            name="array",
            element_type=self.string,
        )

        self.assert_handler_error(
            lambda: self.context.explicit_cast(
                self.name,
                array_type,
            ),
            context=self.context,
        )

    def test_explicit_cast_invalid_mode(self):

        self.assert_handler_error(
            lambda: self.context.explicit_cast(
                self.name,
                self.integer,
                mode="invalid",
            ),
            context=self.context,
        )

    def test_explicit_cast_invalid_expression(self):

        self.assert_handler_error(
            lambda: self.context.explicit_cast(
                "invalid",
                self.integer,
            ),
            context=self.context,
        )

    # ==============================================
    # 14 - RUNTIME OBLIGATIONS
    # ==============================================

    def test_runtime_check_creation(self):

        check = self.context.runtime_check(
            "example_check"
        )

        self.assertIsInstance(
            check,
            RuntimeCheck,
        )

        self.assertEqual(
            check.kind,
            "example_check",
        )

    def test_runtime_check_node_id(self):

        check = self.context.runtime_check(
            "example_check"
        )

        self.assertEqual(
            check.node_id,
            self.context.node_id,
        )

    def test_runtime_check_operation(self):

        check = self.context.runtime_check(
            "example_check"
        )

        self.assertEqual(
            check.operation,
            self.context.operation,
        )

    def test_runtime_check_field_pointer(self):

        check = self.context.runtime_check(
            "example_check",
            field_pointer=(
                "#/properties/result"
            ),
        )

        self.assertEqual(
            check.field_pointer,
            "#/properties/result",
        )

    def test_runtime_check_details(self):

        check = self.context.runtime_check(
            "example_check",
            details={
                "port": "value",
                "minimum": 0,
            },
        )

        self.assertEqual(
            check.details["port"],
            "value",
        )

        self.assertEqual(
            check.details["minimum"],
            0,
        )

    def test_runtime_check_empty_details(self):

        check = self.context.runtime_check(
            "example_check"
        )

        self.assertEqual(
            dict(check.details),
            {},
        )

    def test_runtime_check_empty_kind_rejected(self):

        self.assert_handler_error(
            lambda: self.context.runtime_check(
                ""
            ),
            context=self.context,
        )

    def test_runtime_check_whitespace_kind_rejected(self):

        self.assert_handler_error(
            lambda: self.context.runtime_check(
                "   "
            ),
            context=self.context,
        )

    def test_runtime_check_invalid_details(self):

        self.assert_handler_error(
            lambda: self.context.runtime_check(
                "example_check",
                details=[],
            ),
            context=self.context,
        )

    def test_runtime_check_details_are_immutable(self):

        check = self.context.runtime_check(
            "example_check",
            details={
                "ports": ["value"],
            },
        )

        self.assertEqual(
            check.details["ports"],
            ("value",),
        )

        with self.assertRaises(TypeError):

            check.details["ports"] = ()

    def test_runtime_check_details_are_isolated(self):

        details = {
            "ports": ["value"],
        }

        check = self.context.runtime_check(
            "example_check",
            details=details,
        )

        details["ports"].append(
            "unexpected"
        )

        self.assertEqual(
            check.details["ports"],
            ("value",),
        )

    # ==============================================
    # 15 - HANDLER RESULT
    # ==============================================

    def test_handler_result_creation(self):

        result = HandlerResult(
            expression=self.name
        )

        self.assertIsInstance(
            result,
            HandlerResult,
        )

        self.assertEqual(
            result.expression,
            self.name,
        )

    def test_handler_result_data_type(self):

        result = HandlerResult(
            expression=self.name
        )

        self.assertEqual(
            result.data_type,
            self.string,
        )

    def test_handler_result_no_runtime_checks(self):

        result = HandlerResult(
            expression=self.name
        )

        self.assertEqual(
            result.runtime_checks,
            (),
        )

        self.assertEqual(
            result.runtime_check_count,
            0,
        )

    def test_handler_result_with_runtime_checks(self):

        check = self.context.runtime_check(
            "example_check"
        )

        result = HandlerResult(
            expression=self.name,
            runtime_checks=(check,),
        )

        self.assertEqual(
            result.runtime_check_count,
            1,
        )

    def test_handler_result_invalid_expression(self):

        self.assert_handler_error(
            lambda: HandlerResult(
                expression="invalid"
            )
        )

    def test_handler_result_invalid_runtime_check(self):

        self.assert_handler_error(
            lambda: HandlerResult(
                expression=self.name,
                runtime_checks=("invalid",),
            )
        )

    def test_handler_result_invalid_runtime_check_kind(self):

        check = RuntimeCheck(
            kind="",
            node_id=self.context.node_id,
            operation=self.context.operation,
        )

        self.assert_handler_error(
            lambda: HandlerResult(
                expression=self.name,
                runtime_checks=(check,),
            )
        )

    def test_handler_result_freezes_runtime_check_collection(self):

        check = self.context.runtime_check(
            "example_check"
        )

        checks = [check]

        result = HandlerResult(
            expression=self.name,
            runtime_checks=checks,
        )

        checks.clear()

        self.assertEqual(
            result.runtime_check_count,
            1,
        )

    def test_handler_result_freezes_runtime_check_details(self):

        details = {
            "ports": ["value"],
        }

        check = RuntimeCheck(
            kind="example_check",
            node_id=self.context.node_id,
            operation=self.context.operation,
            details=details,
        )

        result = HandlerResult(
            expression=self.name,
            runtime_checks=(check,),
        )

        details["ports"].append(
            "unexpected"
        )

        self.assertEqual(
            result.runtime_checks[0]
            .details["ports"],
            ("value",),
        )

    def test_handler_result_is_frozen(self):

        result = HandlerResult(
            expression=self.name
        )

        with self.assertRaises(
            FrozenInstanceError
        ):

            result.expression = None

    def test_handler_result_serialization(self):

        result = HandlerResult(
            expression=self.name
        )

        serialized = result.to_dict()

        self.assertEqual(
            serialized["expression"]["kind"],
            "column",
        )

        self.assertEqual(
            serialized["runtime_checks"],
            [],
        )

    def test_handler_result_runtime_check_serialization(self):

        result = HandlerResult(
            expression=self.name,
            runtime_checks=(
                self.context.runtime_check(
                    "example_check",
                    details={
                        "ports": ["value"],
                    },
                ),
            ),
        )

        serialized = result.to_dict()

        self.assertEqual(
            serialized["runtime_checks"][0]
            ["details"]["ports"],
            ["value"],
        )

        json.dumps(
            serialized,
            allow_nan=False,
        )

    # ==============================================
    # 16 - RESULT VALIDATION
    # ==============================================

    def test_context_result_success(self):

        result = self.context.result(
            self.name
        )

        self.assertEqual(
            result.data_type,
            self.string,
        )

    def test_result_rejects_wrong_type(self):

        self.assert_handler_error(
            lambda: self.context.result(
                ir.literal(
                    10,
                    self.integer,
                )
            ),
            context=self.context,
        )

    def test_result_rejects_additional_nullability(self):

        expression = ir.column(
            ("nickname",),
            self.nullable_string,
        )

        self.assert_handler_error(
            lambda: self.context.result(
                expression
            ),
            context=self.context,
        )

    def test_result_accepts_nullable_expected_type(self):

        context = self.make_nullable_context()

        result = context.result(
            context.get_expression(
                "value"
            )
        )

        self.assertTrue(
            result.data_type.nullable
        )

    def test_result_accepts_more_precise_nullability(self):

        context = self.make_nullable_context()

        result = context.result(
            self.name
        )

        self.assertFalse(
            result.data_type.nullable
        )

    def test_result_rejects_implicit_output_widening(self):

        context = self.make_cast_context()

        self.assert_handler_error(
            lambda: context.result(
                ir.literal(
                    10,
                    self.integer,
                )
            ),
            context=context,
        )

    def test_result_rejects_incorrect_runtime_check_node(self):

        check = RuntimeCheck(
            kind="example_check",
            node_id="incorrect_node",
            operation=self.context.operation,
        )

        self.assert_handler_error(
            lambda: self.context.result(
                self.name,
                runtime_checks=(check,),
            ),
            context=self.context,
        )

    def test_result_rejects_incorrect_runtime_check_operation(self):

        check = RuntimeCheck(
            kind="example_check",
            node_id=self.context.node_id,
            operation="incorrect.operation",
        )

        self.assert_handler_error(
            lambda: self.context.result(
                self.name,
                runtime_checks=(check,),
            ),
            context=self.context,
        )

    def test_validate_handler_result_directly(self):

        result = HandlerResult(
            expression=self.name
        )

        self.assertIsNone(
            validate_handler_result(
                self.context,
                result,
            )
        )

    def test_validate_handler_result_rejects_raw_expression(self):

        self.assert_handler_error(
            lambda: validate_handler_result(
                self.context,
                self.name,
            ),
            context=self.context,
        )

    def test_validate_handler_result_rejects_wrong_output_type(self):

        result = HandlerResult(
            expression=ir.literal(
                10,
                self.integer,
            )
        )

        self.assert_handler_error(
            lambda: validate_handler_result(
                self.context,
                result,
            ),
            context=self.context,
        )

    def test_result_rejects_nested_nullability_widening(self):

        expected_type = LogicalType(
            name="array",
            element_type=self.string,
        )

        actual_type = LogicalType(
            name="array",
            element_type=self.nullable_string,
        )

        node = replace(
            self.context.node,
            output_type=expected_type,
        )

        context = HandlerContext(
            node=node,
            inputs=self.context.inputs,
            types=self.context.types,
        )

        expression = ir.literal(
            ["a", None],
            actual_type,
        )

        self.assert_handler_error(
            lambda: context.result(
                expression
            ),
            context=context,
        )

    # ==============================================
    # 17 - MUTABLE VALUE CONVERSION
    # ==============================================

    def test_mutable_value_scalar(self):

        self.assertEqual(
            mutable_value("Alice"),
            "Alice",
        )

    def test_mutable_value_tuple(self):

        self.assertEqual(
            mutable_value((1, 2, 3)),
            [1, 2, 3],
        )

    def test_mutable_value_mapping_proxy(self):

        original = MappingProxyType(
            {
                "name": "Alice",
            }
        )

        result = mutable_value(
            original
        )

        self.assertIsInstance(
            result,
            dict,
        )

        self.assertEqual(
            result,
            {"name": "Alice"},
        )

    def test_mutable_value_nested_collections(self):

        original = ir.freeze_value(
            {
                "items": [
                    {
                        "name": "Alice",
                    }
                ]
            }
        )

        result = mutable_value(
            original
        )

        self.assertEqual(
            result,
            {
                "items": [
                    {
                        "name": "Alice",
                    }
                ]
            },
        )

    def test_mutable_value_preserves_decimal(self):

        value = Decimal("123.45")

        result = mutable_value(
            value
        )

        self.assertIsInstance(
            result,
            Decimal,
        )

        self.assertEqual(
            result,
            value,
        )

    def test_mutable_value_isolated_from_original(self):

        original = ir.freeze_value(
            {
                "values": [1, 2],
            }
        )

        result = mutable_value(
            original
        )

        result["values"].append(3)

        self.assertEqual(
            original["values"],
            (1, 2),
        )

    # ==============================================
    # 18 - HANDLER CONTRACT INTEGRATION
    # ==============================================

    def test_direct_mapping_handler_contract(self):

        def handle_direct(
            context: HandlerContext,
        ) -> HandlerResult:

            return context.result(
                context.get_expression(
                    "value"
                )
            )

        handler: TransformationHandler = (
            handle_direct
        )

        result = handler(
            self.context
        )

        self.assertEqual(
            result.expression.path,
            ("name",),
        )

    def test_concat_handler_contract(self):

        context = self.make_concat_context()

        def handle_concat(
            context: HandlerContext,
        ) -> HandlerResult:

            expression = ir.function(
                "concat_ws",
                ir.native(
                    context.get_string_parameter(
                        "delimiter"
                    )
                ),
                *context.get_expressions(
                    "values"
                ),
                data_type=context.output_type,
            )

            return context.result(
                expression
            )

        result = handle_concat(
            context
        )

        self.assertEqual(
            result.expression.function,
            "concat_ws",
        )

        self.assertEqual(
            len(
                result.expression.arguments
            ),
            3,
        )

    def test_explicit_cast_handler_contract(self):

        context = self.make_cast_context(
            error_policy="return_null"
        )

        def handle_cast(
            context: HandlerContext,
        ) -> HandlerResult:

            expression = context.explicit_cast(
                context.get_expression(
                    "value"
                ),
                context.get_type_parameter(
                    "target_type"
                ),
            )

            return context.result(
                expression
            )

        result = handle_cast(
            context
        )

        self.assertEqual(
            result.expression.mode,
            ir.CastMode.SAFE,
        )

        self.assertTrue(
            result.data_type.nullable
        )

    def test_chained_node_handler_input(self):

        first = self.fixture.node(
            "string.trim",
            bindings={
                "value": [
                    self.fixture.source(
                        "name"
                    )
                ]
            },
            node_id="n1",
            target=None,
        )

        second = self.fixture.node(
            "string.upper",
            bindings={
                "value": [
                    self.fixture.reference(
                        "n1"
                    )
                ]
            },
            node_id="n2",
        )

        context = self.make_context(
            [first, second]
        )

        item = context.get_input(
            "value"
        )

        self.assertTrue(
            item.is_node
        )

        self.assertFalse(
            item.is_source
        )

        self.assertFalse(
            item.is_literal
        )

        self.assertIsInstance(
            item.expression,
            ir.NodeReferenceExpression,
        )

        self.assertEqual(
            item.expression.node_id,
            "n1",
        )

    def test_chained_transformation_handler_contract(self):

        first = self.fixture.node(
            "string.trim",
            bindings={
                "value": [
                    self.fixture.source(
                        "name"
                    )
                ]
            },
            node_id="n1",
            target=None,
        )

        second = self.fixture.node(
            "string.upper",
            bindings={
                "value": [
                    self.fixture.reference(
                        "n1"
                    )
                ]
            },
            node_id="n2",
        )

        context = self.make_context(
            [first, second]
        )

        result = context.result(
            ir.function(
                "upper",
                context.get_expression(
                    "value"
                ),
                data_type=context.output_type,
            )
        )

        self.assertEqual(
            ir.get_node_references(
                result.expression
            ),
            ("n1",),
        )

    def test_structural_handler_metadata_contract(self):

        context = self.make_object_context()

        fields = tuple(
            ir.NamedExpression(
                name=item.metadata[
                    "field_name"
                ],
                value=item.expression,
            )
            for item in context.get_inputs(
                "fields"
            )
        )

        expression = ir.StructExpression(
            fields=fields,
            data_type=context.output_type,
        )

        result = context.result(
            expression
        )

        self.assertEqual(
            tuple(
                field.name
                for field in result.expression.fields
            ),
            (
                "fullName",
                "age",
            ),
        )

    def test_handler_result_with_additional_obligation(self):

        check = self.context.runtime_check(
            "example_check",
            details={
                "port": "value",
            },
        )

        result = self.context.result(
            self.context.get_expression(
                "value"
            ),
            runtime_checks=(check,),
        )

        self.assertEqual(
            result.runtime_check_count,
            1,
        )

    def test_stage_one_checks_not_automatically_duplicated(self):

        node = self.fixture.node(
            "basic.direct",
            bindings={
                "value": [
                    self.fixture.source(
                        "nickname"
                    )
                ]
            },
        )

        context = self.make_context(
            [node]
        )

        self.assertTrue(
            len(
                context.node.runtime_checks
            ) > 0
        )

        result = context.result(
            context.get_expression(
                "value"
            )
        )

        self.assertEqual(
            result.runtime_check_count,
            0,
        )

    def test_handler_error_preserves_context(self):

        def invalid_handler(
            context: HandlerContext,
        ) -> HandlerResult:

            return context.result(
                context.get_expression(
                    "unknown_port"
                )
            )

        self.assert_handler_error(
            lambda: invalid_handler(
                self.context
            ),
            context=self.context,
        )


# ==================================================
# STAGE 2A - HANDLER DISPATCHER TESTS
# ==================================================

from app.compiler.handlers.dispatcher import (
    DISPATCHER_STAGE,
    HandlerRegistration,
    RegistryHandlerReference,
    HandlerCoverageReport,
    HandlerDispatcher,
    dispatcher_error,
    validate_handler_id,
    create_dispatcher,
)


class TestHandlerDispatcher(unittest.TestCase):

    # ==============================================
    # TEST FIXTURE
    # ==============================================

    def setUp(self):

        self.fixture = TestHandlerBase()
        self.fixture.setUp()

        self.handler_context = self.fixture.context

        self.semantic_fixture = self.fixture.fixture

        node = self.semantic_fixture.node(
            "basic.direct",
            bindings={
                "value": [
                    self.semantic_fixture.source("name")
                ]
            },
        )

        self.compilation_context = (
            self.semantic_fixture.make_context(
                [node]
            )
        )

        self.dispatcher = HandlerDispatcher()

        self.direct_id = "basic.direct.v1"

        self.concat_id = "string.concat.v1"

    @staticmethod
    def handle_direct(
        context: HandlerContext,
    ) -> HandlerResult:

        return context.result(
            context.get_expression("value")
        )

    @staticmethod
    def handle_concat(
        context: HandlerContext,
    ) -> HandlerResult:

        expression = ir.function(
            "concat_ws",
            ir.native(
                context.get_string_parameter(
                    "delimiter"
                )
            ),
            *context.get_expressions("values"),
            data_type=context.output_type,
        )

        return context.result(expression)

    @staticmethod
    def coverage_only_handler(
        context: HandlerContext,
    ) -> HandlerResult:
        """
        Test-only callable used to verify
        registration coverage.

        This is deliberately not a production
        transformation implementation.
        """

        raise AssertionError(
            "Coverage-only handler must not execute."
        )

    def register_direct(self):

        self.dispatcher.register(
            self.direct_id,
            self.handle_direct,
        )

    def get_required_handler_ids(self):

        return tuple(
            reference.handler_id
            for reference in
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

    def make_complete_handlers(self):

        return {
            handler_id: self.coverage_only_handler
            for handler_id in
            self.get_required_handler_ids()
        }

    def assert_dispatcher_error(
        self,
        callback,
        *,
        context=None,
    ):

        with self.assertRaises(
            CompilationError
        ) as captured:

            callback()

        error = captured.exception

        self.assertEqual(
            error.stage,
            DISPATCHER_STAGE,
        )

        if context is not None:

            self.assertEqual(
                error.node_id,
                context.node_id,
            )

            self.assertEqual(
                error.operation,
                context.operation,
            )

            self.assertEqual(
                error.field_pointer,
                context.target,
            )

        return error

    # ==============================================
    # 01 - HANDLER ID VALIDATION
    # ==============================================

    def test_valid_handler_id(self):

        self.assertIsNone(
            validate_handler_id(
                "basic.direct.v1"
            )
        )

    def test_empty_handler_id_rejected(self):

        self.assert_dispatcher_error(
            lambda: validate_handler_id("")
        )

    def test_whitespace_handler_id_rejected(self):

        self.assert_dispatcher_error(
            lambda: validate_handler_id("   ")
        )

    def test_leading_whitespace_rejected(self):

        self.assert_dispatcher_error(
            lambda: validate_handler_id(
                " basic.direct.v1"
            )
        )

    def test_trailing_whitespace_rejected(self):

        self.assert_dispatcher_error(
            lambda: validate_handler_id(
                "basic.direct.v1 "
            )
        )

    def test_non_string_handler_id_rejected(self):

        for value in (
            None,
            10,
            True,
            [],
            {},
        ):

            with self.subTest(value=value):

                self.assert_dispatcher_error(
                    lambda: validate_handler_id(
                        value
                    )
                )

    # ==============================================
    # 02 - HANDLER REGISTRATION MODEL
    # ==============================================

    def test_registration_creation(self):

        registration = HandlerRegistration(
            handler_id=self.direct_id,
            handler=self.handle_direct,
        )

        self.assertEqual(
            registration.handler_id,
            self.direct_id,
        )

        self.assertTrue(
            callable(registration.handler)
        )

    def test_registration_invalid_handler_id(self):

        self.assert_dispatcher_error(
            lambda: HandlerRegistration(
                handler_id="",
                handler=self.handle_direct,
            )
        )

    def test_registration_non_callable_rejected(self):

        self.assert_dispatcher_error(
            lambda: HandlerRegistration(
                handler_id=self.direct_id,
                handler="invalid",
            )
        )

    def test_registration_is_frozen(self):

        registration = HandlerRegistration(
            handler_id=self.direct_id,
            handler=self.handle_direct,
        )

        with self.assertRaises(
            FrozenInstanceError
        ):

            registration.handler_id = "changed"

    # ==============================================
    # 03 - REGISTRY HANDLER REFERENCE
    # ==============================================

    def test_registry_reference_creation(self):

        reference = RegistryHandlerReference(
            operation_id="basic.direct",
            operation_version=1,
            handler_id=self.direct_id,
        )

        self.assertEqual(
            reference.operation_id,
            "basic.direct",
        )

        self.assertEqual(
            reference.operation_version,
            1,
        )

        self.assertEqual(
            reference.handler_id,
            self.direct_id,
        )

    def test_registry_reference_invalid_operation(self):

        for value in ("", "   ", None, 10):

            with self.subTest(value=value):

                self.assert_dispatcher_error(
                    lambda: RegistryHandlerReference(
                        operation_id=value,
                        operation_version=1,
                        handler_id=self.direct_id,
                    )
                )

    def test_registry_reference_invalid_version(self):

        for value in (
            0,
            -1,
            True,
            1.0,
            "1",
            None,
        ):

            with self.subTest(value=value):

                self.assert_dispatcher_error(
                    lambda: RegistryHandlerReference(
                        operation_id="basic.direct",
                        operation_version=value,
                        handler_id=self.direct_id,
                    )
                )

    def test_registry_reference_invalid_handler_id(self):

        self.assert_dispatcher_error(
            lambda: RegistryHandlerReference(
                operation_id="basic.direct",
                operation_version=1,
                handler_id="",
            )
        )

    def test_registry_reference_serialization(self):

        reference = RegistryHandlerReference(
            operation_id="basic.direct",
            operation_version=1,
            handler_id=self.direct_id,
        )

        self.assertEqual(
            reference.to_dict(),
            {
                "operation_id": "basic.direct",
                "operation_version": 1,
                "handler_id": self.direct_id,
            },
        )

    def test_registry_reference_is_frozen(self):

        reference = RegistryHandlerReference(
            operation_id="basic.direct",
            operation_version=1,
            handler_id=self.direct_id,
        )

        with self.assertRaises(
            FrozenInstanceError
        ):

            reference.operation_version = 2

    # ==============================================
    # 04 - DISPATCHER INITIALIZATION
    # ==============================================

    def test_empty_dispatcher(self):

        self.assertEqual(
            self.dispatcher.handler_count,
            0,
        )

        self.assertEqual(
            self.dispatcher.get_handler_ids(),
            (),
        )

    def test_dispatcher_initially_unsealed(self):

        self.assertFalse(
            self.dispatcher.is_sealed
        )

    def test_dispatcher_constructor_registration(self):

        dispatcher = HandlerDispatcher(
            {
                self.direct_id:
                    self.handle_direct,
            }
        )

        self.assertEqual(
            dispatcher.handler_count,
            1,
        )

        self.assertTrue(
            dispatcher.has_handler(
                self.direct_id
            )
        )

    def test_constructor_isolates_input_mapping(self):

        handlers = {
            self.direct_id:
                self.handle_direct,
        }

        dispatcher = HandlerDispatcher(
            handlers
        )

        handlers.clear()

        self.assertEqual(
            dispatcher.handler_count,
            1,
        )

    def test_handlers_mapping_is_read_only(self):

        self.register_direct()

        with self.assertRaises(TypeError):

            self.dispatcher.handlers[
                "new.handler"
            ] = self.handle_direct

    def test_handlers_mapping_is_snapshot(self):

        snapshot = self.dispatcher.handlers

        self.register_direct()

        self.assertEqual(
            len(snapshot),
            0,
        )

        self.assertEqual(
            len(self.dispatcher.handlers),
            1,
        )

    # ==============================================
    # 05 - SINGLE HANDLER REGISTRATION
    # ==============================================

    def test_register_single_handler(self):

        self.register_direct()

        self.assertEqual(
            self.dispatcher.handler_count,
            1,
        )

    def test_register_multiple_individual_handlers(self):

        self.register_direct()

        self.dispatcher.register(
            self.concat_id,
            self.handle_concat,
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            2,
        )

    def test_duplicate_registration_rejected(self):

        self.register_direct()

        self.assert_dispatcher_error(
            self.register_direct
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            1,
        )

    def test_duplicate_cannot_replace_original(self):

        self.register_direct()

        original = self.dispatcher.get_handler(
            self.direct_id
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register(
                self.direct_id,
                self.handle_concat,
            )
        )

        self.assertIs(
            self.dispatcher.get_handler(
                self.direct_id
            ),
            original,
        )

    def test_register_invalid_id(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register(
                "",
                self.handle_direct,
            )
        )

    def test_register_non_callable(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register(
                self.direct_id,
                None,
            )
        )

    # ==============================================
    # 06 - BATCH REGISTRATION
    # ==============================================

    def test_register_mapping(self):

        self.dispatcher.register_many(
            {
                self.direct_id:
                    self.handle_direct,

                self.concat_id:
                    self.handle_concat,
            }
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            2,
        )

    def test_register_registration_objects(self):

        registrations = (
            HandlerRegistration(
                self.direct_id,
                self.handle_direct,
            ),

            HandlerRegistration(
                self.concat_id,
                self.handle_concat,
            ),
        )

        self.dispatcher.register_many(
            registrations
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            2,
        )

    def test_register_generator(self):

        registrations = (
            HandlerRegistration(
                handler_id,
                self.handle_direct,
            )
            for handler_id in (
                "test.first.v1",
                "test.second.v1",
            )
        )

        self.dispatcher.register_many(
            registrations
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            2,
        )

    def test_register_empty_mapping(self):

        self.dispatcher.register_many({})

        self.assertEqual(
            self.dispatcher.handler_count,
            0,
        )

    def test_register_empty_iterable(self):

        self.dispatcher.register_many(())

        self.assertEqual(
            self.dispatcher.handler_count,
            0,
        )

    def test_duplicate_within_batch_rejected(self):

        registrations = (
            HandlerRegistration(
                self.direct_id,
                self.handle_direct,
            ),

            HandlerRegistration(
                self.direct_id,
                self.handle_concat,
            ),
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                registrations
            )
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            0,
        )

    def test_batch_existing_duplicate_is_atomic(self):

        self.register_direct()

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                {
                    self.concat_id:
                        self.handle_concat,

                    self.direct_id:
                        self.handle_direct,
                }
            )
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            1,
        )

        self.assertFalse(
            self.dispatcher.has_handler(
                self.concat_id
            )
        )

    def test_batch_invalid_callable_is_atomic(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                {
                    self.direct_id:
                        self.handle_direct,

                    self.concat_id:
                        None,
                }
            )
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            0,
        )

    def test_batch_invalid_registration_is_atomic(self):

        registrations = (
            HandlerRegistration(
                self.direct_id,
                self.handle_direct,
            ),

            "invalid registration",
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                registrations
            )
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            0,
        )

    def test_batch_invalid_container(self):

        for value in (
            None,
            10,
            True,
            "invalid",
            b"invalid",
        ):

            with self.subTest(value=value):

                self.assert_dispatcher_error(
                    lambda:
                    self.dispatcher.register_many(
                        value
                    )
                )

    def test_batch_rejects_raw_tuple_pairs(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                [
                    (
                        self.direct_id,
                        self.handle_direct,
                    )
                ]
            )
        )

    def test_failed_batch_preserves_existing_handlers(self):

        self.register_direct()

        before = dict(
            self.dispatcher.handlers
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                {
                    self.concat_id:
                        self.handle_concat,

                    "invalid.handler":
                        123,
                }
            )
        )

        self.assertEqual(
            dict(self.dispatcher.handlers),
            before,
        )

    # ==============================================
    # 07 - HANDLER LOOKUP
    # ==============================================

    def test_has_registered_handler(self):

        self.register_direct()

        self.assertTrue(
            self.dispatcher.has_handler(
                self.direct_id
            )
        )

    def test_has_missing_handler(self):

        self.assertFalse(
            self.dispatcher.has_handler(
                self.direct_id
            )
        )

    def test_has_handler_invalid_id(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.has_handler("")
        )

    def test_get_registered_handler(self):

        self.register_direct()

        handler = self.dispatcher.get_handler(
            self.direct_id
        )

        self.assertIs(
            handler,
            self.handle_direct,
        )

    def test_get_missing_handler(self):

        error = self.assert_dispatcher_error(
            lambda: self.dispatcher.get_handler(
                self.direct_id
            )
        )

        self.assertIn(
            self.direct_id,
            str(error),
        )

    def test_get_handler_invalid_id(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.get_handler(
                None
            )
        )

    def test_handler_ids_sorted(self):

        self.dispatcher.register_many(
            {
                "z.handler.v1":
                    self.handle_direct,

                "a.handler.v1":
                    self.handle_direct,

                "m.handler.v1":
                    self.handle_direct,
            }
        )

        self.assertEqual(
            self.dispatcher.get_handler_ids(),
            (
                "a.handler.v1",
                "m.handler.v1",
                "z.handler.v1",
            ),
        )

    def test_lookup_is_case_sensitive(self):

        self.register_direct()

        self.assertFalse(
            self.dispatcher.has_handler(
                "BASIC.DIRECT.V1"
            )
        )

    # ==============================================
    # 08 - REAL REGISTRY INTEGRATION
    # ==============================================

    def test_registry_contains_81_enabled_operations(self):

        references = (
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

        self.assertEqual(
            len(references),
            81,
        )

    def test_registry_contains_81_unique_handler_ids(self):

        handler_ids = (
            self.get_required_handler_ids()
        )

        self.assertEqual(
            len(set(handler_ids)),
            81,
        )

    def test_registry_reference_types(self):

        references = (
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

        self.assertTrue(
            all(
                isinstance(
                    reference,
                    RegistryHandlerReference,
                )
                for reference in references
            )
        )

    def test_registry_operation_versions(self):

        references = (
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

        self.assertTrue(
            all(
                reference.operation_version == 1
                for reference in references
            )
        )

    def test_registry_reference_order_is_deterministic(self):

        references = (
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

        keys = [
            (
                reference.operation_id,
                reference.operation_version,
            )
            for reference in references
        ]

        self.assertEqual(
            keys,
            sorted(keys),
        )

    def test_registry_basic_direct_reference(self):

        self.assertIn(
            self.direct_id,
            self.get_required_handler_ids(),
        )

    def test_registry_string_concat_reference(self):

        self.assertIn(
            self.concat_id,
            self.get_required_handler_ids(),
        )

    def test_registry_handler_ids_match_context(self):

        references = (
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

        for reference in references:

            with self.subTest(
                operation=reference.operation_id
            ):

                expected = (
                    self.compilation_context
                    .get_handler_id(
                        reference.operation_id,
                        reference.operation_version,
                    )
                )

                self.assertEqual(
                    reference.handler_id,
                    expected,
                )

    def test_registry_category_distribution(self):

        expected = {
            "basic": 5,
            "string": 16,
            "datetime": 12,
            "numeric": 13,
            "logical": 19,
            "array": 10,
            "structural": 6,
        }

        actual = {}

        references = (
            self.dispatcher.get_registry_references(
                self.compilation_context
            )
        )

        for reference in references:

            category = (
                reference.operation_id
                .split(".", 1)[0]
            )

            actual[category] = (
                actual.get(category, 0) + 1
            )

        self.assertEqual(
            actual,
            expected,
        )

    def test_registry_invalid_context(self):

        self.assert_dispatcher_error(
            lambda:
            self.dispatcher.get_registry_references(
                None
            )
        )

    # ==============================================
    # 09 - COVERAGE REPORT MODEL
    # ==============================================

    def make_reference(
        self,
        operation_id,
        handler_id,
        version=1,
    ):

        return RegistryHandlerReference(
            operation_id=operation_id,
            operation_version=version,
            handler_id=handler_id,
        )

    def test_empty_coverage_report(self):

        report = HandlerCoverageReport(
            operations=(),
            registered_handler_ids=(),
        )

        self.assertEqual(
            report.operation_count,
            0,
        )

        self.assertEqual(
            report.coverage_percentage,
            100.0,
        )

        self.assertTrue(
            report.is_complete
        )

        self.assertTrue(
            report.is_exact_match
        )

    def test_coverage_report_invalid_reference(self):

        self.assert_dispatcher_error(
            lambda: HandlerCoverageReport(
                operations=("invalid",),
                registered_handler_ids=(),
            )
        )

    def test_coverage_report_invalid_handler_id(self):

        self.assert_dispatcher_error(
            lambda: HandlerCoverageReport(
                operations=(),
                registered_handler_ids=("",),
            )
        )

    def test_coverage_report_duplicate_handler_ids(self):

        self.assert_dispatcher_error(
            lambda: HandlerCoverageReport(
                operations=(),
                registered_handler_ids=(
                    self.direct_id,
                    self.direct_id,
                ),
            )
        )

    def test_coverage_report_duplicate_operations(self):

        reference = self.make_reference(
            "basic.direct",
            self.direct_id,
        )

        self.assert_dispatcher_error(
            lambda: HandlerCoverageReport(
                operations=(
                    reference,
                    reference,
                ),
                registered_handler_ids=(),
            )
        )

    def test_coverage_report_distinct_operation_versions(self):

        report = HandlerCoverageReport(
            operations=(
                self.make_reference(
                    "basic.direct",
                    "basic.direct.v1",
                    version=1,
                ),

                self.make_reference(
                    "basic.direct",
                    "basic.direct.v2",
                    version=2,
                ),
            ),

            registered_handler_ids=(
                "basic.direct.v1",
                "basic.direct.v2",
            ),
        )

        self.assertEqual(
            report.operation_count,
            2,
        )

        self.assertTrue(
            report.is_complete
        )

    def test_multiple_operations_share_handler(self):

        report = HandlerCoverageReport(
            operations=(
                self.make_reference(
                    "test.first",
                    "shared.handler.v1",
                ),

                self.make_reference(
                    "test.second",
                    "shared.handler.v1",
                ),
            ),

            registered_handler_ids=(
                "shared.handler.v1",
            ),
        )

        self.assertEqual(
            report.operation_count,
            2,
        )

        self.assertEqual(
            report.required_handler_count,
            1,
        )

        self.assertEqual(
            report.implemented_operation_count,
            2,
        )

        self.assertEqual(
            report.implemented_handler_count,
            1,
        )

        self.assertEqual(
            report.coverage_percentage,
            100.0,
        )

    def test_shared_handler_missing(self):

        report = HandlerCoverageReport(
            operations=(
                self.make_reference(
                    "test.first",
                    "shared.handler.v1",
                ),

                self.make_reference(
                    "test.second",
                    "shared.handler.v1",
                ),
            ),

            registered_handler_ids=(),
        )

        self.assertEqual(
            report.missing_handler_count,
            1,
        )

        self.assertEqual(
            report.missing_operation_count,
            2,
        )

    def test_coverage_report_sorts_registered_ids(self):

        report = HandlerCoverageReport(
            operations=(),

            registered_handler_ids=(
                "z.handler",
                "a.handler",
            ),
        )

        self.assertEqual(
            report.registered_handler_ids,
            (
                "a.handler",
                "z.handler",
            ),
        )

    def test_coverage_report_is_frozen(self):

        report = HandlerCoverageReport(
            operations=(),
            registered_handler_ids=(),
        )

        with self.assertRaises(
            FrozenInstanceError
        ):

            report.operations = ()

    def test_coverage_report_isolates_collections(self):

        operations = [
            self.make_reference(
                "basic.direct",
                self.direct_id,
            )
        ]

        handlers = [
            self.direct_id
        ]

        report = HandlerCoverageReport(
            operations=operations,
            registered_handler_ids=handlers,
        )

        operations.clear()
        handlers.clear()

        self.assertEqual(
            report.operation_count,
            1,
        )

        self.assertEqual(
            report.registered_handler_count,
            1,
        )

    # ==============================================
    # 10 - ACTUAL REGISTRY COVERAGE
    # ==============================================

    def test_empty_dispatcher_registry_coverage(self):

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            report.operation_count,
            81,
        )

        self.assertEqual(
            report.required_handler_count,
            81,
        )

        self.assertEqual(
            report.registered_handler_count,
            0,
        )

        self.assertEqual(
            report.missing_handler_count,
            81,
        )

        self.assertEqual(
            report.coverage_percentage,
            0.0,
        )

        self.assertFalse(
            report.is_complete
        )

    def test_single_handler_coverage(self):

        self.register_direct()

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            report.implemented_handler_count,
            1,
        )

        self.assertEqual(
            report.missing_handler_count,
            80,
        )

        self.assertAlmostEqual(
            report.coverage_percentage,
            100 / 81,
        )

    def test_two_handler_coverage(self):

        self.register_direct()

        self.dispatcher.register(
            self.concat_id,
            self.handle_concat,
        )

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            report.implemented_operation_count,
            2,
        )

        self.assertEqual(
            report.missing_operation_count,
            79,
        )

    def test_complete_registry_coverage(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            report.operation_count,
            81,
        )

        self.assertEqual(
            report.implemented_handler_count,
            81,
        )

        self.assertEqual(
            report.missing_handler_count,
            0,
        )

        self.assertEqual(
            report.extra_handler_count,
            0,
        )

        self.assertEqual(
            report.coverage_percentage,
            100.0,
        )

        self.assertTrue(
            report.is_complete
        )

        self.assertTrue(
            report.is_exact_match
        )

    def test_missing_handler_identification(self):

        handlers = self.make_complete_handlers()

        handlers.pop(
            self.direct_id
        )

        self.dispatcher.register_many(
            handlers
        )

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            report.missing_handler_ids,
            (self.direct_id,),
        )

        self.assertEqual(
            report.missing_handler_count,
            1,
        )

    def test_extra_handler_identification(self):

        self.dispatcher.register(
            "unknown.handler.v1",
            self.handle_direct,
        )

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            report.extra_handler_ids,
            ("unknown.handler.v1",),
        )

        self.assertEqual(
            report.extra_handler_count,
            1,
        )

        self.assertEqual(
            report.implemented_handler_count,
            0,
        )

    def test_complete_coverage_with_extra_handler(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.register(
            "unknown.handler.v1",
            self.handle_direct,
        )

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertTrue(
            report.is_complete
        )

        self.assertFalse(
            report.is_exact_match
        )

        self.assertEqual(
            report.registered_handler_count,
            82,
        )

    def test_implemented_operations(self):

        self.register_direct()

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertEqual(
            len(report.implemented_operations),
            1,
        )

        self.assertEqual(
            report.implemented_operations[0]
            .operation_id,
            "basic.direct",
        )

    def test_missing_operations(self):

        self.register_direct()

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        missing_ids = {
            operation.handler_id
            for operation in
            report.missing_operations
        }

        self.assertNotIn(
            self.direct_id,
            missing_ids,
        )

        self.assertEqual(
            len(missing_ids),
            80,
        )

    def test_coverage_serialization(self):

        self.register_direct()

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        serialized = report.to_dict()

        self.assertEqual(
            serialized["operation_count"],
            81,
        )

        self.assertEqual(
            serialized["implemented_handler_count"],
            1,
        )

        self.assertEqual(
            serialized["missing_handler_count"],
            80,
        )

        self.assertEqual(
            serialized["coverage_percentage"],
            1.23,
        )

        json.dumps(
            serialized,
            allow_nan=False,
        )

    def test_coverage_deterministic_serialization(self):

        first = HandlerDispatcher(
            {
                self.direct_id:
                    self.handle_direct,

                self.concat_id:
                    self.handle_concat,
            }
        )

        second = HandlerDispatcher(
            {
                self.concat_id:
                    self.handle_concat,

                self.direct_id:
                    self.handle_direct,
            }
        )

        self.assertEqual(
            first.get_coverage(
                self.compilation_context
            ).to_dict(),

            second.get_coverage(
                self.compilation_context
            ).to_dict(),
        )

    def test_coverage_snapshot_isolation(self):

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.register_direct()

        self.assertEqual(
            report.registered_handler_count,
            0,
        )

        self.assertEqual(
            self.dispatcher.get_coverage(
                self.compilation_context
            ).registered_handler_count,
            1,
        )

    # ==============================================
    # 11 - COVERAGE VALIDATION
    # ==============================================

    def test_validate_complete_coverage(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        report = self.dispatcher.validate_coverage(
            self.compilation_context
        )

        self.assertTrue(
            report.is_exact_match
        )

    def test_validate_incomplete_coverage(self):

        error = self.assert_dispatcher_error(
            lambda:
            self.dispatcher.validate_coverage(
                self.compilation_context
            )
        )

        self.assertIn(
            "81",
            str(error),
        )

    def test_validate_missing_single_handler(self):

        handlers = self.make_complete_handlers()

        handlers.pop(
            self.direct_id
        )

        self.dispatcher.register_many(
            handlers
        )

        error = self.assert_dispatcher_error(
            lambda:
            self.dispatcher.validate_coverage(
                self.compilation_context
            )
        )

        self.assertIn(
            self.direct_id,
            str(error),
        )

    def test_validate_rejects_extra_handlers(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.register(
            "extra.handler.v1",
            self.handle_direct,
        )

        error = self.assert_dispatcher_error(
            lambda:
            self.dispatcher.validate_coverage(
                self.compilation_context
            )
        )

        self.assertIn(
            "extra.handler.v1",
            str(error),
        )

    def test_validate_permits_extra_when_configured(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.register(
            "extra.handler.v1",
            self.handle_direct,
        )

        report = self.dispatcher.validate_coverage(
            self.compilation_context,
            reject_extra=False,
        )

        self.assertTrue(
            report.is_complete
        )

        self.assertFalse(
            report.is_exact_match
        )

    def test_allow_extra_does_not_allow_missing(self):

        self.assert_dispatcher_error(
            lambda:
            self.dispatcher.validate_coverage(
                self.compilation_context,
                reject_extra=False,
            )
        )

    def test_validate_reports_missing_and_extra(self):

        self.dispatcher.register(
            "extra.handler.v1",
            self.handle_direct,
        )

        error = self.assert_dispatcher_error(
            lambda:
            self.dispatcher.validate_coverage(
                self.compilation_context
            )
        )

        self.assertIn(
            self.direct_id,
            str(error),
        )

        self.assertIn(
            "extra.handler.v1",
            str(error),
        )

    def test_validate_invalid_reject_extra(self):

        for value in (
            None,
            1,
            "false",
        ):

            with self.subTest(value=value):

                self.assert_dispatcher_error(
                    lambda:
                    self.dispatcher.validate_coverage(
                        self.compilation_context,
                        reject_extra=value,
                    )
                )

    def test_validation_does_not_seal_dispatcher(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.validate_coverage(
            self.compilation_context
        )

        self.assertFalse(
            self.dispatcher.is_sealed
        )

    # ==============================================
    # 12 - DISPATCHER SEALING
    # ==============================================

    def test_seal_complete_dispatcher(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        report = self.dispatcher.seal(
            self.compilation_context
        )

        self.assertTrue(
            self.dispatcher.is_sealed
        )

        self.assertTrue(
            report.is_exact_match
        )

    def test_seal_incomplete_dispatcher_rejected(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.seal(
                self.compilation_context
            )
        )

        self.assertFalse(
            self.dispatcher.is_sealed
        )

    def test_failed_seal_preserves_registrations(self):

        self.register_direct()

        before = dict(
            self.dispatcher.handlers
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.seal(
                self.compilation_context
            )
        )

        self.assertEqual(
            dict(self.dispatcher.handlers),
            before,
        )

    def test_failed_seal_allows_registration(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.seal(
                self.compilation_context
            )
        )

        self.register_direct()

        self.assertEqual(
            self.dispatcher.handler_count,
            1,
        )

    def test_sealed_dispatcher_rejects_registration(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register(
                "new.handler.v1",
                self.handle_direct,
            )
        )

        self.assertEqual(
            self.dispatcher.handler_count,
            81,
        )

    def test_sealed_dispatcher_rejects_batch(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.register_many(
                {
                    "new.handler.v1":
                        self.handle_direct,
                }
            )
        )

    def test_sealed_dispatcher_rejects_empty_batch(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        self.assert_dispatcher_error(
            lambda:
            self.dispatcher.register_many({})
        )

    def test_sealed_dispatcher_allows_lookup(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        self.assertTrue(
            callable(
                self.dispatcher.get_handler(
                    self.direct_id
                )
            )
        )

    def test_sealed_dispatcher_allows_coverage(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        report = self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.assertTrue(
            report.is_exact_match
        )

    def test_repeated_sealing(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        first = self.dispatcher.seal(
            self.compilation_context
        )

        second = self.dispatcher.seal(
            self.compilation_context
        )

        self.assertEqual(
            first.to_dict(),
            second.to_dict(),
        )

    def test_seal_rejects_extra_by_default(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.register(
            "extra.handler.v1",
            self.handle_direct,
        )

        self.assert_dispatcher_error(
            lambda: self.dispatcher.seal(
                self.compilation_context
            )
        )

        self.assertFalse(
            self.dispatcher.is_sealed
        )

    def test_seal_allows_extra_when_configured(self):

        self.dispatcher.register_many(
            self.make_complete_handlers()
        )

        self.dispatcher.register(
            "extra.handler.v1",
            self.handle_direct,
        )

        report = self.dispatcher.seal(
            self.compilation_context,
            reject_extra=False,
        )

        self.assertTrue(
            self.dispatcher.is_sealed
        )

        self.assertTrue(
            report.is_complete
        )

        self.assertFalse(
            report.is_exact_match
        )

    # ==============================================
    # 13 - HANDLER INVOCATION
    # ==============================================

    def test_dispatch_direct_handler(self):

        self.register_direct()

        result = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertIsInstance(
            result,
            HandlerResult,
        )

        self.assertIsInstance(
            result.expression,
            ir.ColumnExpression,
        )

        self.assertEqual(
            result.expression.path,
            ("name",),
        )

    def test_dispatch_concat_handler(self):

        context = (
            self.fixture.make_concat_context()
        )

        self.dispatcher.register(
            self.concat_id,
            self.handle_concat,
        )

        result = self.dispatcher.dispatch(
            context
        )

        self.assertEqual(
            result.expression.function,
            "concat_ws",
        )

        self.assertEqual(
            len(result.expression.arguments),
            3,
        )

    def test_dispatch_selects_correct_handler(self):

        calls = []

        def direct(context):

            calls.append("direct")

            return self.handle_direct(
                context
            )

        def concat(context):

            calls.append("concat")

            return self.handle_concat(
                context
            )

        self.dispatcher.register_many(
            {
                self.direct_id: direct,
                self.concat_id: concat,
            }
        )

        self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertEqual(
            calls,
            ["direct"],
        )

    def test_dispatch_passes_original_context(self):

        received = []

        def handler(context):

            received.append(context)

            return self.handle_direct(
                context
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertIs(
            received[0],
            self.handler_context,
        )

    def test_dispatch_returns_original_result(self):

        expected = self.handle_direct(
            self.handler_context
        )

        self.dispatcher.register(
            self.direct_id,
            lambda context: expected,
        )

        actual = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertIs(
            actual,
            expected,
        )

    def test_dispatch_unsealed_development_mode(self):

        self.register_direct()

        self.assertFalse(
            self.dispatcher.is_sealed
        )

        result = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertIsInstance(
            result,
            HandlerResult,
        )

    def test_dispatch_sealed_production_mode(self):

        handlers = self.make_complete_handlers()

        handlers[self.direct_id] = (
            self.handle_direct
        )

        self.dispatcher.register_many(
            handlers
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        result = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertIsInstance(
            result,
            HandlerResult,
        )

    def test_dispatch_missing_handler(self):

        error = self.assert_dispatcher_error(
            lambda: self.dispatcher.dispatch(
                self.handler_context
            ),
            context=self.handler_context,
        )

        self.assertIn(
            self.direct_id,
            str(error),
        )

    def test_dispatch_invalid_context(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.dispatch(
                None
            )
        )

    def test_dispatch_is_deterministic(self):

        self.register_direct()

        first = self.dispatcher.dispatch(
            self.handler_context
        )

        second = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertEqual(
            first.to_dict(),
            second.to_dict(),
        )

    # ==============================================
    # 14 - INDEPENDENT RESULT VALIDATION
    # ==============================================

    def assert_result_validation_error(
        self,
        handler,
        *,
        context=None,
    ):

        if context is None:

            context = self.handler_context

        self.dispatcher.register(
            context.handler_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                context
            )

        error = captured.exception

        self.assertEqual(
            error.stage,
            HANDLER_STAGE,
        )

        self.assertEqual(
            error.node_id,
            context.node_id,
        )

        self.assertEqual(
            error.operation,
            context.operation,
        )

        return error

    def test_dispatch_accepts_direct_handler_result(self):

        def handler(context):

            return HandlerResult(
                expression=context.get_expression(
                    "value"
                )
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        result = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertIsInstance(
            result,
            HandlerResult,
        )

    def test_dispatch_rejects_none_result(self):

        self.assert_result_validation_error(
            lambda context: None
        )

    def test_dispatch_rejects_raw_expression(self):

        self.assert_result_validation_error(
            lambda context:
                context.get_expression("value")
        )

    def test_dispatch_rejects_dictionary_result(self):

        self.assert_result_validation_error(
            lambda context: {
                "expression":
                    context.get_expression("value")
            }
        )

    def test_dispatch_rejects_wrong_output_type(self):

        self.assert_result_validation_error(
            lambda context: HandlerResult(
                expression=ir.literal(
                    10,
                    self.fixture.integer,
                )
            )
        )

    def test_dispatch_rejects_additional_nullability(self):

        self.assert_result_validation_error(
            lambda context: HandlerResult(
                expression=ir.column(
                    ("nickname",),
                    self.fixture.nullable_string,
                )
            )
        )

    def test_dispatch_accepts_more_precise_nullability(self):

        context = (
            self.fixture.make_nullable_context()
        )

        self.dispatcher.register(
            context.handler_id,
            lambda ctx: HandlerResult(
                expression=self.fixture.name
            ),
        )

        result = self.dispatcher.dispatch(
            context
        )

        self.assertFalse(
            result.data_type.nullable
        )

    def test_dispatch_rejects_wrong_runtime_check_node(self):

        def handler(context):

            return HandlerResult(
                expression=context.get_expression(
                    "value"
                ),

                runtime_checks=(
                    RuntimeCheck(
                        kind="test_check",
                        node_id="wrong_node",
                        operation=context.operation,
                    ),
                ),
            )

        self.assert_result_validation_error(
            handler
        )

    def test_dispatch_rejects_wrong_runtime_check_operation(self):

        def handler(context):

            return HandlerResult(
                expression=context.get_expression(
                    "value"
                ),

                runtime_checks=(
                    RuntimeCheck(
                        kind="test_check",
                        node_id=context.node_id,
                        operation="wrong.operation",
                    ),
                ),
            )

        self.assert_result_validation_error(
            handler
        )

    def test_dispatch_preserves_runtime_checks(self):

        def handler(context):

            check = context.runtime_check(
                "test_check",
                details={
                    "port": "value",
                },
            )

            return context.result(
                context.get_expression("value"),
                runtime_checks=(check,),
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        result = self.dispatcher.dispatch(
            self.handler_context
        )

        self.assertEqual(
            result.runtime_check_count,
            1,
        )

        self.assertEqual(
            result.runtime_checks[0].kind,
            "test_check",
        )

    # ==============================================
    # 15 - ERROR PROPAGATION
    # ==============================================

    def test_dispatcher_error_without_context(self):

        error = dispatcher_error(
            "Example error"
        )

        self.assertEqual(
            error.stage,
            DISPATCHER_STAGE,
        )

        self.assertIsNone(
            error.node_id
        )

    def test_dispatcher_error_with_context(self):

        error = dispatcher_error(
            "Example error",
            context=self.handler_context,
        )

        self.assertEqual(
            error.node_id,
            self.handler_context.node_id,
        )

        self.assertEqual(
            error.operation,
            self.handler_context.operation,
        )

        self.assertEqual(
            error.field_pointer,
            self.handler_context.target,
        )

    def test_dispatch_wraps_unexpected_exception(self):

        def handler(context):

            raise ValueError(
                "Unexpected failure"
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        error = self.assert_dispatcher_error(
            lambda: self.dispatcher.dispatch(
                self.handler_context
            ),
            context=self.handler_context,
        )

        self.assertIn(
            "ValueError",
            str(error),
        )

        self.assertIn(
            "Unexpected failure",
            str(error),
        )

        self.assertIsInstance(
            error.__cause__,
            ValueError,
        )

    def test_dispatch_wraps_handler_type_error(self):

        def invalid_signature():

            return None

        self.dispatcher.register(
            self.direct_id,
            invalid_signature,
        )

        error = self.assert_dispatcher_error(
            lambda: self.dispatcher.dispatch(
                self.handler_context
            ),
            context=self.handler_context,
        )

        self.assertIsInstance(
            error.__cause__,
            TypeError,
        )

    def test_dispatch_preserves_contextual_error(self):

        expected = self.handler_context.error(
            "Handler failure"
        )

        def handler(context):

            raise expected

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                self.handler_context
            )

        self.assertIs(
            captured.exception,
            expected,
        )

    def test_dispatch_preserves_original_error_stage(self):

        def handler(context):

            raise CompilationError(
                "Expression failure",
                stage="expression_construction",
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                self.handler_context
            )

        self.assertEqual(
            captured.exception.stage,
            "expression_construction",
        )

    def test_dispatch_adds_missing_node_context(self):

        def handler(context):

            raise CompilationError(
                "Expression failure",
                stage="expression_construction",
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                self.handler_context
            )

        error = captured.exception

        self.assertEqual(
            error.node_id,
            self.handler_context.node_id,
        )

        self.assertEqual(
            error.operation,
            self.handler_context.operation,
        )

        self.assertEqual(
            error.field_pointer,
            self.handler_context.target,
        )

    def test_dispatch_preserves_specific_field_pointer(self):

        pointer = "#/properties/name"

        def handler(context):

            raise CompilationError(
                "Source field failure",
                stage="expression_construction",
                field_pointer=pointer,
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                self.handler_context
            )

        self.assertEqual(
            captured.exception.field_pointer,
            pointer,
        )

    def test_dispatch_rejects_error_with_wrong_node(self):

        def handler(context):

            raise CompilationError(
                "Invalid node error",
                stage="expression_construction",
                node_id="wrong_node",
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        error = self.assert_dispatcher_error(
            lambda: self.dispatcher.dispatch(
                self.handler_context
            ),
            context=self.handler_context,
        )

        self.assertIn(
            "incorrect transformation node",
            str(error),
        )

    def test_dispatch_rejects_error_with_wrong_operation(self):

        def handler(context):

            raise CompilationError(
                "Invalid operation error",
                stage="expression_construction",
                operation="wrong.operation",
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        error = self.assert_dispatcher_error(
            lambda: self.dispatcher.dispatch(
                self.handler_context
            ),
            context=self.handler_context,
        )

        self.assertIn(
            "incorrect transformation operation",
            str(error),
        )

    def test_dispatch_preserves_exception_cause(self):

        original = CompilationError(
            "Original failure",
            stage="expression_construction",
        )

        def handler(context):

            raise original

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                self.handler_context
            )

        self.assertIs(
            captured.exception.__cause__,
            original,
        )

    def test_dispatch_does_not_swallow_keyboard_interrupt(self):

        def handler(context):

            raise KeyboardInterrupt()

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            KeyboardInterrupt
        ):

            self.dispatcher.dispatch(
                self.handler_context
            )

    def test_dispatch_does_not_swallow_system_exit(self):

        def handler(context):

            raise SystemExit(1)

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            SystemExit
        ):

            self.dispatcher.dispatch(
                self.handler_context
            )

    def test_dispatch_contextualizes_real_ir_error(self):

        def handler(context):

            expression = ir.function(
                "untrusted_function",
                context.get_expression("value"),
                data_type=context.output_type,
            )

            return context.result(
                expression
            )

        self.dispatcher.register(
            self.direct_id,
            handler,
        )

        with self.assertRaises(
            CompilationError
        ) as captured:

            self.dispatcher.dispatch(
                self.handler_context
            )

        self.assertEqual(
            captured.exception.stage,
            "expression_construction",
        )

        self.assertEqual(
            captured.exception.node_id,
            self.handler_context.node_id,
        )

    # ==============================================
    # 16 - DISPATCHER FACTORY
    # ==============================================

    def test_factory_empty_dispatcher(self):

        dispatcher = create_dispatcher()

        self.assertIsInstance(
            dispatcher,
            HandlerDispatcher,
        )

        self.assertEqual(
            dispatcher.handler_count,
            0,
        )

        self.assertFalse(
            dispatcher.is_sealed
        )

    def test_factory_partial_mapping(self):

        dispatcher = create_dispatcher(
            {
                self.direct_id:
                    self.handle_direct,
            }
        )

        self.assertEqual(
            dispatcher.handler_count,
            1,
        )

        self.assertFalse(
            dispatcher.is_sealed
        )

    def test_factory_registration_iterable(self):

        dispatcher = create_dispatcher(
            (
                HandlerRegistration(
                    self.direct_id,
                    self.handle_direct,
                ),
            )
        )

        self.assertEqual(
            dispatcher.handler_count,
            1,
        )

    def test_factory_complete_dispatcher(self):

        dispatcher = create_dispatcher(
            self.make_complete_handlers(),
            context=self.compilation_context,
            require_complete=True,
        )

        self.assertTrue(
            dispatcher.is_sealed
        )

        self.assertEqual(
            dispatcher.handler_count,
            81,
        )

    def test_factory_complete_without_context_rejected(self):

        self.assert_dispatcher_error(
            lambda: create_dispatcher(
                require_complete=True
            )
        )

    def test_factory_incomplete_production_rejected(self):

        self.assert_dispatcher_error(
            lambda: create_dispatcher(
                {
                    self.direct_id:
                        self.handle_direct,
                },
                context=self.compilation_context,
                require_complete=True,
            )
        )

    def test_factory_invalid_context(self):

        self.assert_dispatcher_error(
            lambda: create_dispatcher(
                context="invalid"
            )
        )

    def test_factory_invalid_require_complete(self):

        self.assert_dispatcher_error(
            lambda: create_dispatcher(
                require_complete=1
            )
        )

    def test_factory_invalid_reject_extra(self):

        self.assert_dispatcher_error(
            lambda: create_dispatcher(
                reject_extra="false"
            )
        )

    def test_factory_rejects_extra_handlers(self):

        handlers = self.make_complete_handlers()

        handlers["extra.handler.v1"] = (
            self.handle_direct
        )

        self.assert_dispatcher_error(
            lambda: create_dispatcher(
                handlers,
                context=self.compilation_context,
                require_complete=True,
            )
        )

    def test_factory_permits_extra_handlers(self):

        handlers = self.make_complete_handlers()

        handlers["extra.handler.v1"] = (
            self.handle_direct
        )

        dispatcher = create_dispatcher(
            handlers,
            context=self.compilation_context,
            require_complete=True,
            reject_extra=False,
        )

        self.assertTrue(
            dispatcher.is_sealed
        )

        self.assertEqual(
            dispatcher.handler_count,
            82,
        )

    def test_factory_context_without_complete_requirement(self):

        dispatcher = create_dispatcher(
            {
                self.direct_id:
                    self.handle_direct,
            },
            context=self.compilation_context,
        )

        self.assertFalse(
            dispatcher.is_sealed
        )

        self.assertEqual(
            dispatcher.handler_count,
            1,
        )

    # ==============================================
    # 17 - TRUSTED DISPATCH BOUNDARY
    # ==============================================

    def test_unknown_id_is_not_dynamically_imported(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.get_handler(
                "os.system"
            )
        )

    def test_handler_id_is_not_evaluated(self):

        self.assert_dispatcher_error(
            lambda: self.dispatcher.get_handler(
                "__import__('os')"
            )
        )

    def test_registry_lookup_does_not_execute_handlers(self):

        calls = []

        def handler(context):

            calls.append(context)

            raise AssertionError(
                "Must not execute during coverage"
            )

        self.dispatcher.register_many(
            {
                handler_id: handler
                for handler_id in
                self.get_required_handler_ids()
            }
        )

        self.dispatcher.get_coverage(
            self.compilation_context
        )

        self.dispatcher.seal(
            self.compilation_context
        )

        self.assertEqual(
            calls,
            [],
        )

    # ==============================================
    # 18 - COMPILER INTEGRATION
    # ==============================================

    def test_dispatch_chained_node_reference(self):

        first = self.semantic_fixture.node(
            "string.trim",
            bindings={
                "value": [
                    self.semantic_fixture.source(
                        "name"
                    )
                ]
            },
            node_id="n1",
            target=None,
        )

        second = self.semantic_fixture.node(
            "string.upper",
            bindings={
                "value": [
                    self.semantic_fixture.reference(
                        "n1"
                    )
                ]
            },
            node_id="n2",
        )

        context = self.fixture.make_context(
            [first, second],
            node_id="n2",
        )

        def handle_upper(ctx):

            return ctx.result(
                ir.function(
                    "upper",
                    ctx.get_expression("value"),
                    data_type=ctx.output_type,
                )
            )

        self.dispatcher.register(
            context.handler_id,
            handle_upper,
        )

        result = self.dispatcher.dispatch(
            context
        )

        self.assertEqual(
            ir.get_node_references(
                result.expression
            ),
            ("n1",),
        )

    def test_dispatch_safe_cast(self):

        context = self.fixture.make_cast_context(
            error_policy="return_null"
        )

        def handle_cast(ctx):

            return ctx.result(
                ctx.explicit_cast(
                    ctx.get_expression("value"),
                    ctx.get_type_parameter(
                        "target_type"
                    ),
                )
            )

        self.dispatcher.register(
            context.handler_id,
            handle_cast,
        )

        result = self.dispatcher.dispatch(
            context
        )

        self.assertEqual(
            result.expression.mode,
            ir.CastMode.SAFE,
        )

        self.assertTrue(
            result.data_type.nullable
        )

    def test_dispatch_structural_object(self):

        context = (
            self.fixture.make_object_context()
        )

        def handle_object(ctx):

            fields = tuple(
                ir.NamedExpression(
                    name=item.metadata[
                        "field_name"
                    ],
                    value=item.expression,
                )
                for item in ctx.get_inputs(
                    "fields"
                )
            )

            return ctx.result(
                ir.StructExpression(
                    fields=fields,
                    data_type=ctx.output_type,
                )
            )

        self.dispatcher.register(
            context.handler_id,
            handle_object,
        )

        result = self.dispatcher.dispatch(
            context
        )

        self.assertEqual(
            tuple(
                field.name
                for field in
                result.expression.fields
            ),
            (
                "fullName",
                "age",
            ),
        )

    def test_dispatch_does_not_duplicate_stage_one_checks(self):

        node = self.semantic_fixture.node(
            "basic.direct",
            bindings={
                "value": [
                    self.semantic_fixture.source(
                        "nickname"
                    )
                ]
            },
        )

        context = self.fixture.make_context(
            [node]
        )

        self.assertGreater(
            len(context.node.runtime_checks),
            0,
        )

        self.register_direct()

        result = self.dispatcher.dispatch(
            context
        )

        self.assertEqual(
            result.runtime_check_count,
            0,
        )

    def test_production_dispatcher_with_real_test_handler(self):

        handlers = self.make_complete_handlers()

        handlers[self.direct_id] = (
            self.handle_direct
        )

        handlers[self.concat_id] = (
            self.handle_concat
        )

        dispatcher = create_dispatcher(
            handlers,
            context=self.compilation_context,
            require_complete=True,
        )

        direct_result = dispatcher.dispatch(
            self.handler_context
        )

        concat_result = dispatcher.dispatch(
            self.fixture.make_concat_context()
        )

        self.assertIsInstance(
            direct_result.expression,
            ir.ColumnExpression,
        )

        self.assertIsInstance(
            concat_result.expression,
            ir.FunctionExpression,
        )

        self.assertEqual(
            concat_result.expression.function,
            "concat_ws",
        )

        self.assertTrue(
            dispatcher.is_sealed
        )


if __name__ == "__main__":

    unittest.main(verbosity=2)
