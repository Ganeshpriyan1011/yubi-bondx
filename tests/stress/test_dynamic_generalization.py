"""Out-of-sample, independent-reference and metamorphic pricing checks."""

import calendar
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
import json
import math
import random

import pytest
from pydantic import ValidationError

from src.analytics.bond_risk import calculate_bond_risk
from src.analytics.sensitivity import analyze_yield_shocks
from src.cashflows.cashflows import generate_cashflows
from src.demand.elasticity import ConstantElasticityDemand, project_demand
from src.market_data.curve import discount_factor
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
from src.pricing.batch import BatchPricingStatus, price_bonds_batch
from src.pricing.engine import price_bond
from src.pricing.yield_solver import yield_to_maturity
from src.schedules.coupon_schedule import generate_coupon_dates
from src.validation.errors import BondXMarketDataError, BondXPricingError
from tests.stress import run_dynamic_workloads
from tests.stress.configuration_generator import (
    DEFAULT_CURVE_COUNT,
    DEFAULT_VALID_CASE_COUNT,
    GENERATION_SEED,
    adversarial_bond_inputs,
    adversarial_curve_inputs,
    configuration_counts,
    economic_bond_hash,
    economic_bond_curve_hash,
    economic_curve_hash,
    generate_valid_cases,
    split_development_and_heldout,
)


def _reference_add_months(value: date, months: int, end_of_month: bool) -> date:
    absolute_month = 12 * value.year + value.month - 1 + months
    year, month_zero = divmod(absolute_month, 12)
    month = month_zero + 1
    last_day = calendar.monthrange(year, month)[1]
    source_is_month_end = value.day == calendar.monthrange(
        value.year, value.month
    )[1]
    day = last_day if end_of_month and source_is_month_end else min(value.day, last_day)
    return date(year, month, day)


def _reference_coupon_dates(terms: BondTerms) -> tuple[date, ...]:
    if terms.coupon_frequency is None:
        return ()
    month_step = {
        Frequency.ANNUAL: 12,
        Frequency.SEMIANNUAL: 6,
        Frequency.QUARTERLY: 3,
        Frequency.MONTHLY: 1,
    }[terms.coupon_frequency]

    if terms.first_coupon_date is None:
        dates = [terms.maturity_date]
        step = 1
        while True:
            candidate = _reference_add_months(
                terms.maturity_date,
                -month_step * step,
                terms.end_of_month,
            )
            if candidate <= terms.issue_date:
                break
            dates.append(candidate)
            step += 1
        dates.reverse()
    else:
        dates = [terms.first_coupon_date]
        step = 1
        while dates[-1] < terms.maturity_date:
            candidate = _reference_add_months(
                terms.first_coupon_date,
                month_step * step,
                terms.end_of_month,
            )
            if candidate >= terms.maturity_date:
                if terms.maturity_date not in dates:
                    dates.append(terms.maturity_date)
                break
            dates.append(candidate)
            step += 1

    if terms.last_coupon_date is not None:
        dates = [value for value in dates if value <= terms.last_coupon_date]
        if not dates or dates[-1] != terms.last_coupon_date:
            dates.append(terms.last_coupon_date)
    if terms.maturity_date not in dates:
        dates.append(terms.maturity_date)
    return tuple(sorted(set(dates)))


