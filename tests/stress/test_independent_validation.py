"""Independent-oracle checks for dates, curves, cash flows, price, YTM, and risk."""

import calendar
from datetime import date
from decimal import Decimal
from fractions import Fraction
import math

import pytest

from src.analytics.bond_risk import calculate_bond_risk
from src.cashflows.cashflows import (
    calculate_accrued_interest,
    generate_cashflows,
)
from src.conventions.day_count import day_count_fraction
from src.market_data.curve import discount_factor
from src.market_data.models import (
    CurveNode,
    CurveQuoteType,
    MarketDataSnapshot,
    YieldCurve,
)
from src.models.bonds import (
    BondTerms,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)
from src.pricing.batch import price_bonds_batch
from src.pricing.engine import price_bond
from src.pricing.yield_solver import yield_to_maturity
from src.schedules.coupon_schedule import generate_coupon_dates
from tests.performance.workloads import synthetic_portfolio, synthetic_snapshot


def _independent_fraction(
    start: date,
    end: date,
    convention: DayCountConvention,
) -> Fraction:
    if convention == DayCountConvention.ACT_360:
        return Fraction((end - start).days, 360)
    if convention == DayCountConvention.ACT_365_FIXED:
        return Fraction((end - start).days, 365)
    if convention == DayCountConvention.ACT_ACT_ISDA:
        total = Fraction(0)
        cursor = start
        while cursor < end:
            year_end = date(cursor.year + 1, 1, 1)
            segment_end = min(end, year_end)
            denominator = 366 if calendar.isleap(cursor.year) else 365
            total += Fraction((segment_end - cursor).days, denominator)
            cursor = segment_end
        return total
    if convention == DayCountConvention.THIRTY_360_US:
        first_day = start.day
        second_day = end.day
        first_is_february_end = (
            start.month == 2
            and start.day == calendar.monthrange(start.year, start.month)[1]
        )
        second_is_february_end = (
            end.month == 2
            and end.day == calendar.monthrange(end.year, end.month)[1]
        )
        if first_is_february_end:
            first_day = 30
        if first_is_february_end and second_is_february_end:
            second_day = 30
        if first_day == 31:
            first_day = 30
        if second_day == 31 and first_day >= 30:
            second_day = 30
        numerator = (
            360 * (end.year - start.year)
            + 30 * (end.month - start.month)
            + second_day
            - first_day
        )
        return Fraction(numerator, 360)
    raise AssertionError(f"unhandled convention: {convention}")


@pytest.mark.parametrize(
    "start,end,convention",
    [
        (
            date(2019, 7, 1),
            date(2021, 7, 1),
            DayCountConvention.ACT_ACT_ISDA,
        ),
        (
            date(2020, 2, 28),
            date(2020, 3, 1),
            DayCountConvention.ACT_ACT_ISDA,
        ),
        (
            date(2024, 1, 1),
            date(2024, 7, 1),
            DayCountConvention.ACT_360,
        ),
        (
            date(2024, 1, 1),
            date(2025, 1, 1),
            DayCountConvention.ACT_365_FIXED,
        ),
        (
            date(2024, 2, 29),
            date(2024, 8, 31),
            DayCountConvention.THIRTY_360_US,
        ),
        (
            date(2024, 1, 15),
            date(2024, 1, 31),
            DayCountConvention.THIRTY_360_US,
        ),
    ],
)
def test_day_count_matches_independent_calendar_reference(start, end, convention):
    expected = _independent_fraction(start, end, convention)
    actual = day_count_fraction(start, end, convention)
    tolerance = Decimal("1e-26")

    assert abs(actual - Decimal(expected.numerator) / Decimal(expected.denominator)) < tolerance


