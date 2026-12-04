from datetime import date
from decimal import Decimal
import math

import pytest

from src.market_data.models import (
    CurveNode,
    CurveQuoteType,
    MarketDataSnapshot,
    YieldCurve,
)
from src.cashflows.cashflows import generate_cashflows
from src.models.bonds import BondTerms, DayCountConvention, Frequency
from src.pricing.engine import price_bond
from src.validation.errors import BondXMarketDataError


def make_terms(
    *,
    issue=date(2024, 1, 1),
    maturity=date(2025, 1, 1),
    settlement=date(2024, 1, 1),
    rate=Decimal("0"),
    frequency=None,
    day_count=DayCountConvention.ACT_365_FIXED,
    first_coupon=None,
    last_coupon=None,
):
    return BondTerms(
        instrument_id="TEST-BOND",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=rate,
        coupon_frequency=frequency,
        issue_date=issue,
        maturity_date=maturity,
        settlement_date=settlement,
        first_coupon_date=first_coupon,
        last_coupon_date=last_coupon,
        day_count_convention=day_count,
    )


def make_snapshot(reference, nodes, quote_type=CurveQuoteType.DISCOUNT_FACTOR):
    curve = YieldCurve(
        curve_id="INR-GOVT",
        version="v1",
        reference_date=reference,
        currency="INR",
        quote_type=quote_type,
        nodes=tuple(
            CurveNode(maturity_date=node_date, value=value)
            for node_date, value in nodes
        ),
    )
    return MarketDataSnapshot(snapshot_id="market-1", version="v1", curve=curve)


def test_zero_coupon_price_matches_independent_discount_factor_reference():
    settlement = date(2024, 1, 1)
    maturity = date(2025, 1, 1)
    terms = make_terms(issue=settlement, maturity=maturity, settlement=settlement)
    snapshot = make_snapshot(
        settlement,
        [(maturity, Decimal("0.9"))],
    )

    result = price_bond(terms, snapshot)

    assert result.dirty_price == Decimal("900")
    assert result.accrued_interest == Decimal("0")
    assert result.clean_price == Decimal("900")
    assert result.discounted_cash_flow_count == 1


def test_regular_coupon_bond_matches_independent_pv_sum():
    settlement = date(2024, 1, 1)
    first_payment = date(2025, 1, 1)
    maturity = date(2026, 1, 1)
    terms = make_terms(
        issue=settlement,
        maturity=maturity,
        settlement=settlement,
        rate=Decimal("0.08"),
        frequency=Frequency.ANNUAL,
        day_count=DayCountConvention.ACT_ACT_ISDA,
    )
    snapshot = make_snapshot(
        settlement,
        [
            (first_payment, Decimal("0.95")),
            (maturity, Decimal("0.90")),
        ],
    )

    result = price_bond(terms, snapshot)

    assert result.dirty_price == Decimal("1048")
    assert result.clean_price == Decimal("1048")


def test_continuous_zero_curve_discounting_matches_closed_form():
    settlement = date(2024, 1, 1)
    maturity = date(2025, 1, 1)
    terms = make_terms(issue=settlement, maturity=maturity, settlement=settlement)
    snapshot = make_snapshot(
        settlement,
        [(maturity, Decimal("0.05"))],
        CurveQuoteType.CONTINUOUS_ZERO_RATE,
    )

    expected = Decimal(str(1000 * math.exp(-0.05 * 366 / 365)))
    result = price_bond(terms, snapshot)
    assert abs(result.dirty_price - expected) < Decimal("1e-12")


