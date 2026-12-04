from datetime import date
from decimal import Decimal

import pytest

from src.analytics.sensitivity import analyze_yield_shocks
from src.models.bonds import (
    BondTerms,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)
from src.pricing.yield_math import present_value_at_yield
from src.cashflows.cashflows import generate_cashflows
from src.validation.errors import BondXPricingError


def make_terms(compounding=CompoundingConvention.SEMIANNUAL):
    return BondTerms(
        instrument_id="SENSITIVITY",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 15),
        maturity_date=date(2026, 1, 15),
        settlement_date=date(2024, 3, 15),
        first_coupon_date=date(2024, 4, 15),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        yield_day_count_convention=DayCountConvention.ACT_ACT_ISDA,
        compounding_convention=compounding,
    )


def test_scenarios_report_dirty_repricing_and_signed_changes():
    bond = make_terms()
    base = Decimal("0.05")
    shocks = (Decimal("-0.0001"), Decimal("0.0001"), Decimal("0.01"))
    result = analyze_yield_shocks(bond, base, shocks)
    assert result.base_yield == base
    assert result.accrued_interest > 0
    assert tuple(item.yield_shock for item in result.scenarios) == shocks

    flows = generate_cashflows(bond)
    for scenario in result.scenarios:
        independently_repriced = present_value_at_yield(
            bond, flows, scenario.scenario_yield, bond.settlement_date
        )
        assert scenario.dirty_price == independently_repriced
        assert scenario.price_change == scenario.dirty_price - result.base_dirty_price
        assert scenario.percentage_price_change == (
            scenario.price_change / result.base_dirty_price * Decimal("100")
        )
        if scenario.yield_shock > 0:
            assert scenario.price_change < 0
        else:
            assert scenario.price_change > 0


def test_duration_approximations_improve_for_small_shocks():
    result = analyze_yield_shocks(
        make_terms(),
        Decimal("0.05"),
        (Decimal("0.0001"), Decimal("0.02")),
    )
    small, large = result.scenarios
    small_duration_error = abs(small.price_change - small.duration_price_change)
    small_convexity_error = abs(
        small.price_change - small.duration_convexity_price_change
    )
    large_duration_error = abs(large.price_change - large.duration_price_change)
    large_convexity_error = abs(
        large.price_change - large.duration_convexity_price_change
    )
    assert small_convexity_error < small_duration_error
    assert small_convexity_error / result.base_dirty_price < Decimal("1e-8")
    assert large_duration_error > small_duration_error
    assert large_convexity_error > small_convexity_error


def test_zero_shock_is_exactly_the_base_dirty_price():
    result = analyze_yield_shocks(
        make_terms(), Decimal("0.05"), (Decimal("0"),)
    )
    scenario = result.scenarios[0]
    assert scenario.dirty_price == result.base_dirty_price
    assert scenario.price_change == 0
    assert scenario.percentage_price_change == 0
    assert scenario.duration_price_change == 0
    assert scenario.duration_convexity_price_change == 0


def test_negative_continuous_yield_shocks_are_supported():
    result = analyze_yield_shocks(
        make_terms(CompoundingConvention.CONTINUOUS),
        Decimal("-0.01"),
        (Decimal("-0.005"), Decimal("0.005")),
    )
    assert result.scenarios[0].scenario_yield == Decimal("-0.015")
    assert result.scenarios[0].price_change > 0
    assert result.scenarios[1].price_change < 0


@pytest.mark.parametrize(
    "shocks",
    [(), (Decimal("NaN"),), (Decimal("Infinity"),)],
)
def test_empty_or_non_finite_shocks_are_rejected(shocks):
    with pytest.raises(BondXPricingError):
        analyze_yield_shocks(make_terms(), Decimal("0.05"), shocks)


def test_periodic_scenario_below_valid_domain_is_rejected():
    with pytest.raises(BondXPricingError):
        analyze_yield_shocks(
            make_terms(),
            Decimal("0.05"),
            (Decimal("-2.1"),),
        )


def test_repeated_sensitivity_calculations_are_deterministic():
    args = (
        make_terms(),
        Decimal("0.05"),
        (Decimal("-0.01"), Decimal("0.01")),
    )
    assert analyze_yield_shocks(*args) == analyze_yield_shocks(*args)
