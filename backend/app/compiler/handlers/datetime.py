"""Date and timestamp transformations. Formats use Spark datetime patterns."""

from app.compiler.expressions import (
    Expression, BinaryOperator as Op, CastMode, binary, cast, function, native,
)
from .base import HandlerContext, HandlerResult
from .basic import checked_result, combine, is_non_null


def _parse(ctx: HandlerContext, format_name: str, kind: str) -> Expression:
    value = ctx.get_expression("value")
    pattern = ctx.get_string_parameter(format_name)
    # Always use the tolerant parser, regardless of the requested error policy.
    timestamp = function("try_to_timestamp", value, ctx.make_literal(pattern),
                         data_type=ctx.primitive_type("timestamp", nullable=True))
    return timestamp if kind == "timestamp" else cast(
        timestamp, ctx.primitive_type("date", nullable=True), mode=CastMode.SAFE)


def _checked_parse(ctx, kind):
    return checked_result(ctx, _parse(ctx, "format", kind),
                          eligible=is_non_null(ctx, ctx.get_expression("value")),
                          code="DATETIME_PARSE_FAILED", message="Invalid datetime input.")


def handle_parse_date(ctx): return _checked_parse(ctx, "date")
def handle_parse_timestamp(ctx): return _checked_parse(ctx, "timestamp")


def handle_format(ctx: HandlerContext) -> HandlerResult:
    return ctx.result(function("date_format", ctx.get_expression("value"),
                               native(ctx.get_string_parameter("format")), data_type=ctx.output_type))


def handle_reformat(ctx: HandlerContext) -> HandlerResult:
    parsed = _parse(ctx, "input_format", "date")
    result = function("date_format", parsed,
                      native(ctx.get_string_parameter("output_format")),
                      data_type=ctx.output_type.with_nullable(True))
    return checked_result(ctx, result, eligible=is_non_null(ctx, ctx.get_expression("value")),
                          code="DATETIME_PARSE_FAILED", message="Invalid datetime input.")


def _value(ctx, name):
    return ctx.result(function(name, ctx.get_expression("value"), data_type=ctx.output_type))


def handle_year(ctx): return _value(ctx, "year")
def handle_month(ctx): return _value(ctx, "month")
def handle_day(ctx): return _value(ctx, "dayofmonth")


def _epoch(ctx):
    return cast(ctx.make_literal("1970-01-01"), ctx.primitive_type("date"))


def _epoch_days(ctx, value):
    # The epoch is zero in Spark's signed 32-bit day representation.
    offset = function("datediff", value, _epoch(ctx),
                      data_type=ctx.primitive_type("integer", nullable=value.data_type.nullable))
    return cast(offset, ctx.primitive_type("long", nullable=value.data_type.nullable))


def _days(ctx, operator):
    date, days = ctx.get_expression("date"), ctx.get_expression("days")
    wide = ctx.primitive_type("long", nullable=date.data_type.nullable or days.data_type.nullable)
    # Work in long days, then narrow safely. Avoid date_sub's negation of INT_MIN
    # and date_add's potential signed-int wraparound.
    offset = function("try_add" if operator == Op.ADD else "try_subtract",
                      _epoch_days(ctx, date), cast(days, wide), data_type=wide.with_nullable(True))
    safe_days = cast(offset, ctx.primitive_type("integer", nullable=True), mode=CastMode.SAFE)
    result = function("date_add", _epoch(ctx), safe_days, data_type=ctx.output_type.with_nullable(True))
    return checked_result(ctx, result, eligible=combine(ctx, Op.AND,
                          is_non_null(ctx, date), is_non_null(ctx, days)),
                          code="DATE_ARITHMETIC_OVERFLOW", message="Date arithmetic exceeds Spark's date range.")


def handle_add_days(ctx): return _days(ctx, Op.ADD)
def handle_subtract_days(ctx): return _days(ctx, Op.SUBTRACT)


def handle_difference(ctx):
    end, start = ctx.get_expression("end"), ctx.get_expression("start")
    difference = binary(Op.SUBTRACT, _epoch_days(ctx, end), _epoch_days(ctx, start),
                        ctx.primitive_type("long", nullable=True))
    result = cast(difference, ctx.output_type.with_nullable(True), mode=CastMode.SAFE)
    return checked_result(ctx, result, eligible=combine(ctx, Op.AND,
                          is_non_null(ctx, end), is_non_null(ctx, start)),
                          code="DATE_DIFFERENCE_OVERFLOW", message="Date difference exceeds the integer range.")


def handle_current_date(ctx):
    return ctx.result(function("current_date", data_type=ctx.output_type))


def handle_current_timestamp(ctx):
    return ctx.result(function("current_timestamp", data_type=ctx.output_type))


DATETIME_HANDLERS = {
    "datetime.parse_date.v1": handle_parse_date,
    "datetime.parse_timestamp.v1": handle_parse_timestamp,
    "datetime.format.v1": handle_format,
    "datetime.reformat.v1": handle_reformat,
    "datetime.year.v1": handle_year,
    "datetime.month.v1": handle_month,
    "datetime.day.v1": handle_day,
    "datetime.add_days.v1": handle_add_days,
    "datetime.subtract_days.v1": handle_subtract_days,
    "datetime.difference.v1": handle_difference,
    "datetime.current_date.v1": handle_current_date,
    "datetime.current_timestamp.v1": handle_current_timestamp,
}
