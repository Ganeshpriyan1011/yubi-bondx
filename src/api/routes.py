"""HTTP routes delegating to the established BondX financial modules."""

from typing import Mapping

from fastapi import APIRouter, HTTPException, Request, status

from src.analytics.bond_risk import calculate_bond_risk
from src.analytics.sensitivity import analyze_yield_shocks
from src.demand.elasticity import ConstantElasticityDemand, project_demand_scenarios
from src.market_data.models import MarketDataSnapshot
from src.pricing.batch import (
    BatchPricingOutcome,
    BatchPricingStatus,
    price_bonds_batch,
)
from src.pricing.engine import PriceResult, price_bond
from src.pricing.yield_solver import MarketPriceType, yield_to_maturity
from src.validation.errors import BondXMarketDataError

from src.api.errors import BondTermSheetValidationFailure
from src.api.schemas import (
    BatchPricingItemResponse,
    BatchPricingRequest,
    BatchPricingResponse,
    BatchRowError,
    BondTermsRequest,
    DemandScenarioResponse,
    DemandScenariosRequest,
    DemandScenariosResponse,
    ErrorEnvelope,
    HealthResponse,
    PriceRequest,
    PriceResponse,
    QuoteBasis,
    RiskRequest,
    RiskResponse,
    SensitivityRequest,
    SensitivityResponse,
    SnapshotListResponse,
    SnapshotResponse,
    SnapshotSummary,
    YieldShockResponse,
    YieldToMaturityRequest,
    YieldToMaturityResponse,
)


router = APIRouter()


def _snapshot_index(request: Request) -> Mapping[str, MarketDataSnapshot]:
    return request.app.state.market_data_snapshots


def _get_snapshot(request: Request, snapshot_id: str) -> MarketDataSnapshot:
    try:
        return _snapshot_index(request)[snapshot_id]
    except KeyError as error:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "market_data_snapshot_not_found",
                "message": f"Market-data snapshot '{snapshot_id}' was not found.",
            },
        ) from error


def _price_response(result: PriceResult) -> PriceResponse:
    return PriceResponse.model_validate(result.__dict__)


def _validation_row_error(
    error: BondTermSheetValidationFailure,
) -> BatchRowError:
    entries = error.errors
    first = entries[0] if entries else {}
    field = ".".join(str(part) for part in first.get("loc", ()))
    message = str(first.get("msg", "Invalid bond term sheet."))
    return BatchRowError(
        code=f"validation.{field}" if field else "validation_error",
        message=message,
    )


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get(
    "/v1/market-data/snapshots",
    response_model=SnapshotListResponse,
)
def list_market_data_snapshots(request: Request) -> SnapshotListResponse:
    snapshots = sorted(
        _snapshot_index(request).values(),
        key=lambda item: item.snapshot_id,
    )
    return SnapshotListResponse(
        snapshots=tuple(
            SnapshotSummary(
                snapshot_id=snapshot.snapshot_id,
                version=snapshot.version,
                reference_date=snapshot.curve.reference_date,
                currency=snapshot.curve.currency,
                quote_type=snapshot.curve.quote_type,
                node_count=len(snapshot.curve.nodes),
            )
            for snapshot in snapshots
        )
    )


@router.get(
    "/v1/market-data/snapshots/{snapshot_id}",
    response_model=SnapshotResponse,
    responses={404: {"model": ErrorEnvelope}},
)
def inspect_market_data_snapshot(
    snapshot_id: str,
    request: Request,
) -> SnapshotResponse:
    snapshot = _get_snapshot(request, snapshot_id)
    curve = snapshot.curve
    return SnapshotResponse(
        snapshot_id=snapshot.snapshot_id,
        version=snapshot.version,
        curve_id=curve.curve_id,
        reference_date=curve.reference_date,
        currency=curve.currency,
        quote_type=curve.quote_type,
        interpolation=curve.interpolation,
        extrapolation=curve.extrapolation,
        nodes=tuple(
            {"maturity_date": node.maturity_date, "value": node.value}
            for node in curve.nodes
        ),
    )


@router.post(
    "/v1/pricing",
    response_model=PriceResponse,
    responses={404: {"model": ErrorEnvelope}, 422: {"model": ErrorEnvelope}},
)
def price_single_bond(
    body: PriceRequest,
    request: Request,
) -> PriceResponse:
    snapshot = _get_snapshot(request, body.market_data_snapshot_id)
    result = price_bond(
        body.bond.to_domain(),
        snapshot,
        settlement_date=body.settlement_date,
    )
    return _price_response(result)


