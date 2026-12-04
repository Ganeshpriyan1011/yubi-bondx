"""Deterministic synthetic market data and term-sheet inputs for examples."""

from datetime import date
from decimal import Decimal

from src.market_data.models import (
    CurveNode,
    CurveQuoteType,
    MarketDataSnapshot,
    YieldCurve,
)
from src.models.bonds import (
    BondTerms,
    BusinessDayConvention,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)


SAMPLE_SNAPSHOT_ID = "sample-inr-v1"
SAMPLE_SNAPSHOT = MarketDataSnapshot(
    snapshot_id=SAMPLE_SNAPSHOT_ID,
    version="1",
    curve=YieldCurve(
        curve_id="synthetic-inr-zero",
        version="1",
        reference_date=date(2024, 1, 1),
        currency="INR",
        quote_type=CurveQuoteType.CONTINUOUS_ZERO_RATE,
        nodes=tuple(
            CurveNode(maturity_date=node_date, value=rate)
            for node_date, rate in (
                (date(2024, 6, 1), Decimal("0.035")),
                (date(2025, 1, 1), Decimal("0.035")),
                (date(2026, 1, 1), Decimal("0.036")),
                (date(2027, 1, 1), Decimal("0.037")),
                (date(2029, 1, 1), Decimal("0.038")),
                (date(2031, 1, 1), Decimal("0.039")),
            )
        ),
    ),
)


def sample_bond_terms(instrument_id: str = "SAMPLE-INR-5Y") -> BondTerms:
    """Return a synthetic, validated bond with dates covered by the sample curve."""
    return BondTerms(
        instrument_id=instrument_id,
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.045"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2029, 1, 1),
        settlement_date=date(2025, 2, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISDA,
        business_day_convention=BusinessDayConvention.FOLLOWING,
        business_calendar="WEEKENDS_ONLY",
        compounding_convention=CompoundingConvention.SEMIANNUAL,
    )


def sample_bond_payload(instrument_id: str = "SAMPLE-INR-5Y") -> dict[str, object]:
    """Return a JSON-ready API request body fragment for the sample bond."""
    terms = sample_bond_terms(instrument_id)
    return {
        "instrument_id": terms.instrument_id,
        "face_value": str(terms.face_value),
        "currency": terms.currency,
        "coupon_rate": str(terms.coupon_rate),
        "coupon_frequency": terms.coupon_frequency.value,
        "issue_date": terms.issue_date.isoformat(),
        "maturity_date": terms.maturity_date.isoformat(),
        "settlement_date": terms.settlement_date.isoformat(),
        "day_count_convention": terms.day_count_convention.value,
        "business_day_convention": terms.business_day_convention.value,
        "business_calendar": terms.business_calendar,
        "compounding_convention": terms.compounding_convention.value,
    }
