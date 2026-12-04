"""Yield-to-maturity solution for regular and irregular contractual cash flows."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, DecimalException, InvalidOperation, localcontext
from enum import Enum
import math
from typing import List, Optional, Tuple

from scipy.optimize import brentq

from src.cashflows.cashflows import (
    CashFlow,
    calculate_accrued_interest,
    generate_cashflows,
)
from src.models.bonds import BondTerms
from src.pricing.yield_math import (
    compounding_periods,
    log_discount_factor_from_solver_variable,
    log_discount_factor_from_yield,
    yield_time_fraction,
)
from src.validation.errors import BondXPricingError, BondXSolverError


class MarketPriceType(str, Enum):
    DIRTY = "dirty"
    CLEAN = "clean"


@dataclass(frozen=True)
class YieldToMaturityResult:
    annual_yield: Decimal
    dirty_price: Decimal
    accrued_interest: Decimal
    clean_price: Decimal
    market_price_type: MarketPriceType
    iterations: int
    log_price_residual: Decimal


def _future_cashflows(
    terms: BondTerms,
    settlement: date,
) -> List[CashFlow]:
    return [
        flow
        for flow in generate_cashflows(terms)
        if flow.payment_date > settlement and flow.total_cash_flow > 0
    ]


def _cashflow_times(
    terms: BondTerms,
    settlement: date,
    cashflows: List[CashFlow],
) -> List[Tuple[float, float, Decimal, Decimal]]:
    timed = []
    for flow in cashflows:
        fraction = yield_time_fraction(terms, settlement, flow.payment_date)
        if fraction < 0:
            raise BondXSolverError("cash-flow time fraction cannot be negative")
        try:
            amount = float(flow.total_cash_flow)
            time = float(fraction)
        except (OverflowError, ValueError) as error:
            raise BondXSolverError(
                "cash-flow amount or time fraction exceeds solver numeric range"
            ) from error
        if not math.isfinite(amount) or amount <= 0 or not math.isfinite(time):
            raise BondXSolverError(
                "cash-flow amount or time fraction is outside solver numeric range"
            )
        timed.append((amount, time, flow.total_cash_flow, fraction))
    if not any(time > 0 for _, time, _, _ in timed):
        raise BondXSolverError(
            "yield is not identifiable when all remaining cash flows have zero time"
        )
    return timed


def _log_present_value(
    solver_variable: float,
    timed_cashflows: List[Tuple[float, float, Decimal, Decimal]],
    periods: Optional[int],
) -> float:
    try:
        log_terms = [
            math.log(amount)
            + log_discount_factor_from_solver_variable(
                solver_variable, time, periods
            )
            for amount, time, _, _ in timed_cashflows
        ]
    except BondXPricingError as error:
        raise BondXSolverError(
            f"yield candidate produced an invalid discount exponent: {error}"
        ) from error
    if any(not math.isfinite(value) for value in log_terms):
        raise BondXSolverError("yield candidate produced a non-finite log present value")
    maximum = max(log_terms)
    return maximum + math.log(
        sum(math.exp(value - maximum) for value in log_terms)
    )


def _repriced_dirty_price(
    terms: BondTerms,
    solved_yield: Decimal,
    timed_cashflows: List[Tuple[float, float, Decimal, Decimal]],
) -> Decimal:
    unit_log_discount = log_discount_factor_from_yield(
        terms,
        solved_yield,
        Decimal("1"),
    )
    total = Decimal("0")
    for _, time, amount, _ in timed_cashflows:
        log_discount = unit_log_discount * time
        if not math.isfinite(log_discount):
            raise BondXSolverError("yield repricing exponent is non-finite")
        try:
            factor = math.exp(log_discount)
        except OverflowError as error:
            raise BondXSolverError(
                "yield repricing discount factor overflowed"
            ) from error
        if not math.isfinite(factor) or factor <= 0:
            raise BondXSolverError(
                "yield repricing discount factor is non-positive or non-finite"
            )
        total += amount * Decimal(str(factor))
    if not total.is_finite() or total <= 0:
        raise BondXSolverError("yield repricing produced a non-positive price")
    return total


def _bracket_root(
    residual,
) -> Tuple[float, float]:
    at_zero_yield = residual(0.0)
    if at_zero_yield == 0:
        return 0.0, 0.0

    if at_zero_yield < 0:
        upper = 0.0
        lower = -0.1
        for _ in range(100):
            if residual(lower) >= 0:
                return lower, upper
            lower *= 2
            if lower < -1e8:
                break
    else:
        lower = 0.0
        upper = 0.1
        for _ in range(100):
            if residual(upper) <= 0:
                return lower, upper
            upper *= 2
            if upper > 1e8:
                break
    raise BondXSolverError("could not bracket a yield")


def yield_to_maturity(
    terms: BondTerms,
    market_price: Decimal,
    market_price_type: MarketPriceType = MarketPriceType.DIRTY,
    settlement_date: Optional[date] = None,
    tolerance: float = 1e-12,
    max_iterations: int = 100,
) -> YieldToMaturityResult:
    """Solve annual nominal/continuous YTM using actual remaining cash-flow dates.

    Time fractions use ``yield_day_count_convention`` when supplied, otherwise
    fall back to ``day_count_convention``. Coupon accrual always continues to
    use ``day_count_convention``. Periodic compounding uses the independent
    ``compounding_convention`` field. A clean market quote is converted to a
    dirty target by adding accrued interest before solving.
    """
    settlement = settlement_date or terms.settlement_date
    if settlement < terms.issue_date or settlement > terms.maturity_date:
        raise BondXSolverError(
            "settlement date must be on or after issue and on or before maturity"
        )
    if not math.isfinite(tolerance) or tolerance <= 0:
        raise BondXSolverError("solver tolerance must be positive and finite")
    if max_iterations < 1:
        raise BondXSolverError("maximum solver iterations must be at least one")

    try:
        market_price_type = MarketPriceType(market_price_type)
    except (TypeError, ValueError) as error:
        raise BondXSolverError(
            f"unsupported market price type: {market_price_type}"
        ) from error

    try:
        quoted_price = Decimal(str(market_price))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise BondXSolverError("market price must be a finite decimal value") from error
    if not quoted_price.is_finite():
        raise BondXSolverError("market price must be finite")

    accrued = calculate_accrued_interest(terms, settlement)
    target_dirty = (
        quoted_price
        if market_price_type == MarketPriceType.DIRTY
        else quoted_price + accrued
    )
    if not target_dirty.is_finite() or target_dirty <= 0:
        raise BondXSolverError(
            "dirty market price must be positive and finite to solve yield"
        )

    future = _future_cashflows(terms, settlement)
    if not future:
        raise BondXSolverError("no future positive cash flows remain after settlement")
    timed = _cashflow_times(terms, settlement, future)
    periods = compounding_periods(terms)
    try:
        target_float = float(target_dirty)
    except (OverflowError, ValueError) as error:
        raise BondXSolverError("market price exceeds solver numeric range") from error
    if not math.isfinite(target_float) or target_float <= 0:
        raise BondXSolverError("market price exceeds solver numeric range")
    target_log = math.log(target_float)

    def residual(candidate: float) -> float:
        return _log_present_value(candidate, timed, periods) - target_log

    lower, upper = _bracket_root(residual)
    if lower == upper:
        root = lower
        iterations = 0
    else:
        try:
            root, solver_info = brentq(
                residual,
                lower,
                upper,
                xtol=tolerance,
                rtol=max(tolerance, 1e-14),
                maxiter=max_iterations,
                full_output=True,
                disp=False,
            )
        except (ValueError, RuntimeError, OverflowError) as error:
            raise BondXSolverError(f"yield solver failed: {error}") from error
        if not solver_info.converged:
            raise BondXSolverError(
                f"yield solver did not converge in {solver_info.iterations} iterations"
            )
        iterations = solver_info.iterations

    if periods is None:
        solved_yield = Decimal(str(root))
    elif root < math.log(1e-8):
        try:
            with localcontext() as context:
                context.prec = max(context.prec, 50)
                periodic_base = Decimal(str(root)).exp()
                solved_yield = Decimal(periods) * (
                    periodic_base - Decimal("1")
                )
        except DecimalException as error:
            raise BondXSolverError(
                "solved yield is too close to the periodic compounding boundary "
                "to represent"
            ) from error
    else:
        try:
            yield_value = periods * math.expm1(root)
        except OverflowError as error:
            raise BondXSolverError(
                "solved yield exceeds the numeric output range"
            ) from error
        solved_yield = Decimal(str(yield_value))

    if not solved_yield.is_finite() or (
        periods is not None and solved_yield <= Decimal(-periods)
    ):
        raise BondXSolverError(
            "solved yield is too close to the periodic compounding boundary "
            "to represent as a finite value"
        )
    try:
        repriced_dirty = _repriced_dirty_price(terms, solved_yield, timed)
        with localcontext() as context:
            context.prec = max(context.prec, 50)
            log_price_residual = (repriced_dirty / target_dirty).ln()
    except (BondXPricingError, DecimalException) as error:
        raise BondXSolverError(
            f"could not validate yield repricing: {error}"
        ) from error

    residual_limit = Decimal(str(max(1e-10, tolerance * 100)))
    if (
        not log_price_residual.is_finite()
        or abs(log_price_residual) > residual_limit
    ):
        raise BondXSolverError(
            "yield repricing residual exceeds tolerance: "
            f"{log_price_residual}"
        )

    return YieldToMaturityResult(
        annual_yield=solved_yield,
        dirty_price=target_dirty,
        accrued_interest=accrued,
        clean_price=target_dirty - accrued,
        market_price_type=market_price_type,
        iterations=iterations,
        log_price_residual=log_price_residual,
    )
