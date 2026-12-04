from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import List

from src.conventions.day_count import day_count_fraction
from src.models.bonds import BondTerms
from src.schedules.coupon_schedule import (
    adjust_payment_date,
    generate_coupon_dates,
)
from src.validation.errors import BondXValidationError


@dataclass(frozen=True)
class CashFlow:
    contractual_payment_date: date
    payment_date: date
    accrual_start: date
    accrual_end: date
    accrual_fraction: Decimal
    coupon_amount: Decimal
    principal_repayment: Decimal
    total_cash_flow: Decimal
    currency: str
    coupon_payment: bool


def generate_cashflows(terms: BondTerms) -> List[CashFlow]:
    return _generate_cashflows_from_coupon_dates(
        terms,
        generate_coupon_dates(terms),
    )


def generate_cashflows_and_accrued_interest(
    terms: BondTerms,
    settlement: date,
) -> tuple[List[CashFlow], Decimal]:
    """Generate a schedule once for both cash flows and accrued interest."""
    _validate_settlement(terms, settlement)
    coupon_dates = generate_coupon_dates(terms)
    records = _generate_cashflows_from_coupon_dates(terms, coupon_dates)
    accrued = _accrued_interest_from_coupon_dates(
        terms, settlement, coupon_dates
    )
    return records, accrued


def _generate_cashflows_from_coupon_dates(
    terms: BondTerms,
    coupon_dates: List[date],
) -> List[CashFlow]:
    if terms.coupon_frequency is None:
        coupon_dates = []

    accrual_starts = [terms.issue_date]
    accrual_starts.extend(coupon_dates[:-1])

    records: List[CashFlow] = []
    principal_paid = False

    for index, end in enumerate(coupon_dates):
        start = accrual_starts[index]
        fraction = day_count_fraction(
            start, end, terms.day_count_convention
        )

        coupon_amount = terms.face_value * terms.coupon_rate * fraction

        principal = (
            terms.effective_redemption
            if end == terms.maturity_date
            else Decimal("0")
        )
        if end == terms.maturity_date:
            principal_paid = True

        total = coupon_amount + principal
        records.append(
            CashFlow(
                contractual_payment_date=end,
                payment_date=adjust_payment_date(
                    end,
                    terms.business_day_convention,
                    terms.business_calendar,
                ),
                accrual_start=start,
                accrual_end=end,
                accrual_fraction=fraction,
                coupon_amount=coupon_amount,
                principal_repayment=principal,
                total_cash_flow=total,
                currency=terms.currency,
                coupon_payment=True,
            )
        )

    if terms.coupon_frequency is None:
        records.append(
            CashFlow(
                contractual_payment_date=terms.maturity_date,
                payment_date=adjust_payment_date(
                    terms.maturity_date,
                    terms.business_day_convention,
                    terms.business_calendar,
                ),
                accrual_start=terms.issue_date,
                accrual_end=terms.maturity_date,
                accrual_fraction=day_count_fraction(
                    terms.issue_date,
                    terms.maturity_date,
                    terms.day_count_convention,
                ),
                coupon_amount=Decimal("0"),
                principal_repayment=terms.effective_redemption,
                total_cash_flow=terms.effective_redemption,
                currency=terms.currency,
                coupon_payment=False,
            )
        )
        principal_paid = True

    if not principal_paid:
        records.append(
            CashFlow(
                contractual_payment_date=terms.maturity_date,
                payment_date=adjust_payment_date(
                    terms.maturity_date,
                    terms.business_day_convention,
                    terms.business_calendar,
                ),
                accrual_start=coupon_dates[-1] if coupon_dates else terms.issue_date,
                accrual_end=terms.maturity_date,
                accrual_fraction=day_count_fraction(
                    coupon_dates[-1] if coupon_dates else terms.issue_date,
                    terms.maturity_date,
                    terms.day_count_convention,
                ),
                coupon_amount=Decimal("0"),
                principal_repayment=terms.effective_redemption,
                total_cash_flow=terms.effective_redemption,
                currency=terms.currency,
                coupon_payment=False,
            )
        )

    if sum(record.principal_repayment != 0 for record in records) != 1:
        raise BondXValidationError(
            "principal_repayment",
            "bullet bond principal must be repaid exactly once",
        )
    if any(
        record.contractual_payment_date > terms.maturity_date for record in records
    ):
        raise BondXValidationError(
            "cash_flow_schedule",
            "contractual cash-flow date cannot occur after maturity",
        )
    if len({record.payment_date for record in records}) != len(records):
        raise BondXValidationError(
            "cash_flow_schedule",
            "cash-flow schedule contains duplicate payment dates",
        )
    return sorted(records, key=lambda record: record.payment_date)


def calculate_accrued_interest(
    terms: BondTerms,
    settlement: date,
) -> Decimal:
    _validate_settlement(terms, settlement)
    if terms.coupon_frequency is None:
        return Decimal("0")
    return _accrued_interest_from_coupon_dates(
        terms,
        settlement,
        generate_coupon_dates(terms),
    )


def _accrued_interest_from_coupon_dates(
    terms: BondTerms,
    settlement: date,
    coupon_dates: List[date],
) -> Decimal:
    if terms.coupon_frequency is None:
        return Decimal("0")

    period_starts = [terms.issue_date]
    period_starts.extend(coupon_dates[:-1])
    for start, end in zip(period_starts, coupon_dates):
        if start <= settlement <= end:
            if settlement == end:
                return Decimal("0")
            elapsed = day_count_fraction(
                start, settlement, terms.day_count_convention
            )
            return terms.face_value * terms.coupon_rate * elapsed

    if settlement == terms.maturity_date:
        return Decimal("0")
    raise BondXValidationError(
        "settlement_date",
        "settlement date cannot be placed into a coupon period",
    )


def _validate_settlement(terms: BondTerms, settlement: date) -> None:
    if settlement < terms.issue_date or settlement > terms.maturity_date:
        raise BondXValidationError(
            "settlement_date",
            "settlement date must be on or after issue and on or before maturity",
        )