@pytest.mark.parametrize(
    "maturity,first_coupon,last_coupon,expected_first_end,expected_first_days,expected_final_start,expected_final_days",
    [
        (
            date(2026, 1, 15),
            date(2024, 4, 15),
            None,
            date(2024, 4, 15),
            91,
            date(2025, 10, 15),
            92,
        ),
        (
            date(2026, 1, 15),
            date(2024, 10, 15),
            None,
            date(2024, 10, 15),
            274,
            date(2025, 10, 15),
            92,
        ),
        (
            date(2025, 9, 15),
            date(2024, 4, 15),
            None,
            date(2024, 4, 15),
            91,
            date(2025, 4, 15),
            153,
        ),
        (
            date(2025, 10, 15),
            None,
            date(2025, 1, 15),
            date(2024, 4, 15),
            91,
            date(2025, 1, 15),
            273,
        ),
    ],
)
def test_irregular_stub_schedules_match_explicit_date_references(
    maturity,
    first_coupon,
    last_coupon,
    expected_first_end,
    expected_first_days,
    expected_final_start,
    expected_final_days,
):
    terms = BondTerms(
        instrument_id=f"STUB-{maturity.isoformat()}",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.06"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 15),
        maturity_date=maturity,
        settlement_date=date(2024, 1, 15),
        first_coupon_date=first_coupon,
        last_coupon_date=last_coupon,
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    )
    schedule = generate_coupon_dates(terms)
    flows = generate_cashflows(terms)
    first = next(flow for flow in flows if flow.accrual_end == expected_first_end)
    final = next(flow for flow in flows if flow.contractual_payment_date == maturity)

    assert schedule[0] == expected_first_end
    assert (first.accrual_end - first.accrual_start).days == expected_first_days
    assert (final.accrual_end - final.accrual_start).days == expected_final_days
    assert final.accrual_start == expected_final_start
    assert sum(flow.principal_repayment != 0 for flow in flows) == 1
    assert final.principal_repayment == terms.effective_redemption


def test_eom_schedule_and_leap_day_maturity_are_explicit():
    terms = BondTerms(
        instrument_id="EOM-LEAP",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.04"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 2, 29),
        maturity_date=date(2028, 2, 29),
        settlement_date=date(2024, 2, 29),
        day_count_convention=DayCountConvention.ACT_ACT_ISDA,
        end_of_month=True,
    )
    schedule = generate_coupon_dates(terms)

    assert schedule[0] == date(2024, 8, 31)
    assert date(2025, 2, 28) in schedule
    assert schedule[-1] == date(2028, 2, 29)


@pytest.mark.parametrize(
    "quote_type,nodes,queries",
    [
        (
            CurveQuoteType.DISCOUNT_FACTOR,
            (
                (date(2025, 1, 1), Decimal("0.97")),
                (date(2025, 5, 1), Decimal("0.95")),
                (date(2026, 1, 1), Decimal("0.90")),
            ),
            (date(2025, 2, 10), date(2025, 9, 1)),
        ),
        (
            CurveQuoteType.CONTINUOUS_ZERO_RATE,
            (
                (date(2025, 1, 1), Decimal("0.04")),
                (date(2025, 5, 1), Decimal("0.03")),
                (date(2026, 1, 1), Decimal("0.02")),
            ),
            (date(2025, 2, 10), date(2025, 9, 1)),
        ),
    ],
)
def test_nonuniform_curve_interpolation_matches_direct_reference(
    quote_type,
    nodes,
    queries,
):
    reference = date(2024, 1, 1)
    curve = YieldCurve(
        curve_id="INDEPENDENT-CURVE",
        version="v1",
        reference_date=reference,
        currency="INR",
        quote_type=quote_type,
        nodes=tuple(
            CurveNode(maturity_date=node_date, value=value)
            for node_date, value in nodes
        ),
    )

    for query in queries:
        right_index = next(
            index for index, (node_date, _) in enumerate(nodes)
            if node_date >= query
        )
        left_date, left_value = nodes[right_index - 1]
        right_date, right_value = nodes[right_index]
        weight = Fraction((query - left_date).days, (right_date - left_date).days)
        expected_quote = Decimal(left_value) + (
            Decimal(right_value) - Decimal(left_value)
        ) * Decimal(weight.numerator) / Decimal(weight.denominator)
        if quote_type == CurveQuoteType.DISCOUNT_FACTOR:
            expected = expected_quote
        else:
            time = Decimal((query - reference).days) / Decimal(365)
            expected = Decimal(
                str(math.exp(-float(expected_quote * time)))
            )
        assert abs(discount_factor(curve, query) - expected) < Decimal("1e-15")


