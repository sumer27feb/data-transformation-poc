"""Array transformations; extraction indexes are zero-based."""

from app.compiler.expressions import ArrayExpression, function, native
from .base import HandlerContext, HandlerResult
from .basic import promote, promote_all


def handle_construct(ctx: HandlerContext) -> HandlerResult:
    elements = promote_all(ctx, ctx.get_expressions("values"), ctx.output_type.element_type)
    return ctx.result(ArrayExpression(elements=elements, data_type=ctx.output_type))


def handle_extract(ctx):
    # get returns null for negative and out-of-range indices, even in ANSI mode.
    return ctx.result(function("get", ctx.get_expression("value"), ctx.get_expression("index"),
                               data_type=ctx.output_type))


def _value(ctx, name, *args):
    return ctx.result(function(name, ctx.get_expression("value"), *args, data_type=ctx.output_type))


def handle_length(ctx):
    # array_size is null-preserving regardless of legacy sizeOfNull settings.
    return _value(ctx, "array_size")


def handle_merge(ctx):
    values = promote_all(ctx, ctx.get_expressions("values"))
    return ctx.result(function("concat", *values, data_type=ctx.output_type))


def handle_distinct(ctx): return _value(ctx, "array_distinct")
def handle_sort(ctx): return _value(ctx, "array_sort")
def handle_reverse(ctx): return _value(ctx, "reverse")
def handle_flatten(ctx): return _value(ctx, "flatten")


def handle_join(ctx: HandlerContext) -> HandlerResult:
    delimiter = native(ctx.get_string_parameter("delimiter", ","))
    replacement = ctx.get_parameter("null_replacement", None)
    args = (delimiter,) if replacement is None else (delimiter, native(replacement))
    return _value(ctx, "array_join", *args)


def handle_contains(ctx: HandlerContext) -> HandlerResult:
    array = ctx.get_expression("value")
    element = ctx.get_expression("element")
    common = ctx.types.common_type([array.data_type.element_type, element.data_type])
    array_type = ctx.types.array(common, nullable=array.data_type.nullable)
    return ctx.result(function("array_contains", promote(ctx, array, array_type),
                               promote(ctx, element, common), data_type=ctx.output_type))


ARRAY_HANDLERS = {
    "array.construct.v1": handle_construct,
    "array.extract.v1": handle_extract,
    "array.length.v1": handle_length,
    "array.merge.v1": handle_merge,
    "array.distinct.v1": handle_distinct,
    "array.sort.v1": handle_sort,
    "array.reverse.v1": handle_reverse,
    "array.join.v1": handle_join,
    "array.flatten.v1": handle_flatten,
    "array.contains.v1": handle_contains,
}
