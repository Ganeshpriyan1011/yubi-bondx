from datetime import date
from decimal import Decimal
import math

import pytest
from pydantic import ValidationError

from src.analytics.bond_risk import calculate_bond_risk
from src.cashflows.cashflows import generate_cashflows
from src.market_data.models import (
    CurveNode,
    CurveQuoteType,
    MarketDataSnapshot,
    YieldCurve,
)
from src.models.bonds import (
    BondTerms,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)
from src.pricing.batch import price_bonds_batch
from src.pricing.engine import price_bond
from src.pricing.yield_solver import yield_to_maturity
from src.validation.errors import BondXSolverError
from tests.performance.workloads import synthetic_portfolio, synthetic_snapshot


def make_bond(
    instrument_id,
    *,
    issue=date(2024, 1, 1),
    settlement=date(2024, 1, 1),
    maturity=date(2025, 1, 1),
    coupon=Decimal("0"),
    frequency=None,
    coupon_day_count=DayCountConvention.ACT_365_FIXED,
    yield_day_count=None,
    compounding=CompoundingConvention.SEMIANNUAL,
    first_coupon=None,
    last_coupon=None,
    face=Decimal("1000"),
):
    return BondTerms(
        instrument_id=instrument_id,
        face_value=face,
        currency="INR",
        coupon_rate=coupon,
        coupon_frequency=frequency,
        issue_date=issue,
        settlement_date=settlement,
        maturity_date=maturity,
        first_coupon_date=first_coupon,
        last_coupon_date=last_coupon,
        day_count_convention=coupon_day_count,
        yield_day_count_convention=yield_day_count,
        compounding_convention=compounding,
    )


def direct_periodic_price(bond, rate):
    periods = {
        CompoundingConvention.ANNUAL: 1,
        CompoundingConvention.SEMIANNUAL: 2,
        CompoundingConvention.QUARTERLY: 4,
        CompoundingConvention.MONTHLY: 12,
    }[bond.compounding_convention]
    return sum(
        float(flow.total_cash_flow)
        / (1 + rate / periods)
        ** (
            periods
            * (flow.payment_date - bond.settlement_date).days
            / 365
        )
        for flow in generate_cashflows(bond)
        if flow.payment_date > bond.settlement_date
    )


def direct_act_act_isda(start, end):
    total = 0.0
    cursor = start
    while cursor < end:
        year_end = date(cursor.year + 1, 1, 1)
        segment_end = min(end, year_end)
        leap = (cursor.year % 4 == 0 and cursor.year % 100 != 0) or (
            cursor.year % 400 == 0
        )
        total += (segment_end - cursor).days / (366 if leap else 365)
        cursor = segment_end
    return total


@pytest.mark.parametrize(
    "bond,rate",
    [
        (
            make_bond(
                "SHORT-ZERO",
                settlement=date(2024, 1, 2),
                maturity=date(2024, 2, 1),
                compounding=CompoundingConvention.ANNUAL,
            ),
            0.25,
        ),
        (
            make_bond(
                "LONG-ZERO",
                maturity=date(2124, 1, 1),
                compounding=CompoundingConvention.SEMIANNUAL,
            ),
            0.035,
        ),
    ],
)
def test_short_and_century_maturity_prices_and_yields_remain_finite(bond, rate):
    direct_price = direct_periodic_price(bond, rate)
    solved = yield_to_maturity(bond, Decimal(str(direct_price)))
    risk = calculate_bond_risk(bond, solved.annual_yield)
    assert abs(float(solved.annual_yield) - rate) < 1e-9
    assert risk.dirty_price.is_finite() and risk.dirty_price > 0
    assert risk.macaulay_duration_years.is_finite()
    assert risk.convexity_years_squared.is_finite()


@pytest.mark.parametrize(
    "coupon,rate",
    [
        (Decimal("0.0001"), 0.12),
        (Decimal("0.25"), -1.75),
    ],
)
def test_low_and_high_coupon_stress_across_yield_signs(coupon, rate):
    bond = make_bond(
        f"COUPON-{coupon}",
        maturity=date(2034, 1, 1),
        coupon=coupon,
        frequency=Frequency.SEMIANNUAL,
    )
    direct_price = direct_periodic_price(bond, rate)
    solved = yield_to_maturity(bond, Decimal(str(direct_price)))
    risk = calculate_bond_risk(bond, solved.annual_yield)
    assert abs(float(solved.annual_yield) - rate) < 1e-9
    assert risk.dirty_price.is_finite() and risk.dirty_price > 0
    assert risk.dv01.is_finite() and risk.dv01 > 0


