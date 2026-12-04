from datetime import date
from decimal import Decimal

from src.cashflows.cashflows import calculate_accrued_interest, generate_cashflows
from src.models.bonds import (
    BondTerms,
    BusinessDayConvention,
    DayCountConvention,
    Frequency,
)
from src.schedules.coupon_schedule import (
    generate_coupon_dates,
    generate_payment_dates,
)


def irregular_terms():
    return BondTerms(
        instrument_id="SHORT-FIRST",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 15),
        maturity_date=date(2026, 1, 15),
        settlement_date=date(2024, 3, 15),
        first_coupon_date=date(2024, 7, 15),
        day_count_convention=DayCountConvention.ACT_ACT_ISDA,
    )


def test_short_first_coupon_schedule():
    terms = irregular_terms()
    dates = generate_coupon_dates(terms)
    assert dates[0] == date(2024, 7, 15)
    assert dates[-1] == date(2026, 1, 15)
    assert len(dates) == 4


def test_principal_repaid_once_and_only_at_maturity():
    terms = irregular_terms()
    cashflows = generate_cashflows(terms)
    principal_payments = [
        flow for flow in cashflows if flow.principal_repayment != 0
    ]
    assert len(principal_payments) == 1
    assert principal_payments[0].payment_date == date(2026, 1, 15)
    assert sum(flow.principal_repayment for flow in cashflows) == Decimal("1000")


def test_accrued_interest_resets_on_coupon_date():
    terms = irregular_terms()
    assert calculate_accrued_interest(
        terms, date(2024, 7, 15)
    ) == Decimal("0")


def test_accrued_interest_is_positive_between_coupons():
    terms = irregular_terms()
    accrued = calculate_accrued_interest(terms, date(2024, 9, 15))
    assert accrued > 0


def test_long_final_coupon_and_redemption_are_separate():
    terms = BondTerms(
        instrument_id="LONG-FINAL",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 31),
        maturity_date=date(2026, 3, 31),
        settlement_date=date(2024, 2, 1),
        last_coupon_date=date(2026, 1, 31),
        day_count_convention=DayCountConvention.THIRTY_360_US,
    )
    dates = generate_coupon_dates(terms)
    cashflows = generate_cashflows(terms)

    assert dates[-2:] == [date(2026, 1, 31), date(2026, 3, 31)]
    redemption = [flow for flow in cashflows if flow.principal_repayment]
    assert len(redemption) == 1
    assert redemption[0].payment_date == date(2026, 3, 31)
    expected_coupon = (
        Decimal(1000) * Decimal("0.08") * Decimal(60) / Decimal(360)
    )
    assert abs(redemption[0].coupon_amount - expected_coupon) < Decimal("1e-25")


def test_regular_act_360_coupon_uses_contractual_day_count_fraction():
    terms = BondTerms(
        instrument_id="ACT360",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_360,
    )
    first_coupon = generate_cashflows(terms)[0]
    expected = Decimal("1000") * Decimal("0.08") * Decimal(182) / Decimal(360)
    assert first_coupon.accrual_fraction == Decimal(182) / Decimal(360)
    assert abs(first_coupon.coupon_amount - expected) < Decimal("1e-25")


def test_accrued_interest_uses_same_actual_360_fraction_as_coupon():
    terms = BondTerms(
        instrument_id="ACT360-ACCRUED",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_360,
    )
    expected = Decimal("1000") * Decimal("0.08") * Decimal(91) / Decimal(360)
    actual = calculate_accrued_interest(terms, date(2024, 4, 1))
    assert abs(actual - expected) < Decimal("1e-25")


