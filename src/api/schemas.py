"""Explicit API request and response models."""

from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Annotated, Optional

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationError,
    WithJsonSchema,
)

from src.api.errors import BondTermSheetValidationFailure
from src.models.bonds import (
    BondTerms,
    BusinessDayConvention,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)
from src.pricing.batch import BatchPricingStatus
from src.market_data.models import (
    CurveInterpolation,
    CurveQuoteType,
    ExtrapolationPolicy,
)


def _parse_decimal(value: object) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise ValueError("financial values must be supplied as decimal strings")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, str):
        try:
            result = Decimal(value)
        except InvalidOperation as error:
            raise ValueError("value must be a valid decimal string") from error
    else:
        raise ValueError("value must be a decimal string")
    if not result.is_finite():
        raise ValueError("value must be finite")
    return result


def _serialize_decimal(value: Decimal) -> str:
    return str(value)


DecimalString = Annotated[
    Decimal,
    BeforeValidator(_parse_decimal, json_schema_input_type=str),
    PlainSerializer(_serialize_decimal, return_type=str, when_used="json"),
    WithJsonSchema({"type": "string", "format": "decimal"}, mode="validation"),
    WithJsonSchema({"type": "string", "format": "decimal"}, mode="serialization"),
]
PositiveDecimal = Annotated[DecimalString, Field(gt=0)]
NonNegativeDecimal = Annotated[DecimalString, Field(ge=0)]


class APIModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BondTermsRequest(APIModel):
    """Public term-sheet DTO; financial decimal inputs should be strings."""

    instrument_id: str = Field(min_length=1)
    face_value: PositiveDecimal = Field(
        description="Face value in currency units per instrument."
    )
    currency: str = Field(min_length=3, max_length=3)
    coupon_rate: NonNegativeDecimal = Field(
        description="Annual coupon rate as a decimal; for example, 0.05 means 5%."
    )
    coupon_frequency: Optional[Frequency] = None
    issue_date: date
    maturity_date: date
    settlement_date: date
    first_coupon_date: Optional[date] = None
    last_coupon_date: Optional[date] = None
    end_of_month: bool = True
    day_count_convention: DayCountConvention = Field(
        description="Contractual coupon accrual day-count convention."
    )
    yield_day_count_convention: Optional[DayCountConvention] = Field(
        default=None,
        description=(
            "YTM and risk time basis; defaults to day_count_convention when omitted."
        ),
    )
    business_day_convention: BusinessDayConvention = BusinessDayConvention.UNADJUSTED
    business_calendar: str = "NONE"
    redemption_value: Optional[PositiveDecimal] = None
    compounding_convention: CompoundingConvention = Field(
        default=CompoundingConvention.SEMIANNUAL,
        description="YTM and yield-risk compounding convention.",
    )

    def to_domain(self) -> BondTerms:
        try:
            return BondTerms.model_validate(self.model_dump())
        except ValidationError as error:
            raise BondTermSheetValidationFailure(error.errors()) from error


class QuoteBasis(str, Enum):
    DIRTY = "dirty"
    CLEAN = "clean"


class PriceRequest(APIModel):
    bond: BondTermsRequest
    market_data_snapshot_id: str = Field(
        min_length=1,
        description="Explicit ID of a loaded immutable market-data snapshot.",
    )
    settlement_date: Optional[date] = None


class YieldToMaturityRequest(APIModel):
    bond: BondTermsRequest
    market_price: PositiveDecimal = Field(
        description="Market quote in currency units per instrument."
    )
    market_price_type: QuoteBasis = Field(
        default=QuoteBasis.DIRTY,
        description="Whether market_price is a clean or dirty quote.",
    )
    settlement_date: Optional[date] = None


class RiskRequest(APIModel):
    bond: BondTermsRequest
    annual_yield: DecimalString = Field(
        description="Annual yield as a decimal under the bond compounding convention."
    )
    settlement_date: Optional[date] = None


class SensitivityRequest(APIModel):
    bond: BondTermsRequest
    base_yield: DecimalString = Field(
        description="Base annual yield as a decimal."
    )
    yield_shocks: tuple[DecimalString, ...] = Field(
        min_length=1,
        description=(
            "Ordered absolute annual-yield changes as decimals; 0.001 is 10bp."
        ),
    )
    settlement_date: Optional[date] = None


