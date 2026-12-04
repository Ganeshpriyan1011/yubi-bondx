from datetime import date
from decimal import Decimal, localcontext
import math

import pytest

from src.models.bonds import (
    BondTerms,
    CompoundingConvention,
    DayCountConvention,
)
from src.pricing.yield_math import (
    discount_factor_from_yield,
    log_discount_factor_from_yield,
    yield_time_fraction,
)
from src.validation.errors import BondXPricingError


def make_terms(convention):
    return BondTerms(
        instrument_id="YIELD-MATH",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0"),
        coupon_frequency=None,
        issue_date=date(2023, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2023, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        compounding_convention=convention,
    )


def test_periodic_discount_factor_matches_existing_convention():
    terms = make_terms(CompoundingConvention.SEMIANNUAL)
    time = Decimal("1.5")
    expected = Decimal(str((1 + 0.05 / 2) ** (-2 * 1.5)))
    actual = discount_factor_from_yield(terms, Decimal("0.05"), time)
    assert abs(actual - expected) < Decimal("1e-15")


def test_continuous_negative_yield_matches_existing_convention():
    terms = make_terms(CompoundingConvention.CONTINUOUS)
    time = Decimal("2")
    expected = Decimal(str(math.exp(0.02 * 2)))
    actual = discount_factor_from_yield(terms, Decimal("-0.02"), time)
    assert abs(actual - expected) < Decimal("1e-15")


def test_periodic_yield_at_or_below_lower_domain_is_rejected():
    terms = make_terms(CompoundingConvention.SEMIANNUAL)
    with pytest.raises(BondXPricingError):
        log_discount_factor_from_yield(terms, Decimal("-2"), Decimal("1"))


def test_discount_factor_is_stable_near_periodic_lower_yield_boundary():
    terms = make_terms(CompoundingConvention.ANNUAL)
    annual_yield = Decimal("-0.9999999999995")
    with localcontext() as context:
        context.prec = 60
        expected = (Decimal("1") + annual_yield) ** Decimal("-1")
        actual = discount_factor_from_yield(terms, annual_yield, Decimal("1"))
        relative_error = abs((actual - expected) / expected)

    assert actual.is_finite() and actual > 0
    assert relative_error < Decimal("2e-15")


@pytest.mark.parametrize(
    ("annual_yield", "time_fraction", "message"),
    (
        ("1e308", "1000", "non-positive or non-finite"),
        ("-0.9999999999999999", "1000", "overflowing"),
    ),
)
def test_unrepresentable_extreme_discount_factors_fail_explicitly(
    annual_yield, time_fraction, message
):
    terms = make_terms(CompoundingConvention.ANNUAL)
    with pytest.raises(BondXPricingError, match=message):
        discount_factor_from_yield(
            terms,
            Decimal(annual_yield),
            Decimal(time_fraction),
        )


def test_yield_time_fraction_uses_optional_yield_day_count():
    terms = make_terms(CompoundingConvention.ANNUAL).model_copy(
        update={
            "yield_day_count_convention": DayCountConvention.ACT_360,
        }
    )
    fraction = yield_time_fraction(
        terms,
        date(2024, 1, 1),
        date(2024, 7, 1),
    )
    assert fraction == Decimal(182) / Decimal(360)
