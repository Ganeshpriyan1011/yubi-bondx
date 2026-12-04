"""Configurable constant-elasticity demand projections.

The model is an economic assumption and is not empirically calibrated by
BondX. It is intentionally independent of bond valuation and risk analytics.
"""

from dataclasses import dataclass
from decimal import Decimal, DecimalException, InvalidOperation, localcontext
from typing import Iterable, Union

from pydantic import BaseModel, ConfigDict, Field

from src.validation.errors import BondXValidationError


Numeric = Union[Decimal, int, float, str]


class ConstantElasticityDemand(BaseModel):
    """Baseline demand with signed price elasticity ``epsilon``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_quantity: Decimal = Field(gt=0, allow_inf_nan=False)
    reference_price: Decimal = Field(gt=0, allow_inf_nan=False)
    elasticity: Decimal = Field(allow_inf_nan=False)


@dataclass(frozen=True)
class DemandScenario:
    """Projection with signed quantity changes (units and percent)."""

    scenario_price: Decimal
    demand_quantity: Decimal
    absolute_quantity_change: Decimal
    percentage_quantity_change: Decimal


def _scenario_price(value: Numeric) -> Decimal:
    try:
        price = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as error:
        raise BondXValidationError(
            "scenario_price", "scenario price must be a positive finite number"
        ) from error
    if not price.is_finite() or price <= 0:
        raise BondXValidationError(
            "scenario_price", "scenario price must be positive and finite"
        )
    return price


def project_demand(
    model: ConstantElasticityDemand,
    scenario_price: Numeric,
) -> DemandScenario:
    """Project Q(P) = Q0 * (P/P0)^epsilon for one positive price."""
    price = _scenario_price(scenario_price)
    try:
        with localcontext() as context:
            context.prec = 34
            price_ratio = price / model.reference_price
            exponent = model.elasticity * price_ratio.ln()
            quantity = model.baseline_quantity * exponent.exp()
            if not quantity.is_finite() or quantity <= 0:
                raise BondXValidationError(
                    "demand_quantity",
                    "demand projection is outside the finite positive numeric range",
                )
            quantity_change = quantity - model.baseline_quantity
            percentage_change = (
                quantity_change / model.baseline_quantity * Decimal("100")
            )
    except DecimalException as error:
        raise BondXValidationError(
            "demand_quantity",
            "demand projection is outside the supported numeric range",
        ) from error
    if not quantity_change.is_finite() or not percentage_change.is_finite():
        raise BondXValidationError(
            "demand_quantity", "demand projection produced a non-finite result"
        )
    return DemandScenario(
        scenario_price=price,
        demand_quantity=quantity,
        absolute_quantity_change=quantity_change,
        percentage_quantity_change=percentage_change,
    )


def project_demand_scenarios(
    model: ConstantElasticityDemand,
    scenario_prices: Iterable[Numeric],
) -> tuple[DemandScenario, ...]:
    """Project multiple prices in input order; an empty scenario set is invalid."""
    scenarios = tuple(project_demand(model, price) for price in scenario_prices)
    if not scenarios:
        raise BondXValidationError(
            "scenario_prices", "at least one scenario price is required"
        )
    return scenarios
