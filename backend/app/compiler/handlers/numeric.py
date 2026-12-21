"""Numerical transformations with registry-aligned type resolution."""

from sys import float_info

from app.compiler.expressions import (
    BinaryOperator as Op, binary, cast, conditional, failure, function, native,
)
from .base import HandlerContext, HandlerResult
from .basic import promote_all


def _operands(ctx):
    left, right = ctx.get_expression("left"), ctx.get_expression("right")
    # Preserve individual decimal precision/scale for Spark arithmetic formulas.
    # For non-decimal arithmetic, explicitly apply the registry common type.
    if "decimal" in (left.data_type.name, right.data_type.name):
        return left, right
    return promote_all(ctx, (left, right))


def _finite(ctx, result):
    """Fail (or return null) for NaN/infinity; JSON cannot represent these."""
    dtype = ctx.output_type
    if dtype.name not in {"float", "double"}:
        return result
    boolean = ctx.primitive_type("boolean", nullable=dtype.nullable)
    max_value = ctx.make_literal(
        3.4028234663852886e38 if dtype.name == "float" else float_info.max,
        ctx.primitive_type("double"),
    )
    invalid = binary(Op.OR, function("isnan", result, data_type=ctx.primitive_type("boolean")),
                     binary(Op.GREATER_THAN, function("abs", result, data_type=dtype),
                            max_value, boolean), boolean)
    on_error = (ctx.make_null(dtype) if ctx.returns_null_on_error
                else failure("Non-finite numeric result.", dtype))
    return conditional(invalid, on_error, result, dtype)


def _result(ctx, value):
    return ctx.result(_finite(ctx, value))


def _arithmetic(ctx, operator):
    left, right = _operands(ctx)
    value = binary(operator, left, right, ctx.output_type)
    # Explicit output cast pins decimal precision and the registry result type.
    return _result(ctx, cast(value, ctx.output_type))


def handle_add(ctx): return _arithmetic(ctx, Op.ADD)
def handle_subtract(ctx): return _arithmetic(ctx, Op.SUBTRACT)
def handle_multiply(ctx): return _arithmetic(ctx, Op.MULTIPLY)
def handle_modulo(ctx): return _arithmetic(ctx, Op.MODULO)


def handle_divide(ctx: HandlerContext) -> HandlerResult:
    left, right = _operands(ctx)
    result = function("try_divide", left, right, data_type=ctx.output_type)
    return _result(ctx, cast(result, ctx.output_type))


def handle_power(ctx: HandlerContext) -> HandlerResult:
    left, right = _operands(ctx)
    return _result(ctx, function("pow", left, right, data_type=ctx.output_type))


def _unary(ctx, name, *args):
    result = function(name, ctx.get_expression("value"), *args, data_type=ctx.output_type)
    return _result(ctx, cast(result, ctx.output_type))


def handle_abs(ctx): return _unary(ctx, "abs")
def handle_ceil(ctx): return _unary(ctx, "ceil")
def handle_floor(ctx): return _unary(ctx, "floor")
def handle_sqrt(ctx): return _unary(ctx, "sqrt")


def handle_round(ctx: HandlerContext) -> HandlerResult:
    scale = ctx.get_integer_parameter("scale", 2)
    ctx.require(-(2**31) <= scale < 2**31, "Round scale exceeds Spark integer range.")
    return _unary(ctx, "round", native(scale))


def _extreme(ctx, name):
    values = promote_all(ctx, ctx.get_expressions("values"))
    return _result(ctx, function(name, *values, data_type=ctx.output_type))


def handle_min(ctx): return _extreme(ctx, "least")
def handle_max(ctx): return _extreme(ctx, "greatest")


NUMERIC_HANDLERS = {
    "numeric.add.v1": handle_add,
    "numeric.subtract.v1": handle_subtract,
    "numeric.multiply.v1": handle_multiply,
    "numeric.divide.v1": handle_divide,
    "numeric.modulo.v1": handle_modulo,
    "numeric.power.v1": handle_power,
    "numeric.abs.v1": handle_abs,
    "numeric.ceil.v1": handle_ceil,
    "numeric.floor.v1": handle_floor,
    "numeric.sqrt.v1": handle_sqrt,
    "numeric.round.v1": handle_round,
    "numeric.min.v1": handle_min,
    "numeric.max.v1": handle_max,
}
