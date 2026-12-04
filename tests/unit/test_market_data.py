from datetime import date, timedelta
from decimal import Decimal, localcontext

import pytest
from pydantic import ValidationError

from src.market_data.curve import discount_factor
from src.market_data.models import (
    CurveNode,
    CurveQuoteType,
    MarketDataSnapshot,
    YieldCurve,
)
from src.validation.errors import BondXMarketDataError


REFERENCE = date(2024, 1, 1)


def make_curve(quote_type, nodes):
    return YieldCurve(
        curve_id="GOVT-INR",
        version="2024-01-01-v1",
        reference_date=REFERENCE,
        currency="INR",
        quote_type=quote_type,
        nodes=nodes,
    )


def test_zero_rate_curve_uses_continuous_compounding_and_linear_rate_interpolation():
    curve = make_curve(
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        (
            CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.04")),
            CurveNode(maturity_date=date(2026, 1, 1), value=Decimal("0.06")),
        ),
    )
    query = date(2025, 7, 2)
    weight = Decimal((query - date(2025, 1, 1)).days) / Decimal(
        (date(2026, 1, 1) - date(2025, 1, 1)).days
    )
    interpolated_rate = Decimal("0.04") + Decimal("0.02") * weight
    time = Decimal((query - REFERENCE).days) / Decimal(365)
    expected = Decimal(str(__import__("math").exp(float(-interpolated_rate * time))))
    assert abs(discount_factor(curve, query) - expected) < Decimal("1e-25")


def test_discount_factor_curve_interpolates_in_discount_factor_space():
    curve = make_curve(
        CurveQuoteType.DISCOUNT_FACTOR,
        (
            CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.96")),
            CurveNode(maturity_date=date(2026, 1, 1), value=Decimal("0.92")),
        ),
    )
    query = date(2025, 7, 2)
    weight = Decimal((query - date(2025, 1, 1)).days) / Decimal(
        (date(2026, 1, 1) - date(2025, 1, 1)).days
    )
    expected = Decimal("0.96") + (Decimal("0.92") - Decimal("0.96")) * weight
    assert discount_factor(curve, query) == expected


def test_reference_date_discount_factor_is_one():
    curve = make_curve(
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.05")),),
    )
    assert discount_factor(curve, REFERENCE) == Decimal("1")


def test_exact_discount_factor_node_is_returned_without_interpolation():
    curve = make_curve(
        CurveQuoteType.DISCOUNT_FACTOR,
        (
            CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.96")),
            CurveNode(maturity_date=date(2026, 1, 1), value=Decimal("0.92")),
        ),
    )
    assert discount_factor(curve, date(2025, 1, 1)) == Decimal("0.96")


def test_negative_zero_rate_produces_valid_discount_factor_above_one():
    curve = make_curve(
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("-0.02")),),
    )
    assert discount_factor(curve, date(2025, 1, 1)) > Decimal("1")


@pytest.mark.parametrize(
    ("rate", "years"),
    (
        ("0.035", 1),
        ("-0.02", 1),
        ("5", 30),
        ("-5", 30),
    ),
)
def test_zero_rate_discount_factor_matches_decimal_exp_reference(rate, years):
    query = REFERENCE + timedelta(days=365 * years)
    curve = make_curve(
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        (CurveNode(maturity_date=query, value=Decimal(rate)),),
    )
    with localcontext() as context:
        context.prec = 60
        time = Decimal((query - REFERENCE).days) / Decimal(365)
        expected = (-Decimal(rate) * time).exp()
        actual = discount_factor(curve, query)
        relative_error = abs((actual - expected) / expected)

    assert actual > 0
    assert relative_error < Decimal("2e-15")


@pytest.mark.parametrize("query", [date(2023, 12, 31), date(2025, 1, 2)])
def test_curve_extrapolation_is_rejected(query):
    curve = make_curve(
        CurveQuoteType.DISCOUNT_FACTOR,
        (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.95")),),
    )
    with pytest.raises(BondXMarketDataError):
        discount_factor(curve, query)


def test_duplicate_curve_nodes_are_rejected():
    with pytest.raises(ValidationError):
        make_curve(
            CurveQuoteType.DISCOUNT_FACTOR,
            (
                CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.95")),
                CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.94")),
            ),
        )


def test_non_positive_discount_factor_node_is_rejected():
    with pytest.raises(ValidationError):
        make_curve(
            CurveQuoteType.DISCOUNT_FACTOR,
            (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0")),),
        )


@pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity")])
def test_non_finite_discount_factor_node_is_rejected(value):
    with pytest.raises(ValidationError):
        make_curve(
            CurveQuoteType.DISCOUNT_FACTOR,
            (CurveNode(maturity_date=date(2025, 1, 1), value=value),),
        )


def test_overflowing_zero_rate_discount_factor_is_rejected():
    curve = make_curve(
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("-1000")),),
    )
    with pytest.raises(BondXMarketDataError):
        discount_factor(curve, date(2025, 1, 1))


def test_underflowing_zero_rate_discount_factor_is_rejected():
    curve = make_curve(
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("1000")),),
    )
    with pytest.raises(BondXMarketDataError, match="non-positive or non-finite"):
        discount_factor(curve, date(2025, 1, 1))


def test_snapshot_contains_versioned_curve():
    curve = make_curve(
        CurveQuoteType.DISCOUNT_FACTOR,
        (CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("0.95")),),
    )
    snapshot = MarketDataSnapshot(
        snapshot_id="snapshot-1",
        version="v1",
        curve=curve,
    )
    assert snapshot.curve.version == "2024-01-01-v1"
