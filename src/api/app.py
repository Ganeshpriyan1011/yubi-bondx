"""FastAPI application factory and global exception handling."""

from types import MappingProxyType
from typing import Mapping, Optional

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api.errors import (
    BondTermSheetValidationFailure,
    domain_error_handler,
    http_error_handler,
    request_validation_handler,
    term_sheet_validation_handler,
    unexpected_error_handler,
)
from src.api.routes import router
from src.market_data.models import MarketDataSnapshot
from src.validation.errors import (
    BondXMarketDataError,
    BondXPricingError,
    BondXSolverError,
    BondXValidationError,
)


def create_app(
    market_data_snapshots: Optional[Mapping[str, MarketDataSnapshot]] = None,
) -> FastAPI:
    if market_data_snapshots is None:
        from src.api.sample_data import SAMPLE_SNAPSHOT

        snapshots = {SAMPLE_SNAPSHOT.snapshot_id: SAMPLE_SNAPSHOT}
    else:
        snapshots = dict(market_data_snapshots)
    for snapshot_id, snapshot in snapshots.items():
        if snapshot_id != snapshot.snapshot_id:
            raise ValueError("snapshot registry key must match snapshot ID")

    application = FastAPI(
        title="BondX Pricing and Analytics API",
        description=(
            "Offline-capable API for deterministic bond pricing, yield, risk, "
            "sensitivity, batch pricing, and configurable demand scenarios.\n\n"
            "### Financial conventions\n"
            "- Monetary values are currency units per instrument, not per 100 face. "
            "JSON monetary values and rates are decimal strings.\n"
            "- Pricing returns both dirty and clean values; dirty = clean + accrued "
            "interest. YTM quote basis is explicitly `clean` or `dirty`.\n"
            "- Coupon accrual uses `day_count_convention`; YTM and yield-risk time "
            "fractions use `yield_day_count_convention` when supplied, otherwise "
            "the coupon convention. Yield compounding follows the bond terms.\n"
            "- Curves use continuously compounded zero rates with ACT/365 Fixed "
            "curve time, or discount-factor nodes. Interpolation is linear in the "
            "declared quote space; extrapolation is disabled.\n"
            "- Risk duration is in years, convexity in years squared, and DV01 is "
            "a positive approximate dirty-price loss per one-basis-point increase.\n"
            "- Sensitivity reprices dirty values; accrued interest stays fixed. "
            "Price changes are signed scenario-minus-base values, and percentage "
            "changes are reported in percent rather than decimal fractions.\n"
            "- The bundled calendar supports weekends only; public holidays are "
            "not modeled. Demand elasticity is a configurable assumption, not a "
            "calibrated market estimate."
        ),
        version="1.0.0",
    )
    application.state.market_data_snapshots = MappingProxyType(snapshots)
    application.include_router(router)
    application.add_exception_handler(
        RequestValidationError,
        request_validation_handler,
    )
    application.add_exception_handler(
        BondTermSheetValidationFailure,
        term_sheet_validation_handler,
    )
    for exception_type in (
        BondXMarketDataError,
        BondXValidationError,
        BondXPricingError,
        BondXSolverError,
    ):
        application.add_exception_handler(exception_type, domain_error_handler)
    application.add_exception_handler(StarletteHTTPException, http_error_handler)
    application.add_exception_handler(Exception, unexpected_error_handler)
    return application


app = create_app()
