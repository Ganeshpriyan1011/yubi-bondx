"""Curve node types and immutable market-data snapshots."""

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.validation.errors import BondXMarketDataError


class CurveQuoteType(str, Enum):
    CONTINUOUS_ZERO_RATE = "continuous_zero_rate"
    DISCOUNT_FACTOR = "discount_factor"


class CurveInterpolation(str, Enum):
    LINEAR = "linear"


class ExtrapolationPolicy(str, Enum):
    NONE = "none"


class CurveNode(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    maturity_date: date
    value: Decimal = Field(allow_inf_nan=False)


class YieldCurve(BaseModel):
    """Single-currency curve with explicit quote and interpolation conventions.

    Zero rates are annual, continuously compounded rates. Their time basis is
    ACT/365 Fixed from ``reference_date`` and interpolation is linear in rates.
    Discount-factor nodes are interpolated linearly in discount-factor space.
    No extrapolation is permitted. ``DF(reference_date)`` is exactly one.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    curve_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    reference_date: date
    currency: str = Field(min_length=3, max_length=3)
    quote_type: CurveQuoteType
    nodes: Tuple[CurveNode, ...] = Field(min_length=1)
    interpolation: CurveInterpolation = CurveInterpolation.LINEAR
    extrapolation: ExtrapolationPolicy = ExtrapolationPolicy.NONE

    @model_validator(mode="after")
    def validate_curve(self) -> "YieldCurve":
        if self.currency.upper() != self.currency or not self.currency.isalpha():
            raise BondXMarketDataError(
                "currency", "curve currency must be three uppercase letters"
            )
        dates = tuple(node.maturity_date for node in self.nodes)
        if any(node_date <= self.reference_date for node_date in dates):
            raise BondXMarketDataError(
                "nodes", "curve nodes must be later than the reference date"
            )
        if dates != tuple(sorted(dates)):
            raise BondXMarketDataError(
                "nodes", "curve nodes must be ordered by increasing maturity date"
            )
        if len(set(dates)) != len(dates):
            raise BondXMarketDataError("nodes", "duplicate curve maturity dates")
        if self.quote_type == CurveQuoteType.DISCOUNT_FACTOR:
            if any(node.value <= 0 for node in self.nodes):
                raise BondXMarketDataError(
                    "nodes", "discount factors must be positive and finite"
                )
        return self


class MarketDataSnapshot(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    curve: YieldCurve
