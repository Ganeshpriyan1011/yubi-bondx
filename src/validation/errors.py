from typing import Any, Optional


class BondXValidationError(ValueError):
    def __init__(self, field: str, message: str, value: Optional[Any] = None):
        self.field = field
        self.message = message
        self.value = value
        super().__init__(f"{field}: {message}")


class BondXMarketDataError(BondXValidationError):
    pass


class BondXPricingError(ValueError):
    pass


class BondXSolverError(RuntimeError):
    def __init__(self, message: str):
        super().__init__(message)
