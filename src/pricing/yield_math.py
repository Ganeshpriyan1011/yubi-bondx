"""Shared yield time, discount-factor, and cash-flow valuation conventions."""

from datetime import date
from decimal import Decimal, DecimalException, localcontext
import math
from typing import Iterable, Optional

from src.cashflows.cashflows import CashFlow
from src.conventions.day_count import day_count_fraction
from src.models.bonds import BondTerms, CompoundingConvention
from src.validation.errors import BondXPricingError


def compounding_periods(terms: BondTerms) -> Optional[int]:
    if terms.compounding_convention == CompoundingConvention.CONTINUOUS:
        return None
    return {
        CompoundingConvention.ANNUAL: 1,
        CompoundingConvention.SEMIANNUAL: 2,
        CompoundingConvention.QUARTERLY: 4,
        CompoundingConvention.MONTHLY: 12,
    }[terms.compounding_convention]


def yield_time_fraction(
    terms: BondTerms,
    settlement: date,
    payment_date: date,
) -> Decimal:
    if payment_date < settlement:
        raise BondXPricingError("payment date cannot precede settlement")
    return day_count_fraction(
        settlement,
        payment_date,
        terms.effective_yield_day_count_convention,
    )


def log_discount_factor_from_solver_variable(
    solver_variable: float,
    time_fraction: float,
    periods: Optional[int],
) -> float:
    """Log DF for the solver variable: yield for continuous, log(1+y/m) otherwise."""
    if not math.isfinite(solver_variable):
        raise BondXPricingError("yield solver candidate must be finite")
    if not math.isfinite(time_fraction) or time_fraction < 0:
        raise BondXPricingError("yield time fraction must be finite and non-negative")
    if periods is None:
        result = -solver_variable * time_fraction
    else:
        result = -periods * time_fraction * solver_variable
    if not math.isfinite(result):
        raise BondXPricingError("yield discount exponent is non-finite")
    return result


def log_discount_factor_from_yield(
    terms: BondTerms,
    annual_yield: Decimal,
    time_fraction: Decimal,
) -> float:
    try:
        yield_value = float(annual_yield)
        time_value = float(time_fraction)
    except (OverflowError, ValueError) as error:
        raise BondXPricingError(
            "yield or time fraction exceeds numeric range"
        ) from error
    if not math.isfinite(yield_value) or not math.isfinite(time_value):
        raise BondXPricingError("yield and time fraction must be finite")
    if time_value < 0:
        raise BondXPricingError("yield time fraction cannot be negative")

    periods = compounding_periods(terms)
    if periods is None:
        return log_discount_factor_from_solver_variable(
            yield_value, time_value, None
        )

    lower_bound = Decimal(-periods)
    if annual_yield <= lower_bound:
        raise BondXPricingError(
            f"yield must be greater than {-periods} for {periods}-period compounding"
        )
    if annual_yield <= lower_bound + Decimal("1e-8"):
        try:
            with localcontext() as context:
                context.prec = max(
                    context.prec,
                    len(annual_yield.as_tuple().digits) + 20,
                )
                periodic_base = (
                    Decimal(periods) + annual_yield
                ) / Decimal(periods)
                log_base = periodic_base.ln()
                log_discount = (
                    -Decimal(periods) * time_fraction * log_base
                )
            result = float(log_discount)
        except (DecimalException, OverflowError, ValueError) as error:
            raise BondXPricingError(
                "yield discount exponent exceeds numeric range"
            ) from error
        if not math.isfinite(result):
            raise BondXPricingError("yield discount exponent is non-finite")
        return result

    periodic_yield = yield_value / periods
    if periodic_yield <= -1:
        raise BondXPricingError(
            f"yield must be greater than {-periods} for {periods}-period compounding"
        )
    log_base = math.log1p(periodic_yield)
    solver_variable = log_base
    return log_discount_factor_from_solver_variable(
        solver_variable, time_value, periods
    )


def discount_factor_from_yield(
    terms: BondTerms,
    annual_yield: Decimal,
    time_fraction: Decimal,
) -> Decimal:
    log_discount = log_discount_factor_from_yield(
        terms, annual_yield, time_fraction
    )
    try:
        factor = math.exp(log_discount)
    except OverflowError as error:
        raise BondXPricingError(
            "yield produced an overflowing discount factor"
        ) from error
    if not math.isfinite(factor) or factor <= 0:
        raise BondXPricingError(
            "yield produced a non-positive or non-finite discount factor"
        )
    return Decimal(str(factor))


def present_value_at_yield(
    terms: BondTerms,
    cashflows: Iterable[CashFlow],
    annual_yield: Decimal,
    settlement: date,
) -> Decimal:
    total = Decimal("0")
    for flow in cashflows:
        if flow.payment_date <= settlement:
            continue
        time_fraction = yield_time_fraction(terms, settlement, flow.payment_date)
        factor = discount_factor_from_yield(
            terms, annual_yield, time_fraction
        )
        total += flow.total_cash_flow * factor
    if not total.is_finite():
        raise BondXPricingError("yield valuation produced a non-finite price")
    return total
