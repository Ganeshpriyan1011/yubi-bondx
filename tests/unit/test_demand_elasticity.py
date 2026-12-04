from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.demand.elasticity import (
    ConstantElasticityDemand,
    project_demand,
    project_demand_scenarios,
)
from src.validation.errors import BondXValidationError


def model(elasticity):
    return ConstantElasticityDemand(
        baseline_quantity=Decimal("1000"),
        reference_price=Decimal("100"),
        elasticity=Decimal(str(elasticity)),
    )


def test_zero_elasticity_keeps_quantity_constant():
    result = project_demand(model("0"), Decimal("150"))
    assert result.demand_quantity == Decimal("1000")
    assert result.absolute_quantity_change == 0
    assert result.percentage_quantity_change == 0


def test_negative_elasticity_reduces_demand_when_price_increases():
    result = project_demand(model("-1"), Decimal("125"))
    assert result.demand_quantity == Decimal("800")
    assert result.absolute_quantity_change == Decimal("-200")
    assert result.percentage_quantity_change == Decimal("-20")


def test_negative_elasticity_increases_demand_when_price_decreases():
    result = project_demand(model("-1"), Decimal("50"))
    assert result.demand_quantity == Decimal("2000")
    assert result.absolute_quantity_change == Decimal("1000")
    assert result.percentage_quantity_change == Decimal("100")


def test_positive_elasticity_reverses_the_usual_demand_response():
    result = project_demand(model("2"), Decimal("150"))
    assert result.demand_quantity == Decimal("2250")
    assert result.absolute_quantity_change == Decimal("1250")
    assert result.percentage_quantity_change == Decimal("125")


def test_scenario_batch_preserves_order_and_returns_independent_projections():
    results = project_demand_scenarios(
        model("-1"), (Decimal("80"), Decimal("100"), Decimal("125"))
    )
    assert [item.scenario_price for item in results] == [
        Decimal("80"),
        Decimal("100"),
        Decimal("125"),
    ]
    assert [item.demand_quantity for item in results] == [
        Decimal("1250"),
        Decimal("1000"),
        Decimal("800"),
    ]


@pytest.mark.parametrize(
    "baseline,reference,elasticity",
    [
        (Decimal("0"), Decimal("100"), Decimal("-1")),
        (Decimal("100"), Decimal("0"), Decimal("-1")),
        (Decimal("-1"), Decimal("100"), Decimal("-1")),
        (Decimal("100"), Decimal("100"), Decimal("NaN")),
    ],
)
def test_invalid_model_inputs_are_rejected(baseline, reference, elasticity):
    with pytest.raises(ValidationError):
        ConstantElasticityDemand(
            baseline_quantity=baseline,
            reference_price=reference,
            elasticity=elasticity,
        )


@pytest.mark.parametrize("price", [Decimal("0"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity")])
def test_invalid_scenario_price_is_rejected(price):
    with pytest.raises(BondXValidationError):
        project_demand(model("-1"), price)


@pytest.mark.parametrize("elasticity", [Decimal("1e10"), Decimal("-1e10")])
def test_empty_scenarios_and_extreme_non_finite_results_are_rejected(elasticity):
    with pytest.raises(BondXValidationError):
        project_demand_scenarios(model("-1"), ())
    extreme = ConstantElasticityDemand(
        baseline_quantity=Decimal("1"),
        reference_price=Decimal("1"),
        elasticity=elasticity,
    )
    with pytest.raises(BondXValidationError):
        project_demand(extreme, Decimal("2"))


def test_repeated_demand_projections_are_deterministic():
    demand_model = model("-0.8")
    assert project_demand_scenarios(
        demand_model, (Decimal("90"), Decimal("110"))
    ) == project_demand_scenarios(
        demand_model, (Decimal("90"), Decimal("110"))
    )
