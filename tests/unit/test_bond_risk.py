from datetime import date
from decimal import Decimal
import math

import pytest

from src.analytics.bond_risk import calculate_bond_risk
from src.cashflows.cashflows import generate_cashflows
from src.conventions.day_count import day_count_fraction
from src.models.bonds import (
    BondTerms,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)
from src.pricing.yield_math import present_value_at_yield
from src.validation.errors import BondXPricingError, BondXValidationError


def terms(
    coupon_rate=Decimal("0.08"),
    first_coupon_date=None,
    compounding=CompoundingConvention.SEMIANNUAL,
    yield_day_count=DayCountConvention.ACT_365_FIXED,
):
    return BondTerms(
        instrument_id="RISK-TEST",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=coupon_rate,
        coupon_frequency=Frequency.SEMIANNUAL if coupon_rate else None,
        issue_date=date(2024, 1, 15),
        maturity_date=date(2026, 1, 15),
        settlement_date=date(2024, 1, 15),
        first_coupon_date=first_coupon_date,
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        yield_day_count_convention=yield_day_count,
        compounding_convention=compounding,
    )


def reference_risk(bond, rate, settlement):
    periods = (
        None
        if bond.compounding_convention == CompoundingConvention.CONTINUOUS
        else {
            CompoundingConvention.ANNUAL: 1,
            CompoundingConvention.SEMIANNUAL: 2,
            CompoundingConvention.QUARTERLY: 4,
            CompoundingConvention.MONTHLY: 12,
        }[bond.compounding_convention]
    )
    flows = [
        flow
        for flow in generate_cashflows(bond)
        if flow.payment_date > settlement and flow.total_cash_flow > 0
    ]
    values = []
    for flow in flows:
        days = (flow.payment_date - settlement).days
        if bond.effective_yield_day_count_convention == DayCountConvention.ACT_365_FIXED:
            time = days / 365
        else:
            time = float(
                day_count_fraction(
                    settlement,
                    flow.payment_date,
                    bond.effective_yield_day_count_convention,
                )
            )
        factor = (
            math.exp(-rate * time)
            if periods is None
            else (1 + rate / periods) ** (-periods * time)
        )
        values.append((float(flow.total_cash_flow) * factor, time))
    price = sum(pv for pv, _ in values)
    macaulay = sum(pv * time for pv, time in values) / price
    if periods is None:
        modified = macaulay
        convexity = sum(pv * time**2 for pv, time in values) / price
    else:
        base = 1 + rate / periods
        modified = macaulay / base
        convexity = (
            sum(pv * (time**2 + time / periods) for pv, time in values)
            / price
            / base**2
        )
    return price, macaulay, modified, convexity


def test_zero_coupon_risk_matches_closed_form_reference():
    bond = terms(coupon_rate=Decimal("0"))
    rate = Decimal("0.05")
    time = Decimal(731) / Decimal(365)
    result = calculate_bond_risk(bond, rate)

    expected_price = Decimal("1000") / (
        Decimal("1.025") ** (Decimal(2) * time)
    )
    expected_macaulay = time
    expected_modified = time / Decimal("1.025")
    expected_convexity = (time**2 + time / Decimal(2)) / Decimal("1.025") ** 2
    assert abs(result.dirty_price - expected_price) < Decimal("1e-12")
    assert result.macaulay_duration_years == expected_macaulay
    assert abs(result.modified_duration_years - expected_modified) < Decimal("1e-25")
    assert abs(result.convexity_years_squared - expected_convexity) < Decimal("1e-25")
    assert result.dv01 == result.dirty_price * result.modified_duration_years * Decimal("0.0001")


@pytest.mark.parametrize(
    "bond,rate",
    [
        (terms(), Decimal("0.05")),
        (
            terms(
                first_coupon_date=date(2024, 4, 15),
                yield_day_count=DayCountConvention.ACT_ACT_ISDA,
            ),
            Decimal("0.047"),
        ),
    ],
)
def test_regular_and_irregular_cashflow_risk_matches_independent_reference(bond, rate):
    result = calculate_bond_risk(bond, rate)
    expected = reference_risk(bond, float(rate), bond.settlement_date)
    assert math.isclose(float(result.dirty_price), expected[0], rel_tol=1e-13)
    assert math.isclose(
        float(result.macaulay_duration_years), expected[1], rel_tol=1e-13
    )
    assert math.isclose(
        float(result.modified_duration_years), expected[2], rel_tol=1e-13
    )
    assert math.isclose(
        float(result.convexity_years_squared), expected[3], rel_tol=1e-13
    )
    assert result.dv01 > 0
    assert result.accrued_interest == Decimal("0")