def test_irregular_cash_flow_dates_are_discounted_individually():
    settlement = date(2024, 1, 15)
    first_coupon = date(2024, 10, 15)
    maturity = date(2026, 1, 15)
    terms = make_terms(
        issue=settlement,
        maturity=maturity,
        settlement=settlement,
        rate=Decimal("0.08"),
        frequency=Frequency.SEMIANNUAL,
        day_count=DayCountConvention.ACT_365_FIXED,
        first_coupon=first_coupon,
    )
    payments = [
        date(2024, 10, 15),
        date(2025, 4, 15),
        date(2025, 10, 15),
        date(2026, 1, 15),
    ]
    dfs = [Decimal("0.98"), Decimal("0.95"), Decimal("0.92"), Decimal("0.89")]
    snapshot = make_snapshot(settlement, list(zip(payments, dfs)))

    first_stub_coupon = Decimal("1000") * Decimal("0.08") * Decimal(274) / Decimal(365)
    first_regular_coupon = (
        Decimal("1000") * Decimal("0.08") * Decimal(182) / Decimal(365)
    )
    second_regular_coupon = (
        Decimal("1000") * Decimal("0.08") * Decimal(183) / Decimal(365)
    )
    final_stub_coupon = (
        Decimal("1000") * Decimal("0.08") * Decimal(92) / Decimal(365)
    )
    expected = (
        first_stub_coupon * dfs[0]
        + first_regular_coupon * dfs[1]
        + second_regular_coupon * dfs[2]
        + (final_stub_coupon + Decimal("1000")) * dfs[3]
    )

    result = price_bond(terms, snapshot)
    assert abs(result.dirty_price - expected) < Decimal("1e-24")
    assert result.discounted_cash_flow_count == 4


def test_same_day_cash_flow_is_excluded_at_settlement_boundary():
    settlement = date(2025, 1, 1)
    maturity = date(2026, 1, 1)
    terms = make_terms(
        issue=date(2024, 1, 1),
        maturity=maturity,
        settlement=settlement,
        rate=Decimal("0.08"),
        frequency=Frequency.ANNUAL,
    )
    snapshot = make_snapshot(
        date(2024, 1, 1),
        [
            (settlement, Decimal("0.95")),
            (maturity, Decimal("0.90")),
        ],
    )

    result = price_bond(terms, snapshot)

    assert result.discounted_cash_flow_count == 1
    assert result.accrued_interest == Decimal("0")
    assert result.dirty_price == Decimal("1080") * Decimal("0.90") / Decimal("0.95")


def test_dirty_price_equals_clean_price_plus_accrued_interest():
    settlement = date(2024, 4, 1)
    maturity = date(2025, 1, 1)
    terms = make_terms(
        issue=date(2024, 1, 1),
        maturity=maturity,
        settlement=settlement,
        rate=Decimal("0.08"),
        frequency=Frequency.SEMIANNUAL,
        day_count=DayCountConvention.ACT_360,
    )
    snapshot = make_snapshot(
        date(2024, 1, 1),
        [
            (settlement, Decimal("0.99")),
            (date(2024, 7, 1), Decimal("0.97")),
            (maturity, Decimal("0.93")),
        ],
    )

    result = price_bond(terms, snapshot)
    assert result.accrued_interest == Decimal("1000") * Decimal("0.08") * Decimal(91) / Decimal(360)
    assert result.dirty_price == result.clean_price + result.accrued_interest


def test_currency_mismatch_is_rejected():
    settlement = date(2024, 1, 1)
    maturity = date(2025, 1, 1)
    terms = make_terms(issue=settlement, maturity=maturity, settlement=settlement)
    snapshot = make_snapshot(settlement, [(maturity, Decimal("0.95"))])
    snapshot = snapshot.model_copy(
        update={
            "curve": snapshot.curve.model_copy(update={"currency": "USD"})
        }
    )
    with pytest.raises(BondXMarketDataError):
        price_bond(terms, snapshot)


def test_market_curve_coverage_failure_propagates():
    settlement = date(2024, 1, 1)
    maturity = date(2026, 1, 1)
    terms = make_terms(issue=settlement, maturity=maturity, settlement=settlement)
    snapshot = make_snapshot(
        settlement,
        [(date(2025, 1, 1), Decimal("0.95"))],
    )
    with pytest.raises(BondXMarketDataError):
        price_bond(terms, snapshot)


def test_settlement_date_before_first_curve_node_is_rejected():
    terms = make_terms(
        issue=date(2024, 1, 1),
        settlement=date(2024, 12, 1),
        maturity=date(2026, 1, 1),
    )
    snapshot = make_snapshot(
        date(2024, 1, 1),
        [
            (date(2025, 1, 1), Decimal("0.95")),
            (date(2026, 1, 1), Decimal("0.90")),
        ],
    )
    with pytest.raises(BondXMarketDataError, match="outside supplied node coverage"):
        price_bond(terms, snapshot)