@router.post(
    "/v1/yield-to-maturity",
    response_model=YieldToMaturityResponse,
    responses={422: {"model": ErrorEnvelope}},
)
def solve_yield(body: YieldToMaturityRequest) -> YieldToMaturityResponse:
    result = yield_to_maturity(
        body.bond.to_domain(),
        body.market_price,
        market_price_type=MarketPriceType(body.market_price_type.value),
        settlement_date=body.settlement_date,
    )
    return YieldToMaturityResponse(
        settlement_date=body.settlement_date or body.bond.settlement_date,
        annual_yield=result.annual_yield,
        dirty_price=result.dirty_price,
        accrued_interest=result.accrued_interest,
        clean_price=result.clean_price,
        market_price_type=QuoteBasis(result.market_price_type.value),
        iterations=result.iterations,
        log_price_residual=result.log_price_residual,
    )


@router.post(
    "/v1/risk",
    response_model=RiskResponse,
    responses={422: {"model": ErrorEnvelope}},
)
def risk_analytics(body: RiskRequest) -> RiskResponse:
    result = calculate_bond_risk(
        body.bond.to_domain(),
        body.annual_yield,
        settlement_date=body.settlement_date,
    )
    return RiskResponse(**result.__dict__)


@router.post(
    "/v1/sensitivity",
    response_model=SensitivityResponse,
    responses={422: {"model": ErrorEnvelope}},
)
def yield_sensitivity(body: SensitivityRequest) -> SensitivityResponse:
    result = analyze_yield_shocks(
        body.bond.to_domain(),
        body.base_yield,
        body.yield_shocks,
        settlement_date=body.settlement_date,
    )
    return SensitivityResponse(
        instrument_id=result.instrument_id,
        currency=result.currency,
        settlement_date=result.settlement_date,
        base_yield=result.base_yield,
        base_dirty_price=result.base_dirty_price,
        accrued_interest=result.accrued_interest,
        scenarios=tuple(
            YieldShockResponse(**scenario.__dict__)
            for scenario in result.scenarios
        ),
    )


@router.post(
    "/v1/pricing/batch",
    response_model=BatchPricingResponse,
    responses={404: {"model": ErrorEnvelope}, 422: {"model": ErrorEnvelope}},
)
def price_bond_batch(
    body: BatchPricingRequest,
    request: Request,
) -> BatchPricingResponse:
    snapshot = _get_snapshot(request, body.market_data_snapshot_id)
    outcomes: list[BatchPricingItemResponse | None] = [None] * len(body.bonds)
    valid_terms = []
    original_indices = []

    for original_index, bond_request in enumerate(body.bonds):
        try:
            terms = bond_request.to_domain()
        except BondTermSheetValidationFailure as error:
            outcomes[original_index] = BatchPricingItemResponse(
                input_index=original_index,
                instrument_id=bond_request.instrument_id,
                status=BatchPricingStatus.FAILURE,
                error=_validation_row_error(error),
            )
        else:
            valid_terms.append(terms)
            original_indices.append(original_index)

    batch_outcomes = price_bonds_batch(valid_terms, snapshot)
    for outcome in batch_outcomes:
        original_index = original_indices[outcome.input_index]
        outcomes[original_index] = _batch_item_response(
            outcome,
            original_index,
        )

    if any(outcome is None for outcome in outcomes):
        raise RuntimeError("batch response did not produce one outcome per input")
    return BatchPricingResponse(
        outcomes=tuple(outcome for outcome in outcomes if outcome is not None)
    )


def _batch_item_response(
    outcome: BatchPricingOutcome,
    original_index: int,
) -> BatchPricingItemResponse:
    return BatchPricingItemResponse(
        input_index=original_index,
        instrument_id=outcome.instrument_id,
        status=outcome.status,
        price_result=(
            _price_response(outcome.price_result)
            if outcome.price_result is not None
            else None
        ),
        error=(
            BatchRowError(
                code=outcome.error.code,
                message=outcome.error.message,
            )
            if outcome.error is not None
            else None
        ),
    )


@router.post(
    "/v1/demand/scenarios",
    response_model=DemandScenariosResponse,
    responses={422: {"model": ErrorEnvelope}},
)
def demand_scenarios(body: DemandScenariosRequest) -> DemandScenariosResponse:
    model = ConstantElasticityDemand(
        baseline_quantity=body.baseline_quantity,
        reference_price=body.reference_price,
        elasticity=body.elasticity,
    )
    results = project_demand_scenarios(model, body.scenario_prices)
    return DemandScenariosResponse(
        scenarios=tuple(
            DemandScenarioResponse(**scenario.__dict__)
            for scenario in results
        )
    )
