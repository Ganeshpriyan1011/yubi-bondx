from datetime import date
from decimal import Decimal, localcontext
import math

import pytest

from src.models.bonds import (
    BondTerms,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)
from src.pricing.yield_solver import (
    MarketPriceType,
    yield_to_maturity,
)
from src.validation.errors import BondXSolverError


def make_terms(
    *,
    issue,
    maturity,
    settlement,
    coupon=Decimal("0"),
    frequency=None,
    day_count=DayCountConvention.ACT_365_FIXED,
    compounding=CompoundingConvention.ANNUAL,
    first_coupon=None,
    yield_day_count=None,
):
    return BondTerms(
        instrument_id="YTM-TEST",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=coupon,
        coupon_frequency=frequency,
        issue_date=issue,
        maturity_date=maturity,
        settlement_date=settlement,
        first_coupon_date=first_coupon,
        day_count_convention=day_count,
        yield_day_count_convention=yield_day_count,
        compounding_convention=compounding,
    )


def test_annual_compounded_zero_coupon_yield_matches_closed_form():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    market_price = Decimal("1000") / Decimal("1.05")

    result = yield_to_maturity(terms, market_price)

    assert abs(result.annual_yield - Decimal("0.05")) < Decimal("1e-12")
    assert abs(result.log_price_residual) < Decimal("1e-12")


def test_log_price_residual_matches_repricing_at_returned_yield():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    with localcontext() as context:
        context.prec = 50
        market_price = Decimal("1000") / Decimal("1.05")

    result = yield_to_maturity(terms, market_price)
    independently_repriced = Decimal("1000") * Decimal(
        str(math.exp(-math.log1p(float(result.annual_yield))))
    )
    with localcontext() as context:
        context.prec = 50
        expected_log_residual = (independently_repriced / market_price).ln()

    assert expected_log_residual != 0
    assert abs(result.log_price_residual - expected_log_residual) < Decimal("1e-18")


def test_regular_coupon_yield_matches_independent_two_cashflow_formula():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2025, 1, 1),
        settlement=date(2023, 1, 1),
        coupon=Decimal("0.08"),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ISDA,
        compounding=CompoundingConvention.ANNUAL,
    )
    independent_price = (
        80 / (1.05) + 1080 / (1.05**2)
    )

    result = yield_to_maturity(terms, Decimal(str(independent_price)))

    assert abs(result.annual_yield - Decimal("0.05")) < Decimal("1e-12")


def test_negative_annual_yield_is_supported_inside_compounding_domain():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    market_price = Decimal("1020")
    expected = Decimal("1000") / market_price - Decimal("1")

    result = yield_to_maturity(terms, market_price)

    assert result.annual_yield < 0
    assert abs(result.annual_yield - expected) < Decimal("1e-12")


def test_continuous_compounded_yield_matches_closed_form():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
        compounding=CompoundingConvention.CONTINUOUS,
    )
    market_price = Decimal(str(1000 * math.exp(-0.04)))

    result = yield_to_maturity(terms, market_price)

    assert abs(result.annual_yield - Decimal("0.04")) < Decimal("1e-12")


def test_irregular_cashflow_ytm_uses_each_actual_payment_time():
    settlement = date(2024, 1, 15)
    payments = [
        (date(2024, 10, 15), 274),
        (date(2025, 4, 15), 456),
        (date(2025, 10, 15), 639),
        (date(2026, 1, 15), 731),
    ]
    terms = make_terms(
        issue=settlement,
        maturity=date(2026, 1, 15),
        settlement=settlement,
        coupon=Decimal("0.08"),
        frequency=Frequency.SEMIANNUAL,
        day_count=DayCountConvention.ACT_365_FIXED,
        compounding=CompoundingConvention.SEMIANNUAL,
        first_coupon=date(2024, 10, 15),
    )
    cashflows = [Decimal("1000") * Decimal("0.08") * Decimal(274) / Decimal(365)]
    cashflows.extend(
        [
            Decimal("1000") * Decimal("0.08") * Decimal(182) / Decimal(365),
            Decimal("1000") * Decimal("0.08") * Decimal(183) / Decimal(365),
            Decimal("1000")
            + Decimal("1000") * Decimal("0.08") * Decimal(92) / Decimal(365),
        ]
    )
    known_yield = 0.06
    independent_price = sum(
        float(amount)
        / (1 + known_yield / 2) ** (2 * day_count / 365)
        for amount, (_, day_count) in zip(cashflows, payments)
    )

    result = yield_to_maturity(terms, Decimal(str(independent_price)))

    assert abs(result.annual_yield - Decimal(str(known_yield))) < Decimal("1e-10")