def test_long_first_coupon_uses_full_irregular_day_count():
    terms = BondTerms(
        instrument_id="LONG-FIRST",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 15),
        maturity_date=date(2026, 1, 15),
        settlement_date=date(2024, 1, 15),
        first_coupon_date=date(2024, 10, 15),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    first = generate_cashflows(terms)[0]
    expected_fraction = Decimal(274) / Decimal(365)
    assert first.accrual_start == date(2024, 1, 15)
    assert first.accrual_end == date(2024, 10, 15)
    assert first.accrual_fraction == expected_fraction
    assert abs(
        first.coupon_amount - Decimal(1000) * Decimal("0.08") * expected_fraction
    ) < Decimal("1e-25")


def test_short_first_coupon_uses_actual_stub_length():
    terms = BondTerms(
        instrument_id="SHORT-FIRST-ACTUAL",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 3, 15),
        maturity_date=date(2026, 1, 15),
        settlement_date=date(2024, 3, 15),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    first = generate_cashflows(terms)[0]
    expected_fraction = Decimal(122) / Decimal(365)
    assert first.accrual_start == terms.issue_date
    assert first.accrual_end == date(2024, 7, 15)
    assert first.accrual_fraction == expected_fraction
    assert abs(
        first.coupon_amount - Decimal(1000) * Decimal("0.08") * expected_fraction
    ) < Decimal("1e-25")


def test_short_final_coupon_is_paid_with_maturity_principal():
    terms = BondTerms(
        instrument_id="SHORT-FINAL",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 15),
        maturity_date=date(2025, 12, 15),
        settlement_date=date(2024, 1, 15),
        first_coupon_date=date(2024, 7, 15),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    final = generate_cashflows(terms)[-1]
    expected_fraction = Decimal(153) / Decimal(365)
    assert final.accrual_start == date(2025, 7, 15)
    assert final.accrual_end == terms.maturity_date
    assert final.principal_repayment == Decimal("1000")
    assert abs(
        final.coupon_amount - Decimal(1000) * Decimal("0.08") * expected_fraction
    ) < Decimal("1e-25")


def test_non_eom_schedule_does_not_drift_after_february_clamp():
    terms = BondTerms(
        instrument_id="NO-EOM-DRIFT",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.06"),
        coupon_frequency=Frequency.MONTHLY,
        issue_date=date(2024, 12, 1),
        maturity_date=date(2025, 3, 31),
        settlement_date=date(2024, 12, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        end_of_month=False,
    )
    assert generate_coupon_dates(terms) == [
        date(2024, 12, 31),
        date(2025, 1, 31),
        date(2025, 2, 28),
        date(2025, 3, 31),
    ]


def test_adjusted_payment_does_not_change_contractual_accrual_dates():
    terms = BondTerms(
        instrument_id="WEEKEND-PAYMENT",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2024, 12, 30),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        business_day_convention=BusinessDayConvention.FOLLOWING,
        business_calendar="WEEKENDS_ONLY",
    )
    cashflows = generate_cashflows(terms)
    adjusted = next(flow for flow in cashflows if flow.contractual_payment_date == date(2024, 6, 30))
    assert generate_coupon_dates(terms)[0] == date(2024, 6, 30)
    assert generate_payment_dates(terms)[0] == date(2024, 7, 1)
    assert adjusted.payment_date == date(2024, 7, 1)
    assert adjusted.accrual_end == date(2024, 6, 30)
    assert adjusted.contractual_payment_date == date(2024, 6, 30)


def test_following_adjustment_can_move_maturity_payment_after_maturity_date():
    terms = BondTerms(
        instrument_id="WEEKEND-MATURITY",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0"),
        coupon_frequency=None,
        issue_date=date(2024, 3, 30),
        maturity_date=date(2025, 3, 30),
        settlement_date=date(2024, 3, 30),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        business_day_convention=BusinessDayConvention.FOLLOWING,
        business_calendar="WEEKENDS_ONLY",
    )
    maturity_flow = generate_cashflows(terms)[0]
    assert maturity_flow.contractual_payment_date == date(2025, 3, 30)
    assert maturity_flow.payment_date == date(2025, 3, 31)
    assert maturity_flow.principal_repayment == Decimal("1000")