def test_irregular_coupon_stress_with_distinct_yield_day_count():
    bond = make_bond(
        "IRREGULAR-STRESS",
        issue=date(2024, 1, 15),
        settlement=date(2024, 1, 15),
        maturity=date(2030, 10, 15),
        coupon=Decimal("0.075"),
        frequency=Frequency.SEMIANNUAL,
        coupon_day_count=DayCountConvention.ACT_360,
        yield_day_count=DayCountConvention.ACT_ACT_ISDA,
        compounding=CompoundingConvention.CONTINUOUS,
        first_coupon=date(2024, 3, 15),
        last_coupon=date(2030, 9, 15),
    )
    known_yield = -0.0075
    flows = generate_cashflows(bond)
    direct_price = sum(
        float(flow.total_cash_flow)
        * math.exp(
            -known_yield
            * direct_act_act_isda(
                bond.settlement_date, flow.payment_date
            )
        )
        for flow in flows
        if flow.payment_date > bond.settlement_date
    )
    solved = yield_to_maturity(bond, Decimal(str(direct_price)))
    risk = calculate_bond_risk(bond, solved.annual_yield)
    assert abs(float(solved.annual_yield) - known_yield) < 1e-9
    assert risk.dirty_price.is_finite()
    assert risk.convexity_years_squared.is_finite()


def test_large_representable_notional_remains_finite():
    bond = make_bond(
        "LARGE-NOTIONAL-STRESS",
        face=Decimal("1e300"),
        maturity=date(2025, 1, 1),
    )
    direct_price = direct_periodic_price(bond, 0.05)
    solved = yield_to_maturity(bond, Decimal(str(direct_price)))
    risk = calculate_bond_risk(bond, solved.annual_yield)
    assert abs(float(solved.annual_yield) - 0.05) < 1e-9
    assert risk.dirty_price.is_finite() and risk.dirty_price > 0


@pytest.mark.parametrize(
    "settlement_df,payment_df,expected_price",
    [
        (Decimal("1e-250"), Decimal("1e-200"), Decimal("1e53")),
        (Decimal("1e250"), Decimal("1e200"), Decimal("1e-47")),
    ],
)
def test_extreme_but_representable_discount_factors_price_finitely(
    settlement_df, payment_df, expected_price
):
    reference = date(2024, 1, 1)
    settlement = date(2025, 1, 1)
    maturity = date(2026, 1, 1)
    bond = make_bond(
        "EXTREME-DF",
        issue=reference,
        settlement=settlement,
        maturity=maturity,
    )
    curve = YieldCurve(
        curve_id="EXTREME-DF",
        version="v1",
        reference_date=reference,
        currency="INR",
        quote_type=CurveQuoteType.DISCOUNT_FACTOR,
        nodes=(
            CurveNode(maturity_date=settlement, value=settlement_df),
            CurveNode(maturity_date=maturity, value=payment_df),
        ),
    )
    snapshot = MarketDataSnapshot(
        snapshot_id="extreme-snapshot",
        version="v1",
        curve=curve,
    )
    result = price_bond(bond, snapshot)
    assert result.dirty_price == expected_price
    assert result.dirty_price.is_finite() and result.dirty_price > 0


def test_non_finite_curve_input_and_solver_failure_are_explicit():
    with pytest.raises(ValidationError):
        CurveNode(maturity_date=date(2025, 1, 1), value=Decimal("NaN"))

    bond = make_bond("SOLVER-FAILURE")
    with pytest.raises(BondXSolverError):
        yield_to_maturity(bond, Decimal("800"), max_iterations=1)


def test_large_synthetic_batch_is_ordered_successful_and_deterministic():
    bonds = synthetic_portfolio(1000)
    snapshot = synthetic_snapshot()
    outcomes = price_bonds_batch(bonds, snapshot)
    repeated = price_bonds_batch(bonds, snapshot)
    assert len(outcomes) == len(bonds)
    assert outcomes == repeated
    assert all(outcome.status.value == "success" for outcome in outcomes)
    assert [outcome.input_index for outcome in outcomes] == list(range(len(bonds)))
    assert [outcome.instrument_id for outcome in outcomes] == [
        bond.instrument_id for bond in bonds
    ]
