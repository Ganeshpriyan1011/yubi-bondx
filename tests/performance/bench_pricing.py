"""Explicitly invoked pytest-benchmark workloads; not collected by normal pytest."""

from decimal import Decimal

import pytest

from src.analytics.bond_risk import calculate_bond_risk
from src.analytics.sensitivity import analyze_yield_shocks
from src.cashflows.cashflows import generate_cashflows
from src.demand.elasticity import project_demand_scenarios
from src.pricing.batch import price_bonds_batch
from src.pricing.engine import price_bond
from src.pricing.yield_solver import yield_to_maturity
from tests.performance.workloads import benchmark_demand_inputs, benchmark_workloads


@pytest.fixture(scope="module")
def workloads():
    return benchmark_workloads()


def test_benchmark_single_bond_dirty_and_clean_pricing(benchmark, workloads):
    bond = workloads["bonds"][0]
    result = benchmark(price_bond, bond, workloads["snapshot"])
    assert result.dirty_price.is_finite()
    assert result.clean_price == result.dirty_price - result.accrued_interest


def test_benchmark_ytm_solver(benchmark, workloads):
    bond = workloads["bonds"][0]
    market_price = price_bond(bond, workloads["snapshot"]).dirty_price
    result = benchmark(yield_to_maturity, bond, market_price)
    assert result.annual_yield.is_finite()


def test_benchmark_bond_risk_analytics(benchmark, workloads):
    bond = workloads["bonds"][100]
    result = benchmark(calculate_bond_risk, bond, Decimal("0.045"))
    assert result.dirty_price.is_finite()


def test_benchmark_yield_sensitivity(benchmark, workloads):
    bond = workloads["bonds"][100]
    result = benchmark(
        analyze_yield_shocks,
        bond,
        Decimal("0.045"),
        (Decimal("-0.0025"), Decimal("0.0025"), Decimal("0.01")),
    )
    assert len(result.scenarios) == 3


def test_benchmark_demand_scenarios(benchmark, workloads):
    demand, prices = workloads["demand"]
    result = benchmark(project_demand_scenarios, demand, prices)
    assert len(result) == len(prices)


@pytest.mark.parametrize("portfolio_size", (1, 10, 100, 1000))
def test_benchmark_batch_pricing(benchmark, workloads, portfolio_size):
    bonds = workloads["bonds"][:portfolio_size]
    results = benchmark(
        price_bonds_batch,
        bonds,
        workloads["snapshot"],
    )
    assert len(results) == portfolio_size
    assert all(item.status.value == "success" for item in results)
