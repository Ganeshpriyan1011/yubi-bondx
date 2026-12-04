from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.models.bonds import (
    BondTerms,
    DayCountConvention,
    Frequency,
)
from src.validation.errors import BondXValidationError


def sample_terms(**overrides):
    values = {
        "instrument_id": "BOND-1",
        "face_value": Decimal("1000"),
        "currency": "INR",
        "coupon_rate": Decimal("0.08"),
        "coupon_frequency": Frequency.SEMIANNUAL,
        "issue_date": date(2024, 1, 1),
        "maturity_date": date(2026, 1, 1),
        "settlement_date": date(2024, 1, 1),
        "day_count_convention": DayCountConvention.ACT_ACT_ISDA,
    }
    values.update(overrides)
    return BondTerms(**values)


def test_valid_bond_terms():
    terms = sample_terms()
    assert terms.face_value == Decimal("1000")
    assert terms.effective_redemption == Decimal("1000")


def test_maturity_must_follow_issue():
    with pytest.raises(ValidationError):
        sample_terms(issue_date=date(2026, 1, 2))


def test_negative_coupon_rejected_by_pydantic():
    with pytest.raises(ValidationError):
        sample_terms(coupon_rate=Decimal("-0.01"))


def test_settlement_after_maturity_rejected():
    with pytest.raises(ValidationError):
        sample_terms(settlement_date=date(2027, 1, 1))


def test_adjusted_payments_require_a_named_supported_calendar():
    with pytest.raises(ValidationError):
        sample_terms(
            business_day_convention="following",
            business_calendar="TARGET",
        )


def test_zero_redemption_is_rejected():
    with pytest.raises(ValidationError):
        sample_terms(redemption_value=Decimal("0"))
