"""Numerical transformations with registry-aligned type resolution."""

from app.compiler.expressions import (
    BinaryOperator as Op, CastMode, binary, cast, conditional, function, native,
)
from .base import HandlerContext, HandlerResult
from .basic import checked_result, combine, is_non_null, non_finite, promote_all


def _operands(ctx):
    left, right = ctx.get_expression("left"), ctx.get_expression("right")
    # Preserve individual decimal precision/scale for Spark arithmetic formulas.
    if "decimal" in (left.data_type.name, right.data_type.name):
        return left, right
    return promote_all(ctx, (left, right))


def _result(ctx, value, inputs, *, skip_nulls=False):
    eligible = combine(ctx, Op.OR if skip_nulls else Op.AND,
                       *(is_non_null(ctx, item) for item in inputs))
    return checked_result(ctx, value, eligible=eligible,
                          code="NUMERIC_EVALUATION_FAILED",
                          message="Numeric operation produced an invalid, overflowing or non-finite result.")


def _safe_cast(ctx, value):
    return cast(value, ctx.output_type.with_nullable(True), mode=CastMode.SAFE)


def _arithmetic(ctx, name):
    left, right = _operands(ctx)
    value = function(name, left, right, data_type=ctx.output_type.with_nullable(True))
    return _result(ctx, _safe_cast(ctx, value), (left, right))


def handle_add(ctx): return _arithmetic(ctx, "try_add")
def handle_subtract(ctx): return _arithmetic(ctx, "try_subtract")
def handle_multiply(ctx): return _arithmetic(ctx, "try_multiply")
def handle_divide(ctx): return _arithmetic(ctx, "try_divide")


def handle_modulo(ctx):
    left, right = _operands(ctx)
    dtype = ctx.output_type.with_nullable(True)
    zero = ctx.make_literal(0, right.data_type.with_nullable(False))
    invalid = binary(Op.EQUAL, right, zero,
                     ctx.primitive_type("boolean", nullable=right.data_type.nullable))
    # Spark 3.5 has no try_mod. CASE guards the native remainder before evaluation.
    result = conditional(invalid, ctx.make_null(dtype),
                         _safe_cast(ctx, binary(Op.MODULO, left, right, dtype)), dtype)
    return _result(ctx, result, (left, right))


def handle_power(ctx):
    left, right = _operands(ctx)
    return _result(ctx, function("pow", left, right, data_type=ctx.output_type.with_nullable(True)),
                   (left, right))


def _unary(ctx, name, *args):
    value = ctx.get_expression("value")
    dtype = ctx.output_type.with_nullable(True)
    result = _safe_cast(ctx, function(name, value, *args, data_type=dtype))
    return _result(ctx, result, (value,))


def handle_abs(ctx):
    value = ctx.get_expression("value")
    dtype = ctx.output_type.with_nullable(True)
    result = _safe_cast(ctx, function("abs", value, data_type=dtype))
    if value.data_type.name in {"integer", "long"}:
        minimum = -(2**(31 if value.data_type.name == "integer" else 63))
        invalid = binary(Op.EQUAL, value,
                         ctx.make_literal(minimum, value.data_type.with_nullable(False)),
                         ctx.primitive_type("boolean", nullable=value.data_type.nullable))
        result = conditional(invalid, ctx.make_null(dtype), result, dtype)
    return _result(ctx, result, (value,))


def _integral_round(ctx, name):
    value = ctx.get_expression("value")
    dtype = ctx.output_type.with_nullable(True)
    if value.data_type.name in {"integer", "long"}:
        # Do not route integral values through double (which loses long precision).
        result = _safe_cast(ctx, value)
    else:
        result = _safe_cast(ctx, function(name, value, data_type=dtype))
        if value.data_type.name in {"float", "double"}:
            # Spark ceil/floor can saturate to a long rather than throw.
            bound = ctx.primitive_type("double")
            boolean = ctx.primitive_type("boolean", nullable=value.data_type.nullable)
            invalid = combine(ctx, Op.OR, non_finite(ctx, value),
                binary(Op.GREATER_THAN_OR_EQUAL, value, ctx.make_literal(float(2**63), bound), boolean),
                binary(Op.LESS_THAN, value, ctx.make_literal(float(-(2**63)), bound), boolean))
            result = conditional(invalid, ctx.make_null(dtype), result, dtype)
    return _result(ctx, result, (value,))


def handle_ceil(ctx): return _integral_round(ctx, "ceil")
def handle_floor(ctx): return _integral_round(ctx, "floor")
def handle_sqrt(ctx): return _unary(ctx, "sqrt")


def handle_round(ctx):
    scale = ctx.get_integer_parameter("scale", 2)
    ctx.require(-(2**31) <= scale < 2**31, "Round scale exceeds Spark integer range.")
    value = ctx.get_expression("value")
    dtype = ctx.output_type.with_nullable(True)
    kind = value.data_type.name
    if kind in {"integer", "long"} and scale >= 0:
        result = value
    elif kind in {"integer", "long"} and scale >= -20:
        # Spark integral round can overflow before an outer TRY_CAST. Widen to
        # decimal first (enough room for the rounded long), then narrow safely.
        widened = cast(value, ctx.types.decimal(21, 0, nullable=value.data_type.nullable))
        result = _safe_cast(ctx, function("round", widened, native(scale), data_type=dtype))
    elif kind in {"integer", "long", "float", "double"} and scale < (-20 if kind in {"integer", "long"} else -309):
        result = conditional(is_non_null(ctx, value), ctx.make_literal(0, dtype),
                             ctx.make_null(dtype), dtype)
        if kind in {"float", "double"}:
            result = conditional(non_finite(ctx, value), ctx.make_null(dtype), result, dtype)
    elif kind in {"float", "double"} and scale > 340:
        # All representable finite doubles are unchanged at this precision.
        result = value
    else:
        result = _safe_cast(ctx, function("round", value, native(scale), data_type=dtype))
    return _result(ctx, result, (value,))


def _extreme(ctx, name):
    values = promote_all(ctx, ctx.get_expressions("values"))
    result = function(name, *values, data_type=ctx.output_type.with_nullable(True))
    return _result(ctx, result, values, skip_nulls=True)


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