def test_irregular_price_ytm_and_risk_match_independent_repricing():
    terms = BondTerms(
        instrument_id="INDEPENDENT-IRREGULAR",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.067"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 15),
        maturity_date=date(2026, 3, 15),
        settlement_date=date(2024, 4, 15),
        first_coupon_date=date(2024, 5, 15),
        last_coupon_date=date(2025, 9, 15),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        yield_day_count_convention=DayCountConvention.ACT_360,
        compounding_convention=CompoundingConvention.SEMIANNUAL,
    )
    flows = [
        flow
        for flow in generate_cashflows(terms)
        if flow.payment_date > terms.settlement_date
    ]
    market_yield = 0.043
    periods = 2
    curve_rate = Decimal("0.035")
    reference_date = date(2024, 1, 1)
    node_dates = sorted(
        {terms.settlement_date, *(flow.payment_date for flow in flows)}
    )
    market_data = MarketDataSnapshot(
        snapshot_id="independent-flat-curve",
        version="v1",
        curve=YieldCurve(
            curve_id="independent-flat-zero",
            version="v1",
            reference_date=reference_date,
            currency="INR",
            quote_type=CurveQuoteType.CONTINUOUS_ZERO_RATE,
            nodes=tuple(
                CurveNode(maturity_date=node_date, value=curve_rate)
                for node_date in node_dates
            ),
        ),
    )
    curve_price = price_bond(terms, market_data)
    curve_settlement_time = (
        terms.settlement_date - reference_date
    ).days / 365
    independent_curve_price = sum(
        float(flow.total_cash_flow)
        * math.exp(
            -float(curve_rate)
            * (
                (flow.payment_date - reference_date).days / 365
                - curve_settlement_time
            )
        )
        for flow in flows
    )

    def independent_pv(
        annual_yield: float,
    ) -> tuple[float, list[tuple[float, float]]]:
        terms_and_pvs = []
        for flow in flows:
            time = (flow.payment_date - terms.settlement_date).days / 360
            pv = float(flow.total_cash_flow) / (
                1 + annual_yield / periods
            ) ** (periods * time)
            terms_and_pvs.append((pv, time))
        return sum(pv for pv, _ in terms_and_pvs), terms_and_pvs

    independent_price, weighted_values = independent_pv(market_yield)
    market_quote = Decimal(str(independent_price))
    solved = yield_to_maturity(terms, market_quote)
    risk = calculate_bond_risk(terms, solved.annual_yield)
    actual_yield = float(solved.annual_yield)
    reconstructed_price, actual_values = independent_pv(actual_yield)
    macaulay = sum(pv * time for pv, time in weighted_values) / independent_price
    modified = macaulay / (1 + market_yield / periods)
    convexity = sum(
        pv * (time * time + time / periods)
        for pv, time in weighted_values
    ) / independent_price / (1 + market_yield / periods) ** 2
    dv01 = independent_price * modified * 0.0001

    assert math.isclose(
        float(curve_price.dirty_price),
        independent_curve_price,
        rel_tol=1e-12,
    )
    assert curve_price.dirty_price == (
        curve_price.clean_price + curve_price.accrued_interest
    )
    assert math.isclose(actual_yield, market_yield, rel_tol=0, abs_tol=1e-10)
    assert math.isclose(reconstructed_price, independent_price, rel_tol=1e-11)
    assert math.isclose(float(solved.dirty_price), independent_price, rel_tol=1e-15)
    assert math.isclose(float(risk.dirty_price), independent_price, rel_tol=1e-10)
    assert math.isclose(
        float(risk.macaulay_duration_years), macaulay, rel_tol=1e-10
    )
    assert math.isclose(
        float(risk.modified_duration_years), modified, rel_tol=1e-10
    )
    assert math.isclose(
        float(risk.convexity_years_squared), convexity, rel_tol=1e-10
    )
    assert math.isclose(float(risk.dv01), dv01, rel_tol=1e-10)
    assert len(actual_values) == len(weighted_values) == len(flows)


@pytest.mark.parametrize(
    "settlement,expected_future_first,expected_accrued_days",
    [
        (date(2024, 6, 29), True, 180),
        (date(2024, 6, 30), True, 0),
        (date(2024, 7, 1), False, 1),
    ],
)
def test_settlement_immediately_around_weekend_coupon_payment(
    settlement,
    expected_future_first,
    expected_accrued_days,
):
    terms = BondTerms(
        instrument_id=f"SETTLEMENT-BOUNDARY-{settlement.isoformat()}",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.05"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2024, 12, 30),
        settlement_date=settlement,
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        business_day_convention="following",
        business_calendar="WEEKENDS_ONLY",
    )
    flows = generate_cashflows(terms)
    first = next(
        flow
        for flow in flows
        if flow.contractual_payment_date == date(2024, 6, 30)
    )
    expected_accrued = (
        Decimal("1000") * Decimal("0.05") * Decimal(expected_accrued_days) / Decimal(365)
    )
    assert (first.payment_date > settlement) is expected_future_first
    assert calculate_accrued_interest(terms, settlement) == expected_accrued


