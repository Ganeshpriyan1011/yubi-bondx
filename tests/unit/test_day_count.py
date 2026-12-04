from datetime import date
from decimal import Decimal
import pytest

from src.conventions.day_count import day_count_fraction
from src.models.bonds import DayCountConvention
from src.validation.errors import BondXValidationError


def test_actual_360_known_example():
    result = day_count_fraction(
        date(2024, 1, 1),
        date(2024, 7, 1),
        DayCountConvention.ACT_360,
    )
    assert abs(result - Decimal(182) / Decimal(360)) < Decimal("1e-12")


def test_actual_365_fixed_known_example():
    result = day_count_fraction(
        date(2023, 1, 1),
        date(2024, 1, 1),
        DayCountConvention.ACT_365_FIXED,
    )
    assert result == Decimal(365) / Decimal(365)


def test_actual_actual_isda_leap_year_full_year():
    result = day_count_fraction(
        date(2020, 1, 1),
        date(2021, 1, 1),
        DayCountConvention.ACT_ACT_ISDA,
    )
    assert result == Decimal("1")


def test_actual_actual_isda_across_leap_boundary():
    result = day_count_fraction(
        date(2020, 12, 31),
        date(2021, 1, 1),
        DayCountConvention.ACT_ACT_ISDA,
    )
    assert result == Decimal(1) / Decimal(366)


def test_actual_actual_isda_splits_interval_at_year_boundary():
    result = day_count_fraction(
        date(2019, 7, 1),
        date(2020, 7, 1),
        DayCountConvention.ACT_ACT_ISDA,
    )
    expected = Decimal(184) / Decimal(365) + Decimal(182) / Decimal(366)
    assert abs(result - expected) < Decimal("1e-27")


def test_actual_365_fixed_includes_leap_day_in_numerator():
    result = day_count_fraction(
        date(2024, 1, 1),
        date(2024, 7, 1),
        DayCountConvention.ACT_365_FIXED,
    )
    assert abs(result - Decimal(182) / Decimal(365)) < Decimal("1e-27")


def test_thirty_360_us_regular_interval():
    result = day_count_fraction(
        date(2024, 1, 31),
        date(2024, 7, 31),
        DayCountConvention.THIRTY_360_US,
    )
    assert result == Decimal("0.5")


def test_thirty_360_us_february_month_end():
    result = day_count_fraction(
        date(2024, 2, 29),
        date(2024, 8, 31),
        DayCountConvention.THIRTY_360_US,
    )
    assert result == Decimal("0.5")


def test_thirty_360_us_keeps_end_31_when_start_day_is_below_30():
    result = day_count_fraction(
        date(2024, 1, 15),
        date(2024, 1, 31),
        DayCountConvention.THIRTY_360_US,
    )
    assert result == Decimal(16) / Decimal(360)


def test_thirty_360_us_adjusts_end_31_only_when_start_day_is_30_or_31():
    result = day_count_fraction(
        date(2024, 8, 29),
        date(2024, 8, 31),
        DayCountConvention.THIRTY_360_US,
    )
    assert result == Decimal(2) / Decimal(360)


def test_thirty_360_us_february_end_adjustment_requires_both_february_ends():
    result = day_count_fraction(
        date(2024, 1, 30),
        date(2024, 2, 29),
        DayCountConvention.THIRTY_360_US,
    )
    assert result == Decimal(29) / Decimal(360)


def test_reversed_date_interval_is_rejected():
    with pytest.raises(BondXValidationError):
        day_count_fraction(
            date(2025, 1, 1),
            date(2024, 1, 1),
            DayCountConvention.ACT_365_FIXED,
        )