def test_maturity_settlement_has_no_future_cashflows_and_zero_price():
    maturity = date(2025, 1, 1)
    terms = make_terms(
        issue=date(2024, 1, 1),
        settlement=maturity,
        maturity=maturity,
        rate=Decimal("0.08"),
        frequency=Frequency.ANNUAL,
    )
    snapshot = make_snapshot(
        date(2024, 1, 1),
        [(maturity, Decimal("0.95"))],
    )

    result = price_bond(terms, snapshot)

    assert result.discounted_cash_flow_count == 0
    assert result.dirty_price == Decimal("0")
    assert result.accrued_interest == Decimal("0")
    assert result.clean_price == Decimal("0")


def test_settlement_after_coupon_date_has_new_period_accrual():
    settlement = date(2024, 10, 1)
    maturity = date(2025, 1, 1)
    terms = make_terms(
        issue=date(2024, 1, 1),
        settlement=settlement,
        maturity=maturity,
        rate=Decimal("0.08"),
        frequency=Frequency.SEMIANNUAL,
        day_count=DayCountConvention.ACT_360,
    )
    snapshot = make_snapshot(
        date(2024, 1, 1),
        [
            (date(2024, 7, 1), Decimal("0.97")),
            (settlement, Decimal("0.95")),
            (maturity, Decimal("0.92")),
        ],
    )

    result = price_bond(terms, snapshot)
    expected_accrued = Decimal("1000") * Decimal("0.08") * Decimal(92) / Decimal(360)
    remaining_coupon = (
        Decimal("1000") * Decimal("0.08") * Decimal(184) / Decimal(360)
    )
    expected_dirty = (
        Decimal("1000") + remaining_coupon
    ) * Decimal("0.92") / Decimal("0.95")
    assert abs(result.accrued_interest - expected_accrued) < Decimal("1e-24")
    assert result.discounted_cash_flow_count == 1
    assert abs(result.dirty_price - expected_dirty) < Decimal("1e-24")
    assert result.dirty_price == result.clean_price + result.accrued_interest


def test_adjusted_coupon_payment_date_drives_settlement_inclusion_and_discounting():
    settlement = date(2024, 6, 30)
    maturity = date(2024, 12, 30)
    terms = BondTerms(
        instrument_id="ADJUSTED-PRICE",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.08"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=maturity,
        settlement_date=settlement,
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        business_day_convention="following",
        business_calendar="WEEKENDS_ONLY",
    )
    snapshot = make_snapshot(
        settlement,
        [
            (date(2024, 7, 1), Decimal("0.999")),
            (maturity, Decimal("0.95")),
        ],
    )

    result = price_bond(terms, snapshot)
    flows = generate_cashflows(terms)

    assert result.discounted_cash_flow_count == 2
    assert result.accrued_interest == Decimal("0")
    assert flows[0].contractual_payment_date == settlement
    assert flows[0].payment_date == date(2024, 7, 1)
    expected_dirty = (
        flows[0].total_cash_flow * Decimal("0.999")
        + flows[1].total_cash_flow * Decimal("0.95")
    )
    assert abs(result.dirty_price - expected_dirty) < Decimal("1e-24")

    adjusted_settlement_terms = terms.model_copy(
        update={"settlement_date": date(2024, 7, 1)}
    )
    after_payment = price_bond(adjusted_settlement_terms, snapshot)
    assert after_payment.discounted_cash_flow_count == 1
    assert abs(
        after_payment.accrued_interest
        - Decimal("1000") * Decimal("0.08") / Decimal(365)
    ) < Decimal("1e-24")


def test_market_snapshot_is_reusable_without_mutation():
    settlement = date(2024, 1, 1)
    maturity = date(2025, 1, 1)
    terms = make_terms(issue=settlement, maturity=maturity, settlement=settlement)
    snapshot = make_snapshot(settlement, [(maturity, Decimal("0.95"))])
    original_nodes = snapshot.curve.nodes
    original_version = snapshot.version

    first = price_bond(terms, snapshot)
    second = price_bond(terms, snapshot)

    assert first == second
    assert snapshot.curve.nodes is original_nodes
    assert snapshot.version == original_version
