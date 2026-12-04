import calendar
from datetime import date, timedelta
from typing import List

from src.models.bonds import (
    BondTerms,
    BusinessDayConvention,
    Frequency,
)
from src.validation.errors import BondXValidationError


def months_for(frequency: Frequency) -> int:
    return {
        Frequency.ANNUAL: 12,
        Frequency.SEMIANNUAL: 6,
        Frequency.QUARTERLY: 3,
        Frequency.MONTHLY: 1,
    }[frequency]


def add_months(value: date, months: int, preserve_end_of_month: bool = True) -> date:
    absolute_month = value.year * 12 + value.month - 1 + months
    year, month_zero = divmod(absolute_month, 12)
    month = month_zero + 1
    end_of_month = value.day == calendar.monthrange(value.year, value.month)[1]
    day = calendar.monthrange(year, month)[1] if preserve_end_of_month and end_of_month else min(
        value.day, calendar.monthrange(year, month)[1]
    )
    return date(year, month, day)


def is_weekends_only_business_day(value: date) -> bool:
    return value.weekday() < 5


def adjust_payment_date(
    value: date,
    convention: BusinessDayConvention,
    calendar_name: str,
) -> date:
    if convention == BusinessDayConvention.UNADJUSTED:
        return value
    calendar_name = calendar_name.upper()
    if calendar_name == "NONE":
        raise BondXValidationError(
            "business_calendar",
            "a payment adjustment was requested but no business calendar was defined",
        )

    if calendar_name == "WEEKENDS_ONLY":
        is_business_day = is_weekends_only_business_day
    else:
        raise BondXValidationError(
            "business_calendar",
            f"unsupported business calendar: {calendar_name}",
        )

    if is_business_day(value):
        return value

    if convention == BusinessDayConvention.PRECEDING:
        adjusted = value
        while not is_business_day(adjusted):
            adjusted -= timedelta(days=1)
        return adjusted

    following = value
    while not is_business_day(following):
        following += timedelta(days=1)

    if convention == BusinessDayConvention.FOLLOWING:
        return following
    if convention == BusinessDayConvention.MODIFIED_FOLLOWING:
        if following.month != value.month:
            preceding = value
            while not is_business_day(preceding):
                preceding -= timedelta(days=1)
            return preceding
        return following
    raise BondXValidationError(
        "business_day_convention",
        f"unsupported business-day convention: {convention}",
    )


def generate_coupon_dates(terms: BondTerms) -> List[date]:
    if terms.coupon_frequency is None:
        return []

    month_step = months_for(terms.coupon_frequency)
    maturity = terms.maturity_date

    if terms.first_coupon_date is not None:
        unadjusted = [terms.first_coupon_date]
        step = 1
        while unadjusted[-1] < maturity:
            next_date = add_months(
                terms.first_coupon_date,
                month_step * step,
                preserve_end_of_month=terms.end_of_month,
            )
            if next_date <= unadjusted[-1]:
                raise BondXValidationError(
                    "coupon_frequency", "coupon date generation did not advance"
                )
            if next_date >= maturity:
                if maturity not in unadjusted:
                    unadjusted.append(maturity)
                break
            unadjusted.append(next_date)
            step += 1
    else:
        unadjusted = [maturity]
        step = 1
        while True:
            previous = add_months(
                maturity,
                -month_step * step,
                preserve_end_of_month=terms.end_of_month,
            )
            if previous <= terms.issue_date:
                break
            unadjusted.append(previous)
            step += 1
        unadjusted.reverse()

    if terms.last_coupon_date is not None:
        unadjusted = [
            coupon for coupon in unadjusted if coupon <= terms.last_coupon_date
        ]
        if unadjusted[-1:] != [terms.last_coupon_date]:
            unadjusted.append(terms.last_coupon_date)
    if maturity not in unadjusted:
        unadjusted.append(maturity)
    unadjusted = sorted(set(unadjusted))

    if any(coupon <= terms.issue_date for coupon in unadjusted):
        raise BondXValidationError(
            "coupon_schedule",
            "coupon schedule contains a payment at or before issue",
        )
    if any(coupon > maturity for coupon in unadjusted):
        raise BondXValidationError(
            "coupon_schedule", "coupon schedule contains a payment after maturity"
        )
    return unadjusted


def generate_payment_dates(terms: BondTerms) -> List[date]:
    return [
        adjust_payment_date(
            coupon,
            terms.business_day_convention,
            terms.business_calendar,
        )
        for coupon in generate_coupon_dates(terms)
    ]
