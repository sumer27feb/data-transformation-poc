"""Struct, map and JSON transformations."""

from app.compiler.expressions import (
    FieldExpression, MapEntry, MapExpression, NamedExpression, StructExpression,
    conditional, function, native, schema_argument,
)
from app.compiler.type_system import FieldType
from .base import HandlerContext, HandlerResult
from .basic import promote_all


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
    # Stage 1 already emits non_null_unique_map_keys for dynamic keys.
    # The script must retain Spark's duplicate-key EXCEPTION policy.
    entries = tuple(MapEntry(key=k, value=v) for k, v in zip(keys, values))
    return ctx.result(MapExpression(entries=entries, data_type=ctx.output_type))


def handle_map_value(ctx):
    # element_at accepts a key Column and returns null for a missing map key.
    return ctx.result(function("element_at", ctx.get_expression("value"),
                               ctx.get_expression("key"), data_type=ctx.output_type))


def handle_parse_json(ctx: HandlerContext) -> HandlerResult:
    schema = ctx.get_type_parameter("schema")
    value = ctx.get_expression("value")
    if ctx.fails_on_error:
        return ctx.result(function("from_json", value, schema_argument(schema),
                                   native({"mode": "FAILFAST"}), data_type=ctx.output_type))

    # A plain PERMISSIVE struct parse can produce a partially null struct,
    # not a null value. Wrap the payload in a struct with a corrupt-record
    # field so malformed data can be discarded as a whole, for all three
    # supported schema shapes. The wrapper names are outside the payload.
    payload = "__mapping_payload"
    corrupt = "__mapping_corrupt_record"
    string = ctx.primitive_type("string", nullable=True)
    wrapper = ctx.types.object((
        FieldType(name=payload, data_type=schema.with_nullable(True), required=False),
        FieldType(name=corrupt, data_type=string, required=False),
    ), nullable=True)
    wrapped = function("concat_ws", native(""), ctx.make_literal('{"' + payload + '":'),
                       value, ctx.make_literal("}"), data_type=ctx.primitive_type("string"))
    parsed = function("from_json", wrapped, schema_argument(wrapper),
                      native({"mode": "PERMISSIVE", "columnNameOfCorruptRecord": corrupt}),
                      data_type=wrapper)
    error = FieldExpression(value=parsed, field_name=corrupt, data_type=string)
    result = FieldExpression(value=parsed, field_name=payload, data_type=ctx.output_type)
    invalid = function("isnotnull", error, data_type=ctx.primitive_type("boolean"))
    return ctx.result(conditional(invalid, ctx.make_null(), result, ctx.output_type))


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
