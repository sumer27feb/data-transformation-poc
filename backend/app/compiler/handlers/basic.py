"""Basic transformations and shared, registry-driven operand promotion."""

from decimal import Decimal
from sys import float_info
from typing import Any

from app.compiler.expressions import (
    BinaryOperator as Op, CastMode, Expression, binary, cast, conditional,
    function, same_type_shape,
)
from app.compiler.type_system import LogicalType
from .base import HandlerContext, HandlerResult, mutable_value


def promote(ctx: HandlerContext, value: Expression, target: LogicalType) -> Expression:
    """Promote to a common type already admitted by Stage 1.

    Preserve operand nullability, including nested nullability. Unlike direct
    target assignment, common-type promotion can widen decimal/complex values.
    """
    source = value.data_type
    if source.name == "null":
        return ctx.make_null(target)

    target = target.with_nullable(source.nullable)
    common = ctx.types.common_type([source, target])
    ctx.require(
        same_type_shape(common, target)
        and ctx.types.is_compatible(common, target, check_nullability=True),
        "Operand cannot be promoted to the resolved common type.",
    )
    if same_type_shape(source, target):
        return value
    return cast(value, target)


def promote_all(ctx: HandlerContext, values: tuple[Expression, ...],
                target: LogicalType | None = None) -> tuple[Expression, ...]:
    target = target if target is not None else ctx.common_type(values)
    return tuple(promote(ctx, value, target) for value in values)


def typed_literal(ctx: HandlerContext, value: Any, dtype: LogicalType) -> Expression:
    """Construct an exact typed literal; remove insignificant decimal zeros."""
    def normalize(item, kind):
        if item is None:
            return None
        if kind.name == "decimal":
            decimal = Decimal(str(item))
            sign, digits, exponent = decimal.as_tuple()
            if decimal == 0:
                return Decimal(0)
            while exponent < -kind.scale and digits[-1] == 0:
                digits = digits[:-1]
                exponent += 1
            return Decimal((sign, digits, exponent))
        if kind.name == "array":
            return [normalize(v, kind.element_type) for v in item]
        if kind.name == "object":
            return {k: normalize(v, kind.get_field(k).data_type) for k, v in item.items()}
        if kind.name == "map":
            return {k: normalize(v, kind.value_type) for k, v in item.items()}
        return item

    if value is None:
        return ctx.make_null(dtype)
    return ctx.make_literal(normalize(mutable_value(value), dtype), dtype)


def handle_direct(ctx: HandlerContext) -> HandlerResult:
    return ctx.result(ctx.get_expression("value"))


def is_non_null(ctx: HandlerContext, value: Expression) -> Expression:
    return function("isnotnull", value, data_type=ctx.primitive_type("boolean"))


def is_null(ctx: HandlerContext, value: Expression) -> Expression:
    return function("isnull", value, data_type=ctx.primitive_type("boolean"))


def combine(ctx: HandlerContext, operator: Op, *values: Expression) -> Expression:
    """Combine predicates without introducing untyped SQL or unsafe evaluation."""
    if not values:
        return ctx.make_literal(operator == Op.AND, ctx.primitive_type("boolean"))
    result = values[0]
    for value in values[1:]:
        result = binary(operator, result, value, ctx.primitive_type(
            "boolean", nullable=result.data_type.nullable or value.data_type.nullable))
    return result


def non_finite(ctx: HandlerContext, value: Expression) -> Expression:
    """Detect non-JSON floating values, including overflow to infinity."""
    if value.data_type.name not in {"float", "double"}:
        return ctx.make_literal(False, ctx.primitive_type("boolean"))
    limit = ctx.make_literal(
        3.4028234663852886e38 if value.data_type.name == "float" else float_info.max,
        ctx.primitive_type("double"),
    )
    return combine(ctx, Op.OR,
        function("isnan", value, data_type=ctx.primitive_type("boolean")),
        binary(Op.GREATER_THAN,
               function("abs", value, data_type=value.data_type),
               limit, ctx.primitive_type("boolean", nullable=value.data_type.nullable)),
    )


def checked_result(ctx: HandlerContext, value: Expression, *, eligible: Expression,
                   code: str, message: str) -> HandlerResult:
    """Classify null-on-error/overflow without turning ordinary input nulls into errors.

    The supplied value must already be safe to evaluate in ANSI mode. A rejected
    row may have a null placeholder; the compiler retains its declared output type
    for downstream accepted-row type checking.
    """
    invalid = is_null(ctx, value)
    if value.data_type.name in {"float", "double"}:
        invalid = combine(ctx, Op.OR, invalid, non_finite(ctx, value))
    predicate = combine(ctx, Op.AND, eligible, invalid)
    failures = ((ctx.record_failure(predicate, code=code, message=message),)
                if ctx.fails_on_error else ())
    dtype = ctx.output_type.with_nullable(True)
    # Null-on-error policies must suppress infinity/NaN as well as SQL NULL.
    # The same safe placeholder is used for rejected rows.
    safe = (conditional(non_finite(ctx, value), ctx.make_null(dtype), value, dtype)
            if value.data_type.name in {"float", "double"} else value)
    return ctx.safe_result(safe, failures=failures)


def handle_cast(ctx: HandlerContext) -> HandlerResult:
    value = ctx.get_expression("value")
    target = ctx.get_type_parameter("target_type")
    if value.data_type.name == "null":
        # Preserve registry validation while avoiding a meaningless complex TRY_CAST.
        converted = ctx.explicit_cast(value, target, mode=CastMode.SAFE)
        return ctx.safe_result(ctx.make_null(converted.data_type))
    converted = ctx.explicit_cast(value, target, mode=CastMode.SAFE)
    return checked_result(ctx, converted, eligible=is_non_null(ctx, value),
                          code="CAST_FAILED",
                          message="Value cannot be converted to the requested type.")


def handle_constant(ctx: HandlerContext) -> HandlerResult:
    return ctx.result(typed_literal(ctx, ctx.get_parameter("value"), ctx.output_type))


def _coalesce(ctx: HandlerContext, values: tuple[Expression, ...]) -> HandlerResult:
    return ctx.result(function("coalesce", *promote_all(ctx, values),
                               data_type=ctx.output_type))


def handle_default(ctx: HandlerContext) -> HandlerResult:
    return _coalesce(ctx, (ctx.get_expression("value"), ctx.get_expression("fallback")))


def handle_coalesce(ctx: HandlerContext) -> HandlerResult:
    return _coalesce(ctx, ctx.get_expressions("values"))


BASIC_HANDLERS = {
    "basic.direct.v1": handle_direct,
    "basic.cast.v1": handle_cast,
    "basic.constant.v1": handle_constant,
    "basic.default.v1": handle_default,
    "basic.coalesce.v1": handle_coalesce,
}