def test_par_coupon_bond_matches_independent_two_period_value():
    terms = BondTerms(
        instrument_id="PAR-REFERENCE",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.05"),
        coupon_frequency=Frequency.ANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2026, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.THIRTY_360_US,
        compounding_convention=CompoundingConvention.ANNUAL,
    )
    flows = generate_cashflows(terms)
    yield_rate = 0.05
    reference_price = sum(
        float(flow.total_cash_flow)
        / (1 + yield_rate) ** float(
            _independent_fraction(
                terms.settlement_date,
                flow.payment_date,
                DayCountConvention.THIRTY_360_US,
            )
        )
        for flow in flows
    )

    assert math.isclose(reference_price, 1000.0, rel_tol=0, abs_tol=1e-12)
    risk = calculate_bond_risk(terms, Decimal("0.05"))
    assert math.isclose(float(risk.dirty_price), reference_price, rel_tol=1e-12)


@pytest.mark.parametrize(
    "compounding,known_yield",
    [
        (CompoundingConvention.ANNUAL, 0.04),
        (CompoundingConvention.SEMIANNUAL, 0.04),
        (CompoundingConvention.QUARTERLY, 0.04),
        (CompoundingConvention.MONTHLY, 0.04),
        (CompoundingConvention.CONTINUOUS, 0.04),
        (CompoundingConvention.ANNUAL, 0.0),
    ],
)
def test_yield_solver_reconstructs_price_for_supported_compounding_modes(
    compounding,
    known_yield,
):
    terms = BondTerms(
        instrument_id=f"YIELD-{compounding.value}-{known_yield}",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0"),
        coupon_frequency=None,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        compounding_convention=compounding,
    )
    time_fraction = (terms.maturity_date - terms.settlement_date).days / 365
    periods = {
        CompoundingConvention.ANNUAL: 1,
        CompoundingConvention.SEMIANNUAL: 2,
        CompoundingConvention.QUARTERLY: 4,
        CompoundingConvention.MONTHLY: 12,
    }.get(compounding)
    if periods is None:
        reference_price = 1000 * math.exp(-known_yield * time_fraction)
    else:
        reference_price = 1000 / (
            1 + known_yield / periods
        ) ** (periods * time_fraction)

    solved = yield_to_maturity(terms, Decimal(str(reference_price)))

    assert math.isclose(
        float(solved.annual_yield),
        known_yield,
        rel_tol=0,
        abs_tol=1e-10,
    )
    assert math.isclose(
        float(solved.dirty_price),
        reference_price,
        rel_tol=1e-15,
    )


def test_near_maturity_zero_coupon_has_one_day_risk_horizon():
    terms = BondTerms(
        instrument_id="NEAR-MATURITY",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0"),
        coupon_frequency=None,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2025, 1, 1),
        settlement_date=date(2024, 12, 31),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        compounding_convention=CompoundingConvention.ANNUAL,
    )
    horizon = Decimal("1") / Decimal("365")
    market_price = Decimal(
        str(1000 / (1 + 0.04) ** float(horizon))
    )
    solved = yield_to_maturity(terms, market_price)
    risk = calculate_bond_risk(terms, solved.annual_yield)

    assert abs(solved.annual_yield - Decimal("0.04")) < Decimal("1e-10")
    assert risk.macaulay_duration_years == horizon
    assert risk.dv01 > 0


def test_batch_pricing_handles_ten_thousand_generated_bonds():
    bonds = synthetic_portfolio(10_000)
    snapshot = synthetic_snapshot()

    outcomes = price_bonds_batch(bonds, snapshot)

    assert len(outcomes) == len(bonds) == 10_000
    assert outcomes[0].input_index == 0
    assert outcomes[-1].input_index == 9_999
    assert all(outcome.status.value == "success" for outcome in outcomes)


def test_adjusted_dates_do_not_move_accrual_boundaries():
    terms = BondTerms(
        instrument_id="WEEKEND-ADJUSTMENT",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.05"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2024, 12, 30),
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        business_day_convention="following",
        business_calendar="WEEKENDS_ONLY",
    )
    flow = next(
        item
        for item in generate_cashflows(terms)
        if item.contractual_payment_date == date(2024, 6, 30)
    )

    assert flow.payment_date == date(2024, 7, 1)
    assert flow.accrual_start == date(2024, 1, 1)
    assert flow.accrual_end == date(2024, 6, 30)
    assert flow.accrual_fraction == Decimal(181) / Decimal(365)