def test_yield_day_count_can_differ_from_coupon_accrual_convention():
    settlement = date(2024, 1, 1)
    terms = make_terms(
        issue=settlement,
        maturity=date(2025, 1, 1),
        settlement=settlement,
        coupon=Decimal("0.08"),
        frequency=Frequency.SEMIANNUAL,
        day_count=DayCountConvention.ACT_360,
        yield_day_count=DayCountConvention.ACT_365_FIXED,
        compounding=CompoundingConvention.SEMIANNUAL,
    )
    first_cashflow = Decimal("1000") * Decimal("0.08") * Decimal(182) / Decimal(360)
    final_cashflow = (
        Decimal("1000")
        + Decimal("1000") * Decimal("0.08") * Decimal(184) / Decimal(360)
    )
    known_yield = 0.04
    independent_price = (
        float(first_cashflow)
        / (1 + known_yield / 2) ** (2 * 182 / 365)
        + float(final_cashflow)
        / (1 + known_yield / 2) ** (2 * 366 / 365)
    )

    result = yield_to_maturity(terms, Decimal(str(independent_price)))

    assert terms.effective_yield_day_count_convention == DayCountConvention.ACT_365_FIXED
    assert abs(result.annual_yield - Decimal(str(known_yield))) < Decimal("1e-10")
    assert terms.day_count_convention == DayCountConvention.ACT_360


def test_clean_market_quote_is_converted_using_accrued_interest():
    settlement = date(2024, 4, 1)
    terms = make_terms(
        issue=date(2024, 1, 1),
        maturity=date(2025, 1, 1),
        settlement=settlement,
        coupon=Decimal("0.08"),
        frequency=Frequency.SEMIANNUAL,
        day_count=DayCountConvention.ACT_360,
        compounding=CompoundingConvention.SEMIANNUAL,
    )
    accrued = Decimal("1000") * Decimal("0.08") * Decimal(91) / Decimal(360)
    first_cashflow = Decimal("1000") * Decimal("0.08") * Decimal(182) / Decimal(360)
    final_cashflow = (
        Decimal("1000")
        + Decimal("1000") * Decimal("0.08") * Decimal(184) / Decimal(360)
    )
    known_yield = 0.06
    dirty_price = Decimal(
        str(
            float(first_cashflow) / (1 + known_yield / 2) ** (2 * 91 / 360)
            + float(final_cashflow) / (1 + known_yield / 2) ** (2 * 275 / 360)
        )
    )
    clean_price = dirty_price - accrued

    result = yield_to_maturity(
        terms,
        clean_price,
        market_price_type=MarketPriceType.CLEAN,
    )

    assert result.dirty_price == dirty_price
    assert result.clean_price == clean_price
    assert result.accrued_interest == accrued
    assert abs(result.annual_yield - Decimal(str(known_yield))) < Decimal("1e-10")


def test_ytm_at_coupon_settlement_excludes_same_day_coupon():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2025, 1, 1),
        settlement=date(2024, 1, 1),
        coupon=Decimal("0.08"),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ISDA,
        compounding=CompoundingConvention.ANNUAL,
    )
    remaining_final_cashflow = Decimal("1080")
    market_price = remaining_final_cashflow / Decimal("1.05")

    result = yield_to_maturity(terms, market_price)

    assert result.accrued_interest == Decimal("0")
    assert abs(result.annual_yield - Decimal("0.05")) < Decimal("1e-12")


def test_solver_failure_is_explicit_for_zero_market_price():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    with pytest.raises(BondXSolverError, match="dirty market price"):
        yield_to_maturity(terms, Decimal("0"))


def test_unsupported_market_price_type_is_rejected():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    with pytest.raises(BondXSolverError, match="unsupported market price type"):
        yield_to_maturity(
            terms,
            Decimal("950"),
            market_price_type="mid",
        )


def test_solver_failure_is_explicit_when_no_future_flows_remain():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2024, 1, 1),
    )
    with pytest.raises(BondXSolverError, match="no future"):
        yield_to_maturity(terms, Decimal("1000"))


def test_solver_non_convergence_is_explicit():
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    with pytest.raises(BondXSolverError):
        yield_to_maturity(terms, Decimal("800"), max_iterations=1)


@pytest.mark.parametrize("known_yield", [1e-10, -0.9, -0.9999999999995])
def test_solver_is_stable_for_low_and_near_domain_negative_yields(known_yield):
    terms = make_terms(
        issue=date(2023, 1, 1),
        maturity=date(2024, 1, 1),
        settlement=date(2023, 1, 1),
    )
    time = 365 / 365
    market_price = Decimal(str(1000 / (1 + known_yield) ** time))

    result = yield_to_maturity(
        terms,
        market_price,
        tolerance=1e-14,
    )

    assert result.annual_yield > Decimal("-1")
    assert abs(result.annual_yield - Decimal(str(known_yield))) < Decimal("1e-11")


def test_solver_handles_century_maturity():
    terms = make_terms(
        issue=date(2000, 1, 1),
        maturity=date(2100, 1, 1),
        settlement=date(2000, 1, 1),
    )
    time = Decimal(36525) / Decimal(365)
    market_price = Decimal(str(1000 / (1.05 ** float(time))))

    result = yield_to_maturity(terms, market_price)

    assert abs(result.annual_yield - Decimal("0.05")) < Decimal("1e-10")


def test_solver_handles_large_but_finite_notional():
    face = Decimal("1e300")
    terms = BondTerms(
        instrument_id="LARGE-NOTIONAL",
        face_value=face,
        currency="INR",
        coupon_rate=Decimal("0"),
        coupon_frequency=None,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        compounding_convention=CompoundingConvention.ANNUAL,
    )
    time = 366 / 365
    market_price = Decimal(str(float(face) / (1.05**time)))

    result = yield_to_maturity(terms, market_price)

    assert abs(result.annual_yield - Decimal("0.05")) < Decimal("1e-10")