def _reference_day_count(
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
            boundary = date(cursor.year + 1, 1, 1)
            segment_end = min(end, boundary)
            denominator = 366 if calendar.isleap(cursor.year) else 365
            total += Fraction((segment_end - cursor).days, denominator)
            cursor = segment_end
        return total

    first_day = start.day
    second_day = end.day
    first_feb_end = (
        start.month == 2
        and start.day == calendar.monthrange(start.year, start.month)[1]
    )
    second_feb_end = (
        end.month == 2
        and end.day == calendar.monthrange(end.year, end.month)[1]
    )
    if first_feb_end:
        first_day = 30
    if first_feb_end and second_feb_end:
        second_day = 30
    if first_day == 31:
        first_day = 30
    if second_day == 31 and first_day >= 30:
        second_day = 30
    days_360 = (
        360 * (end.year - start.year)
        + 30 * (end.month - start.month)
        + second_day
        - first_day
    )
    return Fraction(days_360, 360)


def _reference_payment_date(
    payment_date: date,
    convention: BusinessDayConvention,
) -> date:
    if convention == BusinessDayConvention.UNADJUSTED:
        return payment_date
    candidate = payment_date
    step = (
        timedelta(days=1)
        if convention != BusinessDayConvention.PRECEDING
        else timedelta(days=-1)
    )
    while candidate.weekday() >= 5:
        candidate += step
    if (
        convention == BusinessDayConvention.MODIFIED_FOLLOWING
        and candidate.month != payment_date.month
    ):
        candidate = payment_date
        while candidate.weekday() >= 5:
            candidate -= timedelta(days=1)
    return candidate


def _reference_cashflows(terms: BondTerms) -> tuple[tuple, ...]:
    if terms.coupon_frequency is None:
        return (
            (
                terms.maturity_date,
                _reference_payment_date(
                    terms.maturity_date, terms.business_day_convention
                ),
                terms.issue_date,
                terms.maturity_date,
                Fraction(
                    (terms.maturity_date - terms.issue_date).days,
                    365,
                )
                if terms.day_count_convention == DayCountConvention.ACT_365_FIXED
                else _reference_day_count(
                    terms.issue_date,
                    terms.maturity_date,
                    terms.day_count_convention,
                ),
                Decimal("0"),
                terms.effective_redemption,
                terms.effective_redemption,
            ),
        )

    coupon_dates = _reference_coupon_dates(terms)
    starts = (terms.issue_date,) + coupon_dates[:-1]
    flows = []
    for start, end in zip(starts, coupon_dates):
        fraction = _reference_day_count(
            start, end, terms.day_count_convention
        )
        coupon = (
            terms.face_value
            * terms.coupon_rate
            * Decimal(fraction.numerator)
            / Decimal(fraction.denominator)
        )
        principal = (
            terms.effective_redemption
            if end == terms.maturity_date
            else Decimal("0")
        )
        flows.append(
            (
                end,
                _reference_payment_date(end, terms.business_day_convention),
                start,
                end,
                fraction,
                coupon,
                principal,
                coupon + principal,
            )
        )
    return tuple(flows)


def _reference_accrued(terms: BondTerms) -> Decimal:
    if terms.coupon_frequency is None:
        return Decimal("0")
    dates = _reference_coupon_dates(terms)
    starts = (terms.issue_date,) + dates[:-1]
    for start, end in zip(starts, dates):
        if start <= terms.settlement_date <= end:
            if terms.settlement_date == end:
                return Decimal("0")
            fraction = _reference_day_count(
                start, terms.settlement_date, terms.day_count_convention
            )
            return (
                terms.face_value
                * terms.coupon_rate
                * Decimal(fraction.numerator)
                / Decimal(fraction.denominator)
            )
    return Decimal("0")


def _reference_curve_discount_factor(
    curve: YieldCurve,
    query_date: date,
) -> Decimal:
    if query_date == curve.reference_date:
        return Decimal("1")
    nodes = curve.nodes
    left = None
    right = None
    for node in nodes:
        if node.maturity_date == query_date:
            left = right = node
            break
        if node.maturity_date < query_date:
            left = node
        elif node.maturity_date > query_date:
            right = node
            break
    if left is None or right is None:
        raise AssertionError(f"reference curve has no coverage for {query_date}")
    if left is right:
        quote = left.value
    else:
        weight = Fraction(
            (query_date - left.maturity_date).days,
            (right.maturity_date - left.maturity_date).days,
        )
        quote = left.value + (
            right.value - left.value
        ) * Decimal(weight.numerator) / Decimal(weight.denominator)
    if curve.quote_type == CurveQuoteType.DISCOUNT_FACTOR:
        return quote
    with localcontext() as context:
        context.prec = 50
        time = Decimal((query_date - curve.reference_date).days) / Decimal(365)
        return (-quote * time).exp()


def _reference_dirty_price(terms: BondTerms, curve: YieldCurve) -> Decimal:
    settlement_df = _reference_curve_discount_factor(
        curve, terms.settlement_date
    )
    dirty = Decimal("0")
    for flow in _reference_cashflows(terms):
        payment_date = flow[1]
        if payment_date > terms.settlement_date:
            dirty += flow[7] * (
                _reference_curve_discount_factor(curve, payment_date)
                / settlement_df
            )
    return dirty


def _reference_yield_price(
    terms: BondTerms,
    annual_yield: Decimal,
) -> Decimal:
    flows = _reference_cashflows(terms)
    periodicity = {
        CompoundingConvention.ANNUAL: 1,
        CompoundingConvention.SEMIANNUAL: 2,
        CompoundingConvention.QUARTERLY: 4,
        CompoundingConvention.MONTHLY: 12,
    }.get(terms.compounding_convention)
    with localcontext() as context:
        context.prec = 50
        price = Decimal("0")
        for flow in flows:
            payment_date = flow[1]
            if payment_date <= terms.settlement_date:
                continue
            time_fraction = _reference_day_count(
                terms.settlement_date,
                payment_date,
                terms.effective_yield_day_count_convention,
            )
            time = Decimal(time_fraction.numerator) / Decimal(
                time_fraction.denominator
            )
            if periodicity is None:
                discount = (-annual_yield * time).exp()
            else:
                base = Decimal("1") + annual_yield / Decimal(periodicity)
                discount = (
                    -Decimal(periodicity) * time * base.ln()
                ).exp()
            price += flow[7] * discount
        return price


def _reference_risk_metrics(
    terms: BondTerms,
    annual_yield: Decimal,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    periodicity = {
        CompoundingConvention.ANNUAL: 1,
        CompoundingConvention.SEMIANNUAL: 2,
        CompoundingConvention.QUARTERLY: 4,
        CompoundingConvention.MONTHLY: 12,
    }.get(terms.compounding_convention)
    with localcontext() as context:
        context.prec = 50
        present_values = []
        for flow in _reference_cashflows(terms):
            if flow[1] <= terms.settlement_date or flow[7] <= 0:
                continue
            time_fraction = _reference_day_count(
                terms.settlement_date,
                flow[1],
                terms.effective_yield_day_count_convention,
            )
            time = Decimal(time_fraction.numerator) / Decimal(
                time_fraction.denominator
            )
            if periodicity is None:
                discount = (-annual_yield * time).exp()
            else:
                base = Decimal("1") + annual_yield / Decimal(periodicity)
                discount = (
                    -Decimal(periodicity) * time * base.ln()
                ).exp()
            present_values.append((flow[7] * discount, time))

        dirty = sum((value for value, _ in present_values), Decimal("0"))
        weighted_time = sum(
            (value * time for value, time in present_values),
            Decimal("0"),
        )
        weighted_convexity = sum(
            (
                value
                * (
                    time * time
                    if periodicity is None
                    else time * time + time / Decimal(periodicity)
                )
                for value, time in present_values
            ),
            Decimal("0"),
        )
        macaulay = weighted_time / dirty
        factor = (
            Decimal("1")
            if periodicity is None
            else Decimal("1") + annual_yield / Decimal(periodicity)
        )
        modified = macaulay / factor
        convexity = weighted_convexity / dirty / (factor * factor)
        if periodicity is None:
            convexity = weighted_convexity / dirty
        dv01 = dirty * modified * Decimal("0.0001")
        return dirty, macaulay, modified, convexity, dv01


def _close(actual: Decimal, expected: Decimal, relative_tolerance: str) -> bool:
    scale = max(abs(expected), Decimal("1"))
    return abs(actual - expected) <= scale * Decimal(relative_tolerance)


@pytest.fixture(scope="module")
def generated_cases():
    return generate_valid_cases(
        DEFAULT_VALID_CASE_COUNT,
        seed=GENERATION_SEED,
        curve_count=DEFAULT_CURVE_COUNT,
    )


def test_generator_is_deterministic_economically_diverse_and_unique(generated_cases):
    repeated = generate_valid_cases(
        DEFAULT_VALID_CASE_COUNT,
        seed=GENERATION_SEED,
        curve_count=DEFAULT_CURVE_COUNT,
    )
    counts = configuration_counts(generated_cases)
    development, heldout = split_development_and_heldout(generated_cases)

    assert tuple(economic_bond_hash(case.terms) for case in generated_cases) == tuple(
        economic_bond_hash(case.terms) for case in repeated
    )
    assert tuple(
        economic_curve_hash(case.snapshot.curve) for case in generated_cases
    ) == tuple(economic_curve_hash(case.snapshot.curve) for case in repeated)
    assert counts["records"] == DEFAULT_VALID_CASE_COUNT
    assert counts["distinct_bonds"] >= 1000
    assert counts["distinct_curves"] == DEFAULT_CURVE_COUNT
    assert counts["distinct_bond_curve_combinations"] == DEFAULT_VALID_CASE_COUNT
    assert counts["duplicate_bond_configuration_rate"] == 0
    assert counts["duplicate_bond_curve_combination_rate"] == 0
    assert len(development) == 960
    assert len(heldout) == 240
    assert configuration_counts(development)["distinct_curves"] == 48
    assert configuration_counts(heldout)["distinct_curves"] == 48
    assert {case.terms.currency for case in generated_cases} == {
        "INR", "USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF"
    }
    assert {case.terms.day_count_convention for case in generated_cases} == set(
        DayCountConvention
    )
    assert {
        case.terms.compounding_convention for case in generated_cases
    } == set(CompoundingConvention)
    assert {
        case.terms.business_day_convention for case in generated_cases
    } == set(BusinessDayConvention)
    assert {case.terms.coupon_frequency for case in generated_cases} == {
        None, *Frequency
    }
    assert {case.snapshot.curve.quote_type for case in generated_cases} == set(
        CurveQuoteType
    )
    assert any(case.terms.coupon_rate == 0 for case in generated_cases)
    assert any(case.terms.first_coupon_date for case in generated_cases)
    assert any(case.terms.last_coupon_date for case in generated_cases)
    assert {case.terms.end_of_month for case in generated_cases} == {True, False}
    assert {
        case.terms.business_calendar for case in generated_cases
    } == {"NONE", "WEEKENDS_ONLY"}
    assert {
        case.terms.face_value for case in generated_cases
    } == {
        Decimal("100"),
        Decimal("1000"),
        Decimal("10000"),
        Decimal("1000000"),
    }
    assert any(
        case.terms.effective_redemption < case.terms.face_value
        for case in generated_cases
    )
    assert any(
        case.terms.effective_redemption > case.terms.face_value
        for case in generated_cases
    )
    assert any(
        case.terms.maturity_date - case.terms.issue_date < timedelta(days=90)
        for case in generated_cases
    )
    assert any(
        case.terms.maturity_date - case.terms.issue_date
        > timedelta(days=30 * 365)
        for case in generated_cases
    )
    unique_curves = {
        economic_curve_hash(case.snapshot.curve): case.snapshot.curve
        for case in generated_cases
    }.values()
    assert {
        (
            (curve.nodes[1].maturity_date.year - curve.nodes[0].maturity_date.year)
            * 12
            + curve.nodes[1].maturity_date.month
            - curve.nodes[0].maturity_date.month
        )
        for curve in unique_curves
    } == {1, 3, 6, 12}
    zero_rate_nodes = [
        node.value
        for curve in unique_curves
        if curve.quote_type == CurveQuoteType.CONTINUOUS_ZERO_RATE
        for node in curve.nodes
    ]
    assert min(zero_rate_nodes) < 0 < max(zero_rate_nodes)


def test_development_and_heldout_have_no_economic_configuration_overlap(
    generated_cases,
):
    development, heldout = split_development_and_heldout(generated_cases)
    development_bonds = {
        economic_bond_hash(case.terms) for case in development
    }
    heldout_bonds = {economic_bond_hash(case.terms) for case in heldout}
    development_curves = {
        economic_curve_hash(case.snapshot.curve) for case in development
    }
    heldout_curves = {
        economic_curve_hash(case.snapshot.curve) for case in heldout
    }
    development_pairs = {
        economic_bond_curve_hash(case) for case in development
    }
    heldout_pairs = {economic_bond_curve_hash(case) for case in heldout}

    assert len(development_bonds) == len(development) == 960
    assert len(heldout_bonds) == len(heldout) == 240
    assert len(development_curves) == len(heldout_curves) == 48
    assert len(development_pairs) == len(development) == 960
    assert len(heldout_pairs) == len(heldout) == 240
    assert development_bonds.isdisjoint(heldout_bonds)
    assert development_curves.isdisjoint(heldout_curves)
    assert development_pairs.isdisjoint(heldout_pairs)


def test_development_and_heldout_split_is_reproducible(generated_cases):
    repeated = generate_valid_cases(
        DEFAULT_VALID_CASE_COUNT,
        seed=GENERATION_SEED,
        curve_count=DEFAULT_CURVE_COUNT,
    )
    development, heldout = split_development_and_heldout(generated_cases)
    repeated_development, repeated_heldout = split_development_and_heldout(
        repeated
    )
    for first, second in (
        (development, repeated_development),
        (heldout, repeated_heldout),
    ):
        assert tuple(economic_bond_hash(case.terms) for case in first) == tuple(
            economic_bond_hash(case.terms) for case in second
        )
        assert tuple(
            economic_curve_hash(case.snapshot.curve) for case in first
        ) == tuple(
            economic_curve_hash(case.snapshot.curve) for case in second
        )


def test_stress_runner_counts_expected_and_unexpected_failures(
    generated_cases,
    monkeypatch,
):
    cases = generated_cases[:3]
    responses = iter(
        (
            object(),
            BondXPricingError("expected pricing rejection"),
            RuntimeError("unexpected software failure"),
        )
    )

    def fake_price_bond(*_args):
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(run_dynamic_workloads, "price_bond", fake_price_bond)
    counts = run_dynamic_workloads._price_cases(cases, cases[0].snapshot)

    assert counts["successful_rows"] == 1
    assert counts["expected_domain_failures"] == 1
    assert counts["unexpected_failures"] == 1
    assert counts["unexpected_failure_details"] == [
        {
            "generation_index": cases[2].generation_index,
            "instrument_id": cases[2].terms.instrument_id,
            "exception_type": "RuntimeError",
            "message": "unexpected software failure",
        }
    ]


def test_stress_runner_reports_unexpected_failures_and_exits_nonzero(
    generated_cases,
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        run_dynamic_workloads,
        "generate_valid_cases",
        lambda *_args, **_kwargs: generated_cases[:1],
    )

    def raise_unexpected(*_args):
        raise RuntimeError("synthetic unexpected failure")

    monkeypatch.setattr(run_dynamic_workloads, "price_bond", raise_unexpected)
    exit_code = run_dynamic_workloads.main(
        ["--sizes", "1", "--curves", "2", "--memory-sizes", "1"]
    )
    report = json.loads(capsys.readouterr().out)

    assert exit_code == 1
    assert report["status"] == "failed"
    assert report["unexpected_failures"] == 2
    assert report["unexpected_failures_occurred"] is True
    assert report["workloads"][0]["unexpected_failures"] == 1
    assert report["workloads"][0]["memory_replay"]["unexpected_failures"] == 1
    assert report["workloads"][0]["successful_rows"] == 0
    assert report["workloads"][0]["expected_domain_failures"] == 0
    assert report["workloads"][0]["unexpected_failure_details"][0][
        "message"
    ] == "synthetic unexpected failure"


@pytest.mark.parametrize(
    "name,payload",
    adversarial_bond_inputs(),
)
def test_generated_invalid_bond_inputs_are_rejected(name, payload):
    with pytest.raises(ValidationError):
        BondTerms.model_validate(payload)


@pytest.mark.parametrize(
    "name,payload",
    adversarial_curve_inputs(),
)
def test_generated_invalid_curve_inputs_are_rejected(name, payload):
    with pytest.raises(ValidationError):
        YieldCurve.model_validate(payload)


def test_heldout_batch_pricing_satisfies_financial_invariants(generated_cases):
    _, heldout = split_development_and_heldout(generated_cases)
    groups = {}
    for case in heldout:
        key = economic_curve_hash(case.snapshot.curve)
        groups.setdefault(key, []).append(case)

    priced = {}
    for cases in groups.values():
        outcomes = price_bonds_batch(
            (case.terms for case in cases),
            cases[0].snapshot,
        )
        assert len(outcomes) == len(cases)
        for batch_index, (case, outcome) in enumerate(zip(cases, outcomes)):
            assert outcome.input_index == batch_index
            assert outcome.status == BatchPricingStatus.SUCCESS
            assert outcome.price_result is not None
            result = outcome.price_result
            assert result.clean_price + result.accrued_interest == result.dirty_price
            assert result.market_data_snapshot_id == case.snapshot.snapshot_id
            assert result.currency == case.terms.currency
            priced[case.generation_index] = result

    assert len(priced) == len(heldout)
    assert tuple(sorted(priced)) == tuple(
        case.generation_index for case in heldout
    )
    for case in heldout:
        flows = generate_cashflows(case.terms)
        assert sum(flow.principal_repayment != 0 for flow in flows) == 1
        assert next(
            flow.principal_repayment
            for flow in flows
            if flow.principal_repayment != 0
        ) == case.terms.effective_redemption


def test_heldout_dates_cashflows_accrual_and_prices_match_independent_references(
    generated_cases,
):
    _, heldout = split_development_and_heldout(generated_cases)
    selected = heldout[::5]

    for case in selected:
        terms = case.terms
        expected_dates = _reference_coupon_dates(terms)
        actual_dates = tuple(generate_coupon_dates(terms))
        assert actual_dates == expected_dates

        expected_flows = _reference_cashflows(terms)
        actual_flows = generate_cashflows(terms)
        assert len(actual_flows) == len(expected_flows)
        for actual, expected in zip(actual_flows, expected_flows):
            assert actual.contractual_payment_date == expected[0]
            assert actual.payment_date == expected[1]
            assert actual.accrual_start == expected[2]
            assert actual.accrual_end == expected[3]
            fraction = _reference_day_count(
                expected[2], expected[3], terms.day_count_convention
            )
            expected_fraction = (
                Decimal(fraction.numerator) / Decimal(fraction.denominator)
            )
            assert _close(actual.accrual_fraction, expected_fraction, "1e-25")
            assert _close(
                actual.coupon_amount,
                expected[5],
                "1e-25",
            )
            assert actual.principal_repayment == expected[6]
            assert _close(actual.total_cash_flow, expected[7], "1e-25")

            actual_df = discount_factor(case.snapshot.curve, expected[1])
            expected_df = _reference_curve_discount_factor(
                case.snapshot.curve, expected[1]
            )
            assert _close(actual_df, expected_df, "1e-15")

        expected_accrued = _reference_accrued(terms)
        expected_dirty = _reference_dirty_price(terms, case.snapshot.curve)
        actual_price = price_bond(terms, case.snapshot)
        assert _close(actual_price.accrued_interest, expected_accrued, "1e-24")
        assert _close(actual_price.dirty_price, expected_dirty, "1e-12")
        assert _close(
            actual_price.clean_price,
            expected_dirty - expected_accrued,
            "1e-12",
        )
        assert actual_price.clean_price + actual_price.accrued_interest == (
            actual_price.dirty_price
        )


def test_heldout_yields_and_risk_reprice_against_independent_math(generated_cases):
    _, heldout = split_development_and_heldout(generated_cases)
    selected = heldout[::15]

    for case in selected:
        market_price = price_bond(case.terms, case.snapshot).dirty_price
        solved = yield_to_maturity(case.terms, market_price)
        reference_price = _reference_yield_price(
            case.terms, solved.annual_yield
        )
        with localcontext() as context:
            context.prec = 50
            reference_residual = (reference_price / market_price).ln()
        assert abs(solved.log_price_residual) < Decimal("1e-10")
        assert abs(reference_residual) < Decimal("1e-9")
        assert abs(
            reference_residual - solved.log_price_residual
        ) < Decimal("1e-9")

        risk = calculate_bond_risk(case.terms, solved.annual_yield)
        reference_risk = _reference_risk_metrics(
            case.terms, solved.annual_yield
        )
        assert _close(risk.dirty_price, reference_risk[0], "1e-10")
        assert _close(
            risk.macaulay_duration_years, reference_risk[1], "1e-10"
        )
        assert _close(
            risk.modified_duration_years, reference_risk[2], "1e-10"
        )
        assert _close(
            risk.convexity_years_squared, reference_risk[3], "1e-10"
        )
        assert _close(risk.dv01, reference_risk[4], "1e-10")
        assert risk.dirty_price.is_finite() and risk.dirty_price > 0
        assert risk.dv01.is_finite() and risk.dv01 > 0
        assert risk.macaulay_duration_years > 0
        assert risk.convexity_years_squared > 0


def test_heldout_yield_shocks_match_independent_repricing_and_approximations(
    generated_cases,
):
    _, heldout = split_development_and_heldout(generated_cases)
    for case in heldout[::30]:
        base_yield = Decimal("0.04")
        shocks = (Decimal("-0.0001"), Decimal("0.0001"))
        result = analyze_yield_shocks(case.terms, base_yield, shocks)
        base_reference = _reference_risk_metrics(case.terms, base_yield)
        assert _close(result.base_dirty_price, base_reference[0], "1e-10")
        for scenario in result.scenarios:
            expected_price = _reference_yield_price(
                case.terms, scenario.scenario_yield
            )
            expected_change = expected_price - base_reference[0]
            expected_duration_change = (
                -base_reference[0]
                * base_reference[2]
                * scenario.yield_shock
            )
            expected_convexity_change = base_reference[0] * (
                -base_reference[2] * scenario.yield_shock
                + Decimal("0.5")
                * base_reference[3]
                * scenario.yield_shock
                * scenario.yield_shock
            )
            assert _close(scenario.dirty_price, expected_price, "1e-10")
            assert _close(scenario.price_change, expected_change, "1e-10")
            assert _close(
                scenario.duration_price_change,
                expected_duration_change,
                "1e-10",
            )
            assert _close(
                scenario.duration_convexity_price_change,
                expected_convexity_change,
                "1e-10",
            )


def _snapshot_for_flat_zero_rate(
    terms: BondTerms,
    rate: Decimal,
    quote_type: CurveQuoteType,
    snapshot_id: str,
) -> MarketDataSnapshot:
    reference_date = terms.settlement_date - timedelta(days=365)
    payment_dates = {
        flow.payment_date
        for flow in generate_cashflows(terms)
        if flow.payment_date > terms.settlement_date
    }
    node_dates = sorted({terms.settlement_date, *payment_dates})
    nodes = []
    for node_date in node_dates:
        time = Decimal((node_date - reference_date).days) / Decimal(365)
        if quote_type == CurveQuoteType.CONTINUOUS_ZERO_RATE:
            value = rate
        else:
            with localcontext() as context:
                context.prec = 50
                value = (-rate * time).exp()
        nodes.append(CurveNode(maturity_date=node_date, value=value))
    return MarketDataSnapshot(
        snapshot_id=snapshot_id,
        version="metamorphic-v1",
        curve=YieldCurve(
            curve_id=snapshot_id,
            version="metamorphic-v1",
            reference_date=reference_date,
            currency=terms.currency,
            quote_type=quote_type,
            nodes=tuple(nodes),
        ),
    )


def _copy_terms(terms: BondTerms, **updates) -> BondTerms:
    values = terms.model_dump()
    values.update(updates)
    return BondTerms(**values)


def test_metamorphic_rate_coupon_face_and_curve_representation_properties(
    generated_cases,
):
    case = next(
        item
        for item in generated_cases
        if item.terms.coupon_rate > 0
        and item.terms.settlement_date < item.terms.maturity_date
    )
    terms = case.terms
    lower_rate_snapshot = _snapshot_for_flat_zero_rate(
        terms,
        Decimal("0.02"),
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        "flat-lower",
    )
    higher_rate_snapshot = _snapshot_for_flat_zero_rate(
        terms,
        Decimal("0.03"),
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        "flat-higher",
    )
    lower_price = price_bond(terms, lower_rate_snapshot).dirty_price
    higher_price = price_bond(terms, higher_rate_snapshot).dirty_price
    assert higher_price < lower_price

    higher_coupon_terms = _copy_terms(
        terms,
        instrument_id=f"{terms.instrument_id}-HIGHER-COUPON",
        coupon_rate=terms.coupon_rate + Decimal("0.001"),
    )
    assert price_bond(higher_coupon_terms, case.snapshot).dirty_price > (
        price_bond(terms, case.snapshot).dirty_price
    )

    scale = Decimal("3")
    scaled_terms = _copy_terms(
        terms,
        instrument_id=f"{terms.instrument_id}-SCALED",
        face_value=terms.face_value * scale,
        redemption_value=(
            terms.redemption_value * scale if terms.redemption_value else None
        ),
    )
    original_price = price_bond(terms, case.snapshot)
    scaled_price = price_bond(scaled_terms, case.snapshot)
    assert _close(
        scaled_price.dirty_price,
        original_price.dirty_price * scale,
        "1e-25",
    )
    assert _close(
        scaled_price.clean_price,
        original_price.clean_price * scale,
        "1e-25",
    )
    assert _close(
        scaled_price.accrued_interest,
        original_price.accrued_interest * scale,
        "1e-25",
    )

    discount_factor_snapshot = _snapshot_for_flat_zero_rate(
        terms,
        Decimal("0.04"),
        CurveQuoteType.DISCOUNT_FACTOR,
        "flat-df",
    )
    zero_rate_snapshot = _snapshot_for_flat_zero_rate(
        terms,
        Decimal("0.04"),
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
        "flat-zero",
    )
    df_price = price_bond(terms, discount_factor_snapshot).dirty_price
    zero_price = price_bond(terms, zero_rate_snapshot).dirty_price
    assert _close(df_price, zero_price, "1e-14")


def test_heldout_batch_matches_individual_pricing_and_preserves_input_order(
    generated_cases,
):
    _, heldout = split_development_and_heldout(generated_cases)
    reference_curve_hash = economic_curve_hash(heldout[0].snapshot.curve)
    cases = tuple(
        case
        for case in heldout
        if economic_curve_hash(case.snapshot.curve) == reference_curve_hash
    )
    snapshot = cases[0].snapshot
    assert len(cases) > 1
    batch = price_bonds_batch(
        (case.terms for case in cases),
        snapshot,
    )
    individual = tuple(
        price_bond(case.terms, snapshot) for case in cases
    )
    assert tuple(outcome.input_index for outcome in batch) == tuple(
        range(len(cases))
    )
    assert tuple(outcome.price_result for outcome in batch) == individual


def test_generated_demand_scenarios_match_independent_log_exp_reference():
    rng = random.Random(GENERATION_SEED + 17)
    for index in range(32):
        baseline = Decimal(rng.randrange(100, 1_000_000))
        reference = Decimal(rng.randrange(1, 100_000))
        price = Decimal(rng.randrange(1, 100_000))
        elasticity = Decimal(rng.randrange(-250, 101)) / Decimal("100")
        model = ConstantElasticityDemand(
            baseline_quantity=baseline,
            reference_price=reference,
            elasticity=elasticity,
        )
        actual = project_demand(model, price).demand_quantity
        expected = float(baseline) * math.exp(
            float(elasticity) * math.log(float(price / reference))
        )
        assert math.isclose(
            float(actual),
            expected,
            rel_tol=2e-14,
            abs_tol=1e-10,
        ), f"generated demand case {index}"


def test_missing_curve_coverage_and_currency_mismatch_fail_explicitly(
    generated_cases,
):
    case = generated_cases[0]
    short_curve = YieldCurve(
        curve_id="OUT-OF-COVERAGE",
        version="v1",
        reference_date=case.terms.settlement_date - timedelta(days=1),
        currency=case.terms.currency,
        quote_type=CurveQuoteType.DISCOUNT_FACTOR,
        nodes=(
            CurveNode(
                maturity_date=case.terms.maturity_date,
                value=Decimal("0.9"),
            ),
        ),
    )
    short_snapshot = MarketDataSnapshot(
        snapshot_id="OUT-OF-COVERAGE",
        version="v1",
        curve=short_curve,
    )
    with pytest.raises(BondXMarketDataError, match="outside supplied node coverage"):
        price_bond(case.terms, short_snapshot)

    mismatched_curve = YieldCurve(
        curve_id="CURRENCY-MISMATCH",
        version="v1",
        reference_date=case.snapshot.curve.reference_date,
        currency="ZZZ" if case.terms.currency != "ZZZ" else "YYY",
        quote_type=case.snapshot.curve.quote_type,
        nodes=case.snapshot.curve.nodes,
    )
    mismatched_snapshot = MarketDataSnapshot(
        snapshot_id="CURRENCY-MISMATCH",
        version="v1",
        curve=mismatched_curve,
    )
    with pytest.raises(BondXMarketDataError, match="does not match curve currency"):
        price_bond(case.terms, mismatched_snapshot)
