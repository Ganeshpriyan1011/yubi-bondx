"""Runtime-generated synthetic workloads for standalone performance tests."""

from datetime import date, timedelta
from decimal import Decimal
import math
from typing import Dict, Tuple

from src.demand.elasticity import ConstantElasticityDemand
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


REFERENCE_DATE = date(2024, 1, 1)
SETTLEMENT_DATE = date(2024, 4, 15)


def synthetic_snapshot(last_year: int = 2055) -> MarketDataSnapshot:
    node_dates = [date(2024, 2, 1)] + [
        date(year, 1, 1) for year in range(2025, last_year + 1)
    ]
    nodes = tuple(
        CurveNode(
            maturity_date=node_date,
            value=Decimal(
                str(
                    math.exp(
                        -0.035
                        * (node_date - REFERENCE_DATE).days
                        / 365
                    )
                )
            ),
        )
        for node_date in node_dates
    )
    curve = YieldCurve(
        curve_id="SYNTHETIC-INR",
        version="benchmark-v1",
        reference_date=REFERENCE_DATE,
        currency="INR",
        quote_type=CurveQuoteType.DISCOUNT_FACTOR,
        nodes=nodes,
    )
    return MarketDataSnapshot(
        snapshot_id="synthetic-benchmark-snapshot",
        version="benchmark-v1",
        curve=curve,
    )


def synthetic_portfolio(size: int) -> Tuple[BondTerms, ...]:
    if size < 0:
        raise ValueError("portfolio size cannot be negative")

    frequencies = tuple(Frequency)
    day_counts = tuple(DayCountConvention)
    compounding = tuple(CompoundingConvention)
    bonds = []
    for index in range(size):
        years = 1 + index % 30
        maturity = date(REFERENCE_DATE.year + years, 1, 1)
        frequency = frequencies[index % len(frequencies)]
        first_coupon = (
            date(2024, 8, 15)
            if index % 3 == 1
            else None
        )
        last_coupon = (
            maturity - timedelta(days=20)
            if index % 5 == 2
            else None
        )
        bonds.append(
            BondTerms(
                instrument_id=f"SYNTH-{index:06d}",
                face_value=Decimal("1000"),
                currency="INR",
                coupon_rate=Decimal(str(0.02 + (index % 9) * 0.01)),
                coupon_frequency=frequency,
                issue_date=REFERENCE_DATE,
                maturity_date=maturity,
                settlement_date=SETTLEMENT_DATE,
                first_coupon_date=first_coupon,
                last_coupon_date=last_coupon,
                day_count_convention=day_counts[index % len(day_counts)],
                compounding_convention=compounding[index % len(compounding)],
            )
        )
    return tuple(bonds)


def benchmark_demand_inputs(scenario_count: int = 250):
    demand = ConstantElasticityDemand(
        baseline_quantity=Decimal("100000"),
        reference_price=Decimal("100"),
        elasticity=Decimal("-0.8"),
    )
    prices = tuple(
        Decimal("50") + Decimal(index) / Decimal("5")
        for index in range(scenario_count)
    )
    return demand, prices


def benchmark_workloads() -> Dict[str, object]:
    snapshot = synthetic_snapshot()
    bonds = synthetic_portfolio(1000)
    return {
        "snapshot": snapshot,
        "bonds": bonds,
        "demand": benchmark_demand_inputs(),
    }