@pytest.mark.parametrize(
    "bond,rate",
    [
        (terms(), Decimal("0.05")),
        (
            terms(
                first_coupon_date=date(2024, 4, 15),
                yield_day_count=DayCountConvention.ACT_ACT_ISDA,
            ),
            Decimal("0.047"),
        ),
        (
            terms(compounding=CompoundingConvention.CONTINUOUS),
            Decimal("-0.015"),
        ),
    ],
)
def test_modified_duration_and_convexity_match_central_finite_differences(bond, rate):
    result = calculate_bond_risk(bond, rate)
    step = Decimal("0.001")
    base = present_value_at_yield(
        bond, generate_cashflows(bond), rate, bond.settlement_date
    )
    up = present_value_at_yield(
        bond, generate_cashflows(bond), rate + step, bond.settlement_date
    )
    down = present_value_at_yield(
        bond, generate_cashflows(bond), rate - step, bond.settlement_date
    )

    fd_modified = -(up - down) / (Decimal(2) * step * base)
    fd_convexity = (up - Decimal(2) * base + down) / (step * step * base)
    assert math.isclose(
        float(result.modified_duration_years), float(fd_modified), rel_tol=2e-6
    )
    assert math.isclose(
        float(result.convexity_years_squared), float(fd_convexity), rel_tol=5e-6
    )


@pytest.mark.parametrize(
    "bond,rate",
    [
        (terms(), Decimal("0.05")),
        (
            terms(
                first_coupon_date=date(2024, 4, 15),
                yield_day_count=DayCountConvention.ACT_ACT_ISDA,
            ),
            Decimal("0.047"),
        ),
    ],
)
def test_dv01_matches_actual_one_basis_point_repricing(bond, rate):
    result = calculate_bond_risk(bond, rate)
    repriced = present_value_at_yield(
        bond,
        generate_cashflows(bond),
        rate + Decimal("0.0001"),
        bond.settlement_date,
    )
    actual_loss = result.dirty_price - repriced
    assert actual_loss > 0
    assert abs(result.dv01 - actual_loss) / actual_loss < Decimal("0.0002")
    convexity_adjusted_loss = result.dv01 - (
        result.dirty_price
        * result.convexity_years_squared
        * Decimal("0.5")
        * Decimal("0.0001") ** 2
    )
    assert (
        abs(convexity_adjusted_loss - actual_loss) / actual_loss
        < Decimal("0.00001")
    )


def test_continuous_negative_yield_has_finite_positive_risk_metrics():
    bond = terms(compounding=CompoundingConvention.CONTINUOUS)
    result = calculate_bond_risk(bond, Decimal("-0.015"))
    assert result.dirty_price.is_finite() and result.dirty_price > 0
    assert result.modified_duration_years == result.macaulay_duration_years
    assert result.convexity_years_squared > 0
    assert result.dv01 > 0


def test_periodic_yield_near_lower_boundary_is_valid_but_boundary_is_not():
    bond = terms(coupon_rate=Decimal("0"))
    result = calculate_bond_risk(bond, Decimal("-1.99"))
    assert result.dirty_price.is_finite()
    assert result.dirty_price > 0
    with pytest.raises(BondXPricingError):
        calculate_bond_risk(bond, Decimal("-2"))


def test_settlement_on_coupon_date_excludes_that_payment():
    bond = terms()
    coupon_date = date(2024, 7, 15)
    result = calculate_bond_risk(bond, Decimal("0.05"), coupon_date)
    expected = reference_risk(bond, 0.05, coupon_date)
    assert math.isclose(float(result.dirty_price), expected[0], rel_tol=1e-13)
    assert result.accrued_interest == 0


def test_invalid_settlement_is_rejected():
    bond = terms()
    with pytest.raises(BondXValidationError):
        calculate_bond_risk(bond, Decimal("0.05"), date(2024, 1, 14))
