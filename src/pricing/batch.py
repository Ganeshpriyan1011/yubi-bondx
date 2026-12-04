"""Sequential batch pricing with isolated, explicit row outcomes."""

from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Optional

from src.market_data.models import MarketDataSnapshot
from src.models.bonds import BondTerms
from src.pricing.engine import PriceResult, price_bond
from src.validation.errors import (
    BondXMarketDataError,
    BondXPricingError,
    BondXValidationError,
)


class BatchPricingStatus(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"


@dataclass(frozen=True)
class BatchPricingError:
    code: str
    message: str


@dataclass(frozen=True)
class BatchPricingOutcome:
    input_index: int
    instrument_id: str
    status: BatchPricingStatus
    price_result: Optional[PriceResult] = None
    error: Optional[BatchPricingError] = None

    def __post_init__(self) -> None:
        has_result = self.price_result is not None
        has_error = self.error is not None
        if self.status == BatchPricingStatus.SUCCESS:
            if not has_result or has_error:
                raise ValueError("successful outcome requires only a price result")
        elif has_result or not has_error:
            raise ValueError("failed outcome requires only an error")


def _error_for(error: Exception) -> BatchPricingError:
    if isinstance(error, BondXMarketDataError):
        return BatchPricingError(
            code=f"market_data.{error.field}",
            message=error.message,
        )
    if isinstance(error, BondXValidationError):
        return BatchPricingError(
            code=f"validation.{error.field}",
            message=error.message,
        )
    if isinstance(error, BondXPricingError):
        return BatchPricingError(
            code="pricing_error",
            message=str(error),
        )
    raise TypeError(f"unsupported row error type: {type(error).__name__}")


def price_bonds_batch(
    instruments: Iterable[BondTerms],
    market_data: MarketDataSnapshot,
) -> tuple[BatchPricingOutcome, ...]:
    """Price instruments sequentially against one immutable market snapshot.

    ``instruments`` must contain prevalidated ``BondTerms`` instances; raw
    term-sheet mappings are not accepted or coerced.

    Expected domain failures are represented on their input row. Unexpected
    exceptions are deliberately not caught, so programming errors remain
    visible to the caller.
    """
    outcomes = []
    for input_index, terms in enumerate(instruments):
        try:
            result = price_bond(terms, market_data)
        except (BondXMarketDataError, BondXValidationError, BondXPricingError) as error:
            outcomes.append(
                BatchPricingOutcome(
                    input_index=input_index,
                    instrument_id=terms.instrument_id,
                    status=BatchPricingStatus.FAILURE,
                    error=_error_for(error),
                )
            )
        else:
            outcomes.append(
                BatchPricingOutcome(
                    input_index=input_index,
                    instrument_id=terms.instrument_id,
                    status=BatchPricingStatus.SUCCESS,
                    price_result=result,
                )
            )
    return tuple(outcomes)
