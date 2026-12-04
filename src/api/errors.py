"""Consistent structured HTTP errors for request and domain failures."""

import logging
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.validation.errors import (
    BondXMarketDataError,
    BondXPricingError,
    BondXSolverError,
    BondXValidationError,
)


logger = logging.getLogger("bondx.api")


class BondTermSheetValidationFailure(Exception):
    """A domain term sheet failed validation after a valid API payload parsed."""

    def __init__(self, errors: list[dict[str, Any]]):
        self.errors = errors
        super().__init__("Bond term-sheet data is invalid.")


def _validation_details(errors: list[dict[str, Any]]) -> list[dict[str, str | None]]:
    details = []
    for error in errors:
        location = ".".join(str(part) for part in error.get("loc", ()))
        details.append(
            {
                "field": location or None,
                "message": str(error.get("msg", "invalid value")),
                "type": str(error.get("type", "validation_error")),
            }
        )
    return details


def _json_error(
    status_code: int,
    code: str,
    message: str,
    details: list[dict[str, str | None]] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {
                "code": code,
                "message": message,
                "details": details or [],
            }
        },
    )


async def request_validation_handler(
    _request: Request,
    error: RequestValidationError,
) -> JSONResponse:
    return _json_error(
        422,
        "request_validation_error",
        "Request data is invalid.",
        _validation_details(error.errors()),
    )


async def term_sheet_validation_handler(
    _request: Request,
    error: BondTermSheetValidationFailure,
) -> JSONResponse:
    return _json_error(
        422,
        "request_validation_error",
        "Bond term-sheet data is invalid.",
        _validation_details(error.errors),
    )


async def domain_error_handler(
    _request: Request,
    error: Exception,
) -> JSONResponse:
    if isinstance(error, BondXMarketDataError):
        return _json_error(
            422,
            "market_data_error",
            error.message,
            [{"field": error.field, "message": error.message, "type": None}],
        )
    if isinstance(error, BondXValidationError):
        return _json_error(
            422,
            "validation_error",
            error.message,
            [{"field": error.field, "message": error.message, "type": None}],
        )
    if isinstance(error, BondXPricingError):
        return _json_error(422, "pricing_error", str(error))
    if isinstance(error, BondXSolverError):
        return _json_error(422, "solver_error", str(error))
    raise TypeError(f"unsupported domain error: {type(error).__name__}")


async def http_error_handler(
    _request: Request,
    error: StarletteHTTPException,
) -> JSONResponse:
    detail = error.detail
    if isinstance(detail, dict):
        code = str(detail.get("code", "http_error"))
        message = str(detail.get("message", "The request could not be completed."))
        details = detail.get("details", [])
    else:
        code = "http_error"
        message = str(detail)
        details = []
    return _json_error(error.status_code, code, message, details)


async def unexpected_error_handler(
    _request: Request,
    error: Exception,
) -> JSONResponse:
    logger.exception("Unhandled BondX API exception", exc_info=error)
    return _json_error(
        500,
        "internal_error",
        "An unexpected internal error occurred.",
    )
