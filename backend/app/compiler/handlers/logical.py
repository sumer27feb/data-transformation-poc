"""Conditional, comparison and Boolean transformations.

Native null semantics are retained. Invalid static regex configuration is a
mapping/job error, not a per-record data rejection.
"""

from app.compiler.expressions import (
    BinaryOperator as Op, UnaryOperator, ConditionalBranch, ConditionalExpression,
    binary, unary, column_method, conditional, native,
)
from .base import HandlerContext, HandlerResult
from .basic import promote_all, typed_literal


def handle_if_else(ctx: HandlerContext) -> HandlerResult:
    condition = ctx.get_expression("condition")
    branches = promote_all(ctx, (ctx.get_expression("true_value"), ctx.get_expression("false_value")))
    return ctx.safe_result(conditional(condition, *branches, ctx.output_type))


def handle_value_map(ctx: HandlerContext) -> HandlerResult:
    value = ctx.get_expression("value")
    boolean = ctx.primitive_type("boolean")
    branches = tuple(
        ConditionalBranch(
            condition=column_method(value, "eqNullSafe",
                                    typed_literal(ctx, entry["key"], value.data_type),
                                    data_type=boolean),
            value=typed_literal(ctx, entry["value"], ctx.output_type),
        )
        for entry in ctx.get_sequence_parameter("entries")
    )
    fallback = typed_literal(ctx, ctx.get_parameter("fallback", None), ctx.output_type)
    return ctx.safe_result(ConditionalExpression(branches=branches, otherwise=fallback,
                                            data_type=ctx.output_type))


def _compare(ctx, operator):
    left, right = promote_all(ctx, (ctx.get_expression("left"), ctx.get_expression("right")))
    return ctx.safe_result(binary(operator, left, right, ctx.output_type))


def handle_eq(ctx): return _compare(ctx, Op.EQUAL)
def handle_ne(ctx): return _compare(ctx, Op.NOT_EQUAL)
def handle_gt(ctx): return _compare(ctx, Op.GREATER_THAN)
def handle_lt(ctx): return _compare(ctx, Op.LESS_THAN)
def handle_gte(ctx): return _compare(ctx, Op.GREATER_THAN_OR_EQUAL)
def handle_lte(ctx): return _compare(ctx, Op.LESS_THAN_OR_EQUAL)


def handle_between(ctx):
    value, lower, upper = promote_all(ctx, tuple(ctx.get_expression(p) for p in ("value", "lower", "upper")))
    return ctx.safe_result(column_method(value, "between", lower, upper, data_type=ctx.output_type))


def _pattern(ctx, method):
    return ctx.safe_result(column_method(ctx.get_expression("value"), method,
                                    native(ctx.get_string_parameter("pattern")),
                                    data_type=ctx.output_type))


def handle_contains(ctx): return _pattern(ctx, "contains")
def handle_starts(ctx): return _pattern(ctx, "startswith")
def handle_ends(ctx): return _pattern(ctx, "endswith")
def handle_regex(ctx): return _pattern(ctx, "rlike")


def handle_in(ctx: HandlerContext) -> HandlerResult:
    value = ctx.get_expression("value")
    items = tuple(typed_literal(ctx, item, value.data_type)
                  for item in ctx.get_sequence_parameter("values"))
    return ctx.safe_result(column_method(value, "isin", *items, data_type=ctx.output_type))


def handle_is_null(ctx):
    return ctx.safe_result(column_method(ctx.get_expression("value"), "isNull",
                                    data_type=ctx.output_type))


def handle_is_not_null(ctx):
    return ctx.safe_result(column_method(ctx.get_expression("value"), "isNotNull",
                                    data_type=ctx.output_type))


def _boolean(ctx, op):
    return ctx.safe_result(binary(op, ctx.get_expression("left"), ctx.get_expression("right"),
                             ctx.output_type))


def handle_and(ctx): return _boolean(ctx, Op.AND)
def handle_or(ctx): return _boolean(ctx, Op.OR)


def handle_not(ctx):
    return ctx.safe_result(unary(UnaryOperator.NOT, ctx.get_expression("value"), ctx.output_type))


LOGICAL_HANDLERS = {
    "logical.if_else.v1": handle_if_else,
    "logical.value_map.v1": handle_value_map,
    "logical.eq.v1": handle_eq,
    "logical.ne.v1": handle_ne,
    "logical.gt.v1": handle_gt,
    "logical.lt.v1": handle_lt,
    "logical.gte.v1": handle_gte,
    "logical.lte.v1": handle_lte,
    "logical.between.v1": handle_between,
    "logical.contains.v1": handle_contains,
    "logical.starts.v1": handle_starts,
    "logical.ends.v1": handle_ends,
    "logical.regex.v1": handle_regex,
    "logical.in.v1": handle_in,
    "logical.is_null.v1": handle_is_null,
    "logical.is_not_null.v1": handle_is_not_null,
    "logical.and.v1": handle_and,
    "logical.or.v1": handle_or,
    "logical.not.v1": handle_not,
}
