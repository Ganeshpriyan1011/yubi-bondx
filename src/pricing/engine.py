"""Settlement-date discounted-cash-flow bond pricing."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from src.cashflows.cashflows import generate_cashflows_and_accrued_interest
from src.market_data.curve import discount_factor
from src.market_data.models import MarketDataSnapshot
from src.models.bonds import BondTerms
from src.validation.errors import BondXMarketDataError, BondXPricingError


@dataclass(frozen=True)
class PriceResult:
    instrument_id: str
    currency: str
    settlement_date: date
    dirty_price: Decimal
    accrued_interest: Decimal
    clean_price: Decimal
    discounted_cash_flow_count: int
    market_data_snapshot_id: str


def price_bond(
    terms: BondTerms,
    market_data: MarketDataSnapshot,
    settlement_date: Optional[date] = None,
) -> PriceResult:
    """Price remaining cash flows at settlement; same-day payments are excluded.

    The curve is referenced to its reference date. Each future payment is
    discounted by DF(payment_date) / DF(settlement_date). Accrued interest is
    calculated over the contractual accrual period using the bond's day-count
    convention. Prices are currency units per instrument, not per 100 face.
    """
    settlement = settlement_date or terms.settlement_date
    if settlement < terms.issue_date or settlement > terms.maturity_date:
        raise BondXPricingError(
            "settlement date must be on or after issue and on or before maturity"
        )
    curve = market_data.curve
    if curve.currency != terms.currency:
        raise BondXMarketDataError(
            "currency",
            f"bond currency {terms.currency} does not match curve currency {curve.currency}",
        )

    cashflows, accrued = generate_cashflows_and_accrued_interest(
        terms, settlement
    )
    remaining = [
        flow for flow in cashflows if flow.payment_date > settlement
    ]
    if any(flow.currency != terms.currency for flow in remaining):
        raise BondXPricingError("cash-flow currency does not match bond currency")

    settlement_df = discount_factor(curve, settlement)
    if not settlement_df.is_finite() or settlement_df <= 0:
        raise BondXMarketDataError(
            "discount_factor", "settlement discount factor must be positive and finite"
        )
    dirty = Decimal("0")
    if remaining:
        for flow in remaining:
            payment_df = discount_factor(curve, flow.payment_date)
            ratio = payment_df / settlement_df
            if not ratio.is_finite() or ratio <= 0:
                raise BondXMarketDataError(
                    "discount_factor",
                    "settlement-relative discount factor must be positive and finite",
                    flow.payment_date,
                )
            dirty += flow.total_cash_flow * ratio

    if not dirty.is_finite():
        raise BondXPricingError("pricing produced a non-finite dirty price")
    clean = dirty - accrued
    if not clean.is_finite():
        raise BondXPricingError("pricing produced a non-finite clean price")

    return PriceResult(
        instrument_id=terms.instrument_id,
        currency=terms.currency,
        settlement_date=settlement,
        dirty_price=dirty,
        accrued_interest=accrued,
        clean_price=clean,
        discounted_cash_flow_count=len(remaining),
        market_data_snapshot_id=market_data.snapshot_id,
    )
