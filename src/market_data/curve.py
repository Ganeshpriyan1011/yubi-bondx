"""Yield-curve interpolation and discount-factor lookup."""

from bisect import bisect_left
import math
from datetime import date
from decimal import Decimal
from typing import Tuple

from src.market_data.models import CurveNode, CurveQuoteType, YieldCurve
from src.validation.errors import BondXMarketDataError


def _interpolation_weight(
    left_date: date,
    right_date: date,
    query_date: date,
) -> Decimal:
    span_days = (right_date - left_date).days
    if span_days <= 0:
        raise BondXMarketDataError("nodes", "curve node dates must be increasing")
    return Decimal((query_date - left_date).days) / Decimal(span_days)


def _bracketing_nodes(
    curve: YieldCurve,
    query_date: date,
) -> Tuple[CurveNode, CurveNode]:
    nodes = curve.nodes
    index = bisect_left(
        nodes,
        query_date,
        key=lambda node: node.maturity_date,
    )
    if index < len(nodes) and nodes[index].maturity_date == query_date:
        return nodes[index], nodes[index]
    if index == 0 or index == len(nodes):
        raise BondXMarketDataError(
            "curve_date",
            "curve query is outside supplied node coverage; extrapolation is disabled",
            query_date,
        )
    return nodes[index - 1], nodes[index]


def discount_factor(curve: YieldCurve, query_date: date) -> Decimal:
    """Return reference-date DF at a date using the declared curve convention."""
    if query_date < curve.reference_date:
        raise BondXMarketDataError(
            "curve_date", "curve query cannot precede the reference date", query_date
        )
    if query_date == curve.reference_date:
        return Decimal("1")

    left, right = _bracketing_nodes(curve, query_date)
    if left is right:
        interpolated = left.value
    else:
        weight = _interpolation_weight(
            left.maturity_date, right.maturity_date, query_date
        )
        interpolated = left.value + (right.value - left.value) * weight

    if curve.quote_type == CurveQuoteType.DISCOUNT_FACTOR:
        result = interpolated
    else:
        time = Decimal((query_date - curve.reference_date).days) / Decimal(365)
        exponent = -float(interpolated * time)
        try:
            result = Decimal(str(math.exp(exponent)))
        except OverflowError as error:
            raise BondXMarketDataError(
                "discount_factor",
                "zero-rate curve produced a non-finite discount factor",
                query_date,
            ) from error

    if not result.is_finite() or result <= 0:
        raise BondXMarketDataError(
            "discount_factor",
            "curve produced a non-positive or non-finite discount factor",
            query_date,
        )
    return result
