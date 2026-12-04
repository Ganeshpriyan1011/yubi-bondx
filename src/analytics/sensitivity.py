"""Dirty-price yield-shock repricing and duration approximations."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Iterable, Optional, Union

from src.analytics.bond_risk import calculate_bond_risk
from src.cashflows.cashflows import generate_cashflows
from src.models.bonds import BondTerms
from src.pricing.yield_math import present_value_at_yield
from src.validation.errors import BondXPricingError


Numeric = Union[Decimal, int, float, str]


@dataclass(frozen=True)
class YieldShockScenario:
    """One exact dirty-price repricing and its signed local approximations."""

    yield_shock: Decimal
    scenario_yield: Decimal
    dirty_price: Decimal
    price_change: Decimal
    percentage_price_change: Decimal
    duration_price_change: Decimal
    duration_convexity_price_change: Decimal


@dataclass(frozen=True)
class YieldSensitivityResult:
    """Base dirty value, fixed accrued interest, and ordered shock outcomes."""

    instrument_id: str
    currency: str
    settlement_date: date
    base_yield: Decimal
    base_dirty_price: Decimal
    accrued_interest: Decimal
    scenarios: tuple[YieldShockScenario, ...]


def _finite_decimal(value: Numeric, name: str) -> Decimal:
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise BondXPricingError(f"{name} must be a finite decimal value") from error
    if not result.is_finite():
        raise BondXPricingError(f"{name} must be finite")
    return result


def analyze_yield_shocks(
    terms: BondTerms,
    base_yield: Numeric,
    yield_shocks: Iterable[Numeric],
    settlement_date: Optional[date] = None,
) -> YieldSensitivityResult:
    """Reprice dirty value for annual-yield shocks expressed as decimals.

    The approximations are local Taylor expansions and can become inaccurate
    for large yield moves. Accrued interest is contractual-date based and is
    therefore held fixed; only discounted future cash flows respond to yield.
    ``price_change`` and its percentage are signed scenario-minus-base values.
    """
    settlement = settlement_date or terms.settlement_date
    base = _finite_decimal(base_yield, "base_yield")
    shocks = tuple(_finite_decimal(shock, "yield_shock") for shock in yield_shocks)
    if not shocks:
        raise BondXPricingError("at least one yield shock is required")

    risk = calculate_bond_risk(terms, base, settlement)
    cashflows = generate_cashflows(terms)
    scenarios = []
    for shock in shocks:
        scenario_yield = base + shock
        if not scenario_yield.is_finite():
            raise BondXPricingError("scenario yield must be finite")
        price = present_value_at_yield(
            terms, cashflows, scenario_yield, settlement
        )
        change = price - risk.dirty_price
        percentage_change = change / risk.dirty_price * Decimal("100")
        duration_change = (
            -risk.dirty_price * risk.modified_duration_years * shock
        )
        duration_convexity_change = risk.dirty_price * (
            -risk.modified_duration_years * shock
            + Decimal("0.5")
            * risk.convexity_years_squared
            * shock
            * shock
        )
        values = (
            price,
            change,
            percentage_change,
            duration_change,
            duration_convexity_change,
        )
        if any(not value.is_finite() for value in values):
            raise BondXPricingError(
                "yield sensitivity produced a non-finite result"
            )
        scenarios.append(
            YieldShockScenario(
                yield_shock=shock,
                scenario_yield=scenario_yield,
                dirty_price=price,
                price_change=change,
                percentage_price_change=percentage_change,
                duration_price_change=duration_change,
                duration_convexity_price_change=duration_convexity_change,
            )
        )

    return YieldSensitivityResult(
        instrument_id=terms.instrument_id,
        currency=terms.currency,
        settlement_date=settlement,
        base_yield=base,
        base_dirty_price=risk.dirty_price,
        accrued_interest=risk.accrued_interest,
        scenarios=tuple(scenarios),
    )
