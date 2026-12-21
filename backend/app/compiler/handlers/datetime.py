"""Date and timestamp transformations. Formats use Spark datetime patterns."""

from app.compiler.expressions import (
    Expression, BinaryOperator, binary, cast, conditional, failure, function, native,
)
from .base import HandlerContext, HandlerResult


def _parse(ctx: HandlerContext, format_name: str, kind: str) -> Expression:
    value = ctx.get_expression("value")
    pattern = ctx.get_string_parameter(format_name)
    output_type = ctx.primitive_type(kind, nullable=value.data_type.nullable or ctx.returns_null_on_error)

    if ctx.returns_null_on_error:
        # Spark 3.5 try_to_timestamp requires a Column for the format argument.
        timestamp = function("try_to_timestamp", value, ctx.make_literal(pattern),
                             data_type=ctx.primitive_type("timestamp", nullable=True))
        return timestamp if kind == "timestamp" else cast(timestamp, output_type)

    # Native parser under the generated job's ANSI settings; additionally
    # guard against null-on-invalid input when ANSI behaviour differs.
    parsed = function("to_date" if kind == "date" else "to_timestamp",
                      value, native(pattern), data_type=output_type)
    boolean = ctx.primitive_type("boolean")
    invalid = binary(BinaryOperator.AND,
                     function("isnotnull", value, data_type=boolean),
                     function("isnull", parsed, data_type=boolean), boolean)
    return conditional(invalid, failure("Invalid datetime input.", output_type),
                       parsed, output_type)


def handle_parse_date(ctx): return ctx.result(_parse(ctx, "format", "date"))
def handle_parse_timestamp(ctx): return ctx.result(_parse(ctx, "format", "timestamp"))


def handle_format(ctx: HandlerContext) -> HandlerResult:
    return ctx.result(function("date_format", ctx.get_expression("value"),
                               native(ctx.get_string_parameter("format")), data_type=ctx.output_type))


def handle_reformat(ctx: HandlerContext) -> HandlerResult:
    parsed = _parse(ctx, "input_format", "date")
    return ctx.result(function("date_format", parsed,
                               native(ctx.get_string_parameter("output_format")), data_type=ctx.output_type))


def _value(ctx, name):
    return ctx.result(function(name, ctx.get_expression("value"), data_type=ctx.output_type))


def handle_year(ctx): return _value(ctx, "year")
def handle_month(ctx): return _value(ctx, "month")
def handle_day(ctx): return _value(ctx, "dayofmonth")


def _days(ctx, name):
    return ctx.result(function(name, ctx.get_expression("date"), ctx.get_expression("days"),
                               data_type=ctx.output_type))


def handle_add_days(ctx): return _days(ctx, "date_add")
def handle_subtract_days(ctx): return _days(ctx, "date_sub")


def handle_difference(ctx):
    return ctx.result(function("datediff", ctx.get_expression("end"),
                               ctx.get_expression("start"), data_type=ctx.output_type))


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
