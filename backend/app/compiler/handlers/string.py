"""String transformations using Spark 3.5 Column function signatures.

Regex patterns, capture indexes and replacement templates are mapping parameters,
not record inputs. Invalid regex configuration remains a job/configuration error.
Non-matches retain Spark's native empty-string/unchanged-value semantics.
"""

from app.compiler.expressions import function, native
from .base import HandlerContext, HandlerResult


def _value(ctx: HandlerContext, name: str, *args) -> HandlerResult:
    return ctx.safe_result(function(name, ctx.get_expression("value"), *args,
                               data_type=ctx.output_type))


def _int32(ctx: HandlerContext, name: str, default=None):
    value = (ctx.get_integer_parameter(name) if default is None
             else ctx.get_integer_parameter(name, default))
    ctx.require(-(2**31) <= value < 2**31, f"Parameter '{name}' exceeds Spark integer range.")
    return native(value)


def handle_concat(ctx: HandlerContext) -> HandlerResult:
    return ctx.safe_result(function("concat_ws", native(ctx.get_string_parameter("delimiter", " ")),
                               *ctx.get_expressions("values"), data_type=ctx.output_type))


def handle_split(ctx: HandlerContext) -> HandlerResult:
    # Java regex quoting, including an embedded literal \E. Delimiter is not a regex.
    delimiter = ctx.get_string_parameter("delimiter")
    pattern = r"\Q" + delimiter.replace(r"\E", r"\E\\E\Q") + r"\E"
    return _value(ctx, "split", native(pattern), _int32(ctx, "limit", -1))


def handle_upper(ctx): return _value(ctx, "upper")
def handle_lower(ctx): return _value(ctx, "lower")
def handle_title(ctx): return _value(ctx, "initcap")
def handle_trim(ctx): return _value(ctx, "trim")
def handle_ltrim(ctx): return _value(ctx, "ltrim")
def handle_rtrim(ctx): return _value(ctx, "rtrim")
def handle_reverse(ctx): return _value(ctx, "reverse")
def handle_length(ctx): return _value(ctx, "length")


def handle_replace(ctx: HandlerContext) -> HandlerResult:
    # replace accepts Column arguments, not Python pattern strings.
    return _value(ctx, "replace", ctx.make_literal(ctx.get_string_parameter("search")),
                  ctx.make_literal(ctx.get_string_parameter("replacement", "")))


def handle_substring(ctx: HandlerContext) -> HandlerResult:
    return _value(ctx, "substring", _int32(ctx, "start"), _int32(ctx, "length"))


def handle_lpad(ctx: HandlerContext) -> HandlerResult:
    return _value(ctx, "lpad", _int32(ctx, "length"), native(ctx.get_string_parameter("pad", "0")))


def handle_rpad(ctx: HandlerContext) -> HandlerResult:
    return _value(ctx, "rpad", _int32(ctx, "length"), native(ctx.get_string_parameter("pad", "0")))


def handle_regex_extract(ctx: HandlerContext) -> HandlerResult:
    return _value(ctx, "regexp_extract", native(ctx.get_string_parameter("pattern")),
                  _int32(ctx, "group", 0))


def handle_regex_replace(ctx: HandlerContext) -> HandlerResult:
    return _value(ctx, "regexp_replace", native(ctx.get_string_parameter("pattern")),
                  native(ctx.get_string_parameter("replacement", "")))


STRING_HANDLERS = {
    "string.concat.v1": handle_concat,
    "string.split.v1": handle_split,
    "string.upper.v1": handle_upper,
    "string.lower.v1": handle_lower,
    "string.title.v1": handle_title,
    "string.trim.v1": handle_trim,
    "string.ltrim.v1": handle_ltrim,
    "string.rtrim.v1": handle_rtrim,
    "string.reverse.v1": handle_reverse,
    "string.replace.v1": handle_replace,
    "string.substring.v1": handle_substring,
    "string.lpad.v1": handle_lpad,
    "string.rpad.v1": handle_rpad,
    "string.length.v1": handle_length,
    "string.regex_extract.v1": handle_regex_extract,
    "string.regex_replace.v1": handle_regex_replace,
}
