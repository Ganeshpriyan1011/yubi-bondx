from datetime import date
from decimal import Decimal

import pytest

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
from src.pricing.batch import (
    BatchPricingStatus,
    price_bonds_batch,
)
from src.pricing.engine import price_bond


def make_bond(
    instrument_id,
    *,
    currency="INR",
    maturity=date(2027, 1, 1),
    coupon=Decimal("0.05"),
    frequency=Frequency.SEMIANNUAL,
):
    return BondTerms(
        instrument_id=instrument_id,
        face_value=Decimal("1000"),
        currency=currency,
        coupon_rate=coupon,
        coupon_frequency=frequency if coupon else None,
        issue_date=date(2024, 1, 1),
        maturity_date=maturity,
        settlement_date=date(2024, 1, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
        compounding_convention=CompoundingConvention.SEMIANNUAL,
    )


def make_snapshot(last_year=2028):
    reference = date(2024, 1, 1)
    node_dates = [date(2024, 7, 1)] + [
        date(year, 1, 1) for year in range(2025, last_year + 1)
    ]
    nodes = tuple(
        CurveNode(
            maturity_date=node_date,
            value=Decimal(
                str(0.98 ** ((node_date - reference).days / 365))
            ),
        )
        for node_date in node_dates
    )
    curve = YieldCurve(
        curve_id="INR-TEST",
        version="v1",
        reference_date=reference,
        currency="INR",
        quote_type=CurveQuoteType.DISCOUNT_FACTOR,
        nodes=nodes,
    )
    return MarketDataSnapshot(
        snapshot_id="snapshot-test",
        version="v1",
        curve=curve,
    )


def test_batch_preserves_order_and_isolates_expected_row_errors():
    snapshot = make_snapshot()
    bonds = [
        make_bond("VALID-1"),
        make_bond("BAD-CURRENCY", currency="USD"),
        make_bond("OUT-OF-COVERAGE", maturity=date(2030, 1, 1)),
        make_bond(
            "ZERO-COUPON",
            coupon=Decimal("0"),
            frequency=None,
            maturity=date(2026, 1, 1),
        ),
    ]

    outcomes = price_bonds_batch((bond for bond in bonds), snapshot)

    assert len(outcomes) == len(bonds)
    assert [outcome.input_index for outcome in outcomes] == [0, 1, 2, 3]
    assert [outcome.instrument_id for outcome in outcomes] == [
        bond.instrument_id for bond in bonds
    ]
    assert [outcome.status for outcome in outcomes] == [
        BatchPricingStatus.SUCCESS,
        BatchPricingStatus.FAILURE,
        BatchPricingStatus.FAILURE,
        BatchPricingStatus.SUCCESS,
    ]
    assert outcomes[0].price_result == price_bond(bonds[0], snapshot)
    assert outcomes[1].error.code == "market_data.currency"
    assert outcomes[1].error.message
    assert outcomes[2].error.code == "market_data.curve_date"
    assert outcomes[2].error.message
    assert outcomes[3].price_result == price_bond(bonds[3], snapshot)
    assert all(
        (outcome.price_result is not None) != (outcome.error is not None)
        for outcome in outcomes
    )


def test_batch_reuses_snapshot_without_mutating_it():
    snapshot = make_snapshot()
    original_curve = snapshot.curve
    original_nodes = snapshot.curve.nodes
    original_version = snapshot.version
    bonds = [make_bond("REPEAT-1"), make_bond("REPEAT-2")]

    first = price_bonds_batch(bonds, snapshot)
    second = price_bonds_batch(bonds, snapshot)

    assert first == second
    assert snapshot.curve is original_curve
    assert snapshot.curve.nodes is original_nodes
    assert snapshot.version == original_version


def test_empty_batch_returns_no_outcomes():
    assert price_bonds_batch((), make_snapshot()) == ()


def test_unexpected_programming_errors_are_not_caught(monkeypatch):
    def fail_unexpectedly(*_args, **_kwargs):
        raise RuntimeError("unexpected failure")

    monkeypatch.setattr("src.pricing.batch.price_bond", fail_unexpectedly)
    with pytest.raises(RuntimeError, match="unexpected failure"):
        price_bonds_batch([make_bond("BROKEN")], make_snapshot())
