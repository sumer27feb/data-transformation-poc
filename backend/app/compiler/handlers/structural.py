"""Struct, map and JSON transformations."""

from app.compiler.expressions import (
    ArrayExpression, BinaryOperator as Op, FieldExpression, LiteralExpression,
    MapEntry, MapExpression, NamedExpression, StructExpression, binary,
    conditional, function, native, schema_argument,
)
from app.compiler.type_system import FieldType
from .base import HandlerContext, HandlerResult
from .basic import checked_result, combine, is_non_null, is_null, promote_all


def handle_object(ctx: HandlerContext) -> HandlerResult:
    fields = tuple(
        NamedExpression(name=ctx.get_metadata_value("fields", "field_name", index=index),
                        value=value)
        for index, value in enumerate(ctx.get_expressions("fields"))
    )
    return ctx.result(StructExpression(fields=fields, data_type=ctx.output_type))


def handle_field(ctx: HandlerContext) -> HandlerResult:
    value = ctx.get_expression("value")
    for name in ctx.get_sequence_parameter("path"):
        field = value.data_type.get_field(name)
        dtype = field.data_type.with_nullable(
            value.data_type.nullable or field.data_type.nullable or not field.required
        )
        value = FieldExpression(value=value, field_name=name, data_type=dtype)
    return ctx.result(value)


def handle_map(ctx: HandlerContext) -> HandlerResult:
    keys = ctx.get_expressions("keys")
    values = promote_all(ctx, ctx.get_expressions("values"), ctx.output_type.value_type)
    ctx.require(len(keys) == len(values), "Map requires equal numbers of keys and values.")
    entries = tuple(MapEntry(key=k, value=v) for k, v in zip(keys, values))
    result = MapExpression(entries=entries, data_type=ctx.output_type)
    # Literal-only uniqueness is established by Stage 1 and MapExpression.
    if all(isinstance(key, LiteralExpression) for key in keys):
        return ctx.safe_result(result)

    # Never invoke Spark map() until dynamic NULL and duplicate keys have
    # been excluded. Do not change the job-wide mapKeyDedupPolicy.
    key_array = ArrayExpression(elements=keys,
        data_type=ctx.types.array(ctx.primitive_type("string", nullable=True)))
    distinct = function("array_distinct", key_array, data_type=key_array.data_type)
    integer = ctx.primitive_type("integer")
    duplicate = binary(Op.NOT_EQUAL, function("array_size", distinct, data_type=integer),
                       ctx.make_literal(len(keys), integer), ctx.primitive_type("boolean"))
    invalid = combine(ctx, Op.OR, duplicate, *(is_null(ctx, key) for key in keys))
    dtype = ctx.output_type.with_nullable(True)
    guarded = conditional(invalid, ctx.make_null(dtype), result, dtype)
    return ctx.safe_result(guarded, failures=(ctx.record_failure(
        invalid, code="NON_NULL_UNIQUE_MAP_KEYS",
        message="Map keys must be non-null and unique."),))


def handle_map_value(ctx):
    # element_at accepts a key Column and returns null for a missing map key.
    return ctx.result(function("element_at", ctx.get_expression("value"),
                               ctx.get_expression("key"), data_type=ctx.output_type))


def handle_parse_json(ctx: HandlerContext) -> HandlerResult:
    schema = ctx.get_type_parameter("schema")
    value = ctx.get_expression("value")
    # Use a permissive wrapped struct for both policies. The corrupt-record
    # field lets us distinguish parsing failures from ordinary source NULL.
    payload = "__mapping_payload"
    corrupt = "__mapping_corrupt_record"
    string = ctx.primitive_type("string", nullable=True)
    # Use a singleton array inside the wrapper, so comma-separated JSON
    # documents cannot silently become additional wrapper properties.
    payload_array = ctx.types.array(schema.with_nullable(True), nullable=True)
    wrapper = ctx.types.object((
        FieldType(name=payload, data_type=payload_array, required=False),
        FieldType(name=corrupt, data_type=string, required=False),
    ), nullable=True)
    # The JSON payload must be an object/map or array, not a scalar/null. Check
    # its outer shape before introducing wrapper fields.
    pattern = r"(?s)^\s*\[.*\]\s*$" if schema.name == "array" else r"(?s)^\s*\{.*\}\s*$"
    matches = function("rlike", value, native(pattern),
                       data_type=ctx.primitive_type("boolean", nullable=True))
    wrapped = function("concat", ctx.make_literal('{"' + payload + '":['),
                       value, ctx.make_literal("]}"), data_type=string)
    parsed = function("from_json", wrapped, schema_argument(wrapper),
                      native({"mode": "PERMISSIVE", "columnNameOfCorruptRecord": corrupt,
                              "allowSingleQuotes": "false", "allowNonNumericNumbers": "false"}),
                      data_type=wrapper)
    error = FieldExpression(value=parsed, field_name=corrupt, data_type=string)
    dtype = ctx.output_type.with_nullable(True)
    items = FieldExpression(value=parsed, field_name=payload, data_type=payload_array)
    integer = ctx.primitive_type("integer")
    singleton = binary(Op.EQUAL, function("array_size", items, data_type=integer.with_nullable(True)),
                       ctx.make_literal(1, integer), ctx.primitive_type("boolean", nullable=True))
    result = function("get", items, ctx.make_literal(0, integer), data_type=dtype)
    clean = combine(ctx, Op.AND, matches, is_null(ctx, error), singleton)
    safe = conditional(clean, result, ctx.make_null(dtype), dtype)
    return checked_result(ctx, safe, eligible=is_non_null(ctx, value),
                          code="JSON_PARSE_FAILED", message="Invalid JSON for the configured parse schema.")


def handle_serialize_json(ctx: HandlerContext) -> HandlerResult:
    options = {"ignoreNullFields": str(ctx.get_boolean_parameter("ignore_null_fields", False)).lower()}
    return ctx.result(function("to_json", ctx.get_expression("value"), native(options),
                               data_type=ctx.output_type))


STRUCTURAL_HANDLERS = {
    "structural.object.v1": handle_object,
    "structural.field.v1": handle_field,
    "structural.map.v1": handle_map,
    "structural.map_value.v1": handle_map_value,
    "structural.parse_json.v1": handle_parse_json,
    "structural.serialize_json.v1": handle_serialize_json,
}
