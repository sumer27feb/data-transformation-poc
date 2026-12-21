"""Basic transformations and shared, registry-driven operand promotion."""

from decimal import Decimal
from typing import Any

from app.compiler.expressions import (
    Expression, cast, function, same_type_shape,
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


def handle_cast(ctx: HandlerContext) -> HandlerResult:
    return ctx.result(ctx.explicit_cast(
        ctx.get_expression("value"), ctx.get_type_parameter("target_type")
    ))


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
