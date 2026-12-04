"""Yield-based bond risk measures using dated contractual cash flows."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Optional, Union

from src.cashflows.cashflows import (
    calculate_accrued_interest,
    generate_cashflows,
)
from src.models.bonds import BondTerms
from src.pricing.yield_math import (
    compounding_periods,
    discount_factor_from_yield,
    present_value_at_yield,
    yield_time_fraction,
)
from src.validation.errors import BondXPricingError, BondXValidationError


Numeric = Union[Decimal, int, float, str]


@dataclass(frozen=True)
class BondRiskMetrics:
    instrument_id: str
    currency: str
    settlement_date: date
    annual_yield: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    macaulay_duration_years: Decimal
    modified_duration_years: Decimal
    convexity_years_squared: Decimal
    dv01: Decimal


def _finite_decimal(value: Numeric, name: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise BondXPricingError(f"{name} must be a finite decimal value") from error
    if not result.is_finite():
        raise BondXPricingError(f"{name} must be finite")
    return result


def calculate_bond_risk(
    terms: BondTerms,
    annual_yield: Numeric,
    settlement_date: Optional[date] = None,
) -> BondRiskMetrics:
    """Calculate durations, convexity, and positive one-bp DV01.

    All PVs are dirty currency prices per instrument. Durations use years from
    ``effective_yield_day_count_convention``. DV01 is a positive price-loss
    magnitude for a +1bp yield move; the corresponding signed price change is
    approximately ``-dv01``.
    """
    settlement = settlement_date or terms.settlement_date
    if settlement < terms.issue_date or settlement > terms.maturity_date:
        raise BondXValidationError(
            "settlement_date",
            "settlement date must be on or after issue and on or before maturity",
        )
    yield_value = _finite_decimal(annual_yield, "annual_yield")
    flows = [
        flow
        for flow in generate_cashflows(terms)
        if flow.payment_date > settlement and flow.total_cash_flow > 0
    ]
    if not flows:
        raise BondXPricingError("no future positive cash flows remain after settlement")

    periods = compounding_periods(terms)
    if periods is None:
        compounding_factor = Decimal("1")
    else:
        compounding_factor = Decimal("1") + yield_value / Decimal(periods)
        if compounding_factor <= 0:
            raise BondXPricingError(
                f"yield must be greater than {-periods} for {periods}-period compounding"
            )

    dirty_price = present_value_at_yield(
        terms, flows, yield_value, settlement
    )
    if not dirty_price.is_finite() or dirty_price <= 0:
        raise BondXPricingError("dirty price must be positive and finite")

    weighted_time = Decimal("0")
    weighted_convexity = Decimal("0")
    for flow in flows:
        time = yield_time_fraction(terms, settlement, flow.payment_date)
        discount_factor = discount_factor_from_yield(
            terms, yield_value, time
        )
        present_value = flow.total_cash_flow * discount_factor
        weighted_time += present_value * time
        if periods is None:
            weighted_convexity += present_value * time * time
        else:
            weighted_convexity += present_value * (
                time * time + time / Decimal(periods)
            )

    macaulay = weighted_time / dirty_price
    modified = macaulay / compounding_factor
    convexity = weighted_convexity / dirty_price
    if periods is not None:
        convexity /= compounding_factor * compounding_factor
    dv01 = dirty_price * modified * Decimal("0.0001")
    values = (macaulay, modified, convexity, dv01)
    if any(not value.is_finite() for value in values):
        raise BondXPricingError("risk analytics produced a non-finite result")

    return BondRiskMetrics(
        instrument_id=terms.instrument_id,
        currency=terms.currency,
        settlement_date=settlement,
        annual_yield=yield_value,
        dirty_price=dirty_price,
        accrued_interest=calculate_accrued_interest(terms, settlement),
        macaulay_duration_years=macaulay,
        modified_duration_years=modified,
        convexity_years_squared=convexity,
        dv01=dv01,
    )
