from datetime import date
from decimal import Decimal
import pytest

from src.cashflows.cashflows import calculate_accrued_interest, generate_cashflows
from src.models.bonds import (
    BondTerms,
    DayCountConvention,
    Frequency,
)
from src.validation.errors import BondXValidationError


def test_zero_coupon_principal_and_schedule():
    terms = BondTerms(
        instrument_id="ZERO",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0"),
        coupon_frequency=None,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2026, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    flows = generate_cashflows(terms)
    assert len(flows) == 1
    assert flows[0].coupon_amount == Decimal("0")
    assert flows[0].principal_repayment == Decimal("1000")


def test_no_cash_flow_after_maturity():
    terms = BondTerms(
        instrument_id="BOND",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.06"),
        coupon_frequency=Frequency.QUARTERLY,
        issue_date=date(2024, 2, 29),
        maturity_date=date(2025, 2, 28),
        settlement_date=date(2024, 2, 29),
        day_count_convention=DayCountConvention.ACT_ACT_ISDA,
    )
    flows = generate_cashflows(terms)
    assert all(flow.payment_date <= terms.maturity_date for flow in flows)


def test_accrued_interest_is_zero_on_maturity():
    terms = BondTerms(
        instrument_id="MATURITY-SETTLEMENT",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.06"),
        coupon_frequency=Frequency.ANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2025, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    assert calculate_accrued_interest(terms, terms.maturity_date) == Decimal("0")


def test_accrued_interest_rejects_settlement_outside_contract_dates():
    terms = BondTerms(
        instrument_id="SETTLEMENT-RANGE",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.06"),
        coupon_frequency=Frequency.ANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    with pytest.raises(BondXValidationError):
        calculate_accrued_interest(terms, date(2025, 1, 2))