class BatchPricingRequest(APIModel):
    bonds: tuple[BondTermsRequest, ...]
    market_data_snapshot_id: str = Field(min_length=1)


class DemandScenariosRequest(APIModel):
    baseline_quantity: PositiveDecimal
    reference_price: PositiveDecimal
    elasticity: DecimalString
    scenario_prices: tuple[PositiveDecimal, ...] = Field(min_length=1)


class ErrorDetail(APIModel):
    field: Optional[str] = None
    message: str
    type: Optional[str] = None


class ErrorBody(APIModel):
    code: str
    message: str
    details: tuple[ErrorDetail, ...] = ()


class ErrorEnvelope(APIModel):
    error: ErrorBody


class HealthResponse(APIModel):
    status: str


class SnapshotSummary(APIModel):
    snapshot_id: str
    version: str
    reference_date: date
    currency: str
    quote_type: CurveQuoteType
    node_count: int


class SnapshotListResponse(APIModel):
    snapshots: tuple[SnapshotSummary, ...]


class CurveNodeResponse(APIModel):
    maturity_date: date
    value: DecimalString


class SnapshotResponse(APIModel):
    snapshot_id: str
    version: str
    curve_id: str
    reference_date: date
    currency: str
    quote_type: CurveQuoteType
    interpolation: CurveInterpolation
    extrapolation: ExtrapolationPolicy
    nodes: tuple[CurveNodeResponse, ...]


class PriceResponse(APIModel):
    instrument_id: str
    currency: str
    settlement_date: date
    dirty_price: DecimalString
    accrued_interest: DecimalString
    clean_price: DecimalString
    discounted_cash_flow_count: int
    market_data_snapshot_id: str


class YieldToMaturityResponse(APIModel):
    settlement_date: date
    annual_yield: DecimalString
    dirty_price: DecimalString
    accrued_interest: DecimalString
    clean_price: DecimalString
    market_price_type: QuoteBasis
    iterations: int
    log_price_residual: DecimalString


class RiskResponse(APIModel):
    instrument_id: str
    currency: str
    settlement_date: date
    annual_yield: DecimalString
    dirty_price: DecimalString
    accrued_interest: DecimalString
    macaulay_duration_years: DecimalString
    modified_duration_years: DecimalString
    convexity_years_squared: DecimalString
    dv01: DecimalString = Field(
        description=(
            "Positive approximate dirty-price loss in currency units per "
            "instrument for a one-basis-point yield increase."
        )
    )


class YieldShockResponse(APIModel):
    yield_shock: DecimalString
    scenario_yield: DecimalString
    dirty_price: DecimalString = Field(
        description="Repriced dirty value in currency units per instrument."
    )
    price_change: DecimalString = Field(
        description="Signed scenario-minus-base dirty-price change."
    )
    percentage_price_change: DecimalString = Field(
        description="Signed price change in percent, not as a decimal fraction."
    )
    duration_price_change: DecimalString = Field(
        description="Signed duration-based dirty-price approximation."
    )
    duration_convexity_price_change: DecimalString = Field(
        description="Signed duration-plus-convexity dirty-price approximation."
    )


class SensitivityResponse(APIModel):
    instrument_id: str
    currency: str
    settlement_date: date
    base_yield: DecimalString
    base_dirty_price: DecimalString = Field(
        description="Base dirty value in currency units per instrument."
    )
    accrued_interest: DecimalString = Field(
        description="Contractual accrued interest, held fixed across yield shocks."
    )
    scenarios: tuple[YieldShockResponse, ...]


class BatchRowError(APIModel):
    code: str
    message: str


class BatchPricingItemResponse(APIModel):
    input_index: int
    instrument_id: str
    status: BatchPricingStatus
    price_result: Optional[PriceResponse] = None
    error: Optional[BatchRowError] = None


class BatchPricingResponse(APIModel):
    outcomes: tuple[BatchPricingItemResponse, ...]


class DemandScenarioResponse(APIModel):
    scenario_price: DecimalString
    demand_quantity: DecimalString
    absolute_quantity_change: DecimalString = Field(
        description="Signed quantity change in the same units as baseline_quantity."
    )
    percentage_quantity_change: DecimalString = Field(
        description="Signed percentage change in percent, not as a decimal fraction."
    )


class DemandScenariosResponse(APIModel):
    scenarios: tuple[DemandScenarioResponse, ...]
