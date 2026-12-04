"""Exact day-count conventions for the financial foundation.

Actual/Actual ISDA:
    D(start, end) =
        normal_days / 365 + leap_days / 366.
    The interval is half-open [start, end); leap days are assigned to their
    calendar year. Reversed intervals are rejected; zero-length intervals are zero.

Actual/360:
    D(start, end) = calendar_days(start, end) / 360.

Actual/365 Fixed:
    D(start, end) = calendar_days(start, end) / 365.

30/360 US:
    adjusted start and end day values follow US/NASD month-end rules.
    D = (360 * (Y2-Y1) + 30 * (M2-M1) + (D2-D1)) / 360.
    If D1 is the final day of February, set D1 = 30.
    If both D1 and D2 are the final day of February, set D2 = 30.
    If D1 is 31, set D1 = 30.
    If D2 is 31 and the adjusted D1 is 30, set D2 = 30.
    Otherwise, a D2 of 31 remains 31.

The implementation does not silently replace unsupported variants. 30/360 US
is distinct from 30E/360; Actual/Actual ISDA is distinct from ISMA.
"""

from datetime import date
from decimal import Decimal

from src.models.bonds import DayCountConvention
from src.validation.errors import BondXValidationError


def validate_interval(start: date, end: date) -> None:
    if start > end:
        raise BondXValidationError(
            "date_interval", "date interval cannot be reversed"
        )


def calendar_days(start: date, end: date) -> int:
    validate_interval(start, end)
    return (end - start).days


def is_last_day_of_month(value: date) -> bool:
    import calendar

    return value.day == calendar.monthrange(value.year, value.month)[1]


def leap_days(start: date, end: date) -> int:
    count = 0
    for year in range(start.year, end.year + 1):
        period_start = max(start, date(year, 1, 1))
        period_end = min(end, date(year + 1, 1, 1))
        if period_start >= period_end:
            continue
        if (year % 4 == 0 and year % 100 != 0) or year % 400 == 0:
            count += (period_end - period_start).days
    return count


def actual_actual_isda(start: date, end: date) -> Decimal:
    validate_interval(start, end)
    if start == end:
        return Decimal("0")
    normal_days = 0
    leap_days_count = 0
    cursor = start
    while cursor < end:
        year_end = date(cursor.year + 1, 1, 1)
        segment_end = min(end, year_end)
        segment_days = (segment_end - cursor).days
        if (cursor.year % 4 == 0 and cursor.year % 100 != 0) or (
            cursor.year % 400 == 0
        ):
            leap_days_count += segment_days
        else:
            normal_days += segment_days
        cursor = segment_end
    return Decimal(normal_days) / Decimal(365) + Decimal(leap_days_count) / Decimal(366)


def thirty_360_us(start: date, end: date) -> Decimal:
    validate_interval(start, end)
    d1 = start.day
    d2 = end.day

    february_end_1 = start.month == 2 and is_last_day_of_month(start)
    february_end_2 = end.month == 2 and is_last_day_of_month(end)

    if february_end_1:
        d1 = 30
    if february_end_1 and february_end_2:
        d2 = 30
    if d1 == 31:
        d1 = 30
    if d2 == 31 and d1 >= 30:
        d2 = 30

    numerator = (
        360 * (end.year - start.year)
        + 30 * (end.month - start.month)
        + d2
        - d1
    )
    return Decimal(numerator) / Decimal(360)


def day_count_fraction(
    start: date,
    end: date,
    convention: DayCountConvention,
) -> Decimal:
    validate_interval(start, end)
    if convention == DayCountConvention.ACT_ACT_ISDA:
        return actual_actual_isda(start, end)
    if convention == DayCountConvention.ACT_360:
        return Decimal(calendar_days(start, end)) / Decimal(360)
    if convention == DayCountConvention.ACT_365_FIXED:
        return Decimal(calendar_days(start, end)) / Decimal(365)
    if convention == DayCountConvention.THIRTY_360_US:
        return thirty_360_us(start, end)
    raise BondXValidationError(
        "day_count_convention", f"unsupported convention: {convention}"
    )
