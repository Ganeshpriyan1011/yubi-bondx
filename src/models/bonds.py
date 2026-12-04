from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.validation.errors import BondXValidationError


class DayCountConvention(str, Enum):
    ACT_ACT_ISDA = "ACT_ACT_ISDA"
    ACT_360 = "ACT_360"
    ACT_365_FIXED = "ACT_365_FIXED"
    THIRTY_360_US = "30_360_US"


class Frequency(str, Enum):
    ANNUAL = "annual"
    SEMIANNUAL = "semiannual"
    QUARTERLY = "quarterly"
    MONTHLY = "monthly"


class BusinessDayConvention(str, Enum):
    UNADJUSTED = "unadjusted"
    FOLLOWING = "following"
    MODIFIED_FOLLOWING = "modified_following"
    PRECEDING = "preceding"


class CompoundingConvention(str, Enum):
    ANNUAL = "annual"
    SEMIANNUAL = "semiannual"
    QUARTERLY = "quarterly"
    MONTHLY = "monthly"
    CONTINUOUS = "continuous"


FREQUENCY_PERIODS = {
    Frequency.ANNUAL: 1,
    Frequency.SEMIANNUAL: 2,
    Frequency.QUARTERLY: 4,
    Frequency.MONTHLY: 12,
}


class BondTerms(BaseModel):
    """Validated contractual bond terms.

    ``last_coupon_date`` denotes the last scheduled coupon before maturity when
    supplied earlier than maturity; maturity remains a coupon date so any final
    stub coupon is paid with redemption.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    instrument_id: str = Field(min_length=1)
    face_value: Decimal = Field(gt=0, allow_inf_nan=False)
    currency: str = Field(min_length=3, max_length=3)
    coupon_rate: Decimal = Field(ge=0, allow_inf_nan=False)
    coupon_frequency: Optional[Frequency] = None
    issue_date: date
    maturity_date: date
    settlement_date: date
    first_coupon_date: Optional[date] = None
    last_coupon_date: Optional[date] = None
    end_of_month: bool = True
    day_count_convention: DayCountConvention
    yield_day_count_convention: Optional[DayCountConvention] = None
    business_day_convention: BusinessDayConvention = BusinessDayConvention.UNADJUSTED
    business_calendar: str = "NONE"
    redemption_value: Optional[Decimal] = Field(default=None, gt=0, allow_inf_nan=False)
    compounding_convention: CompoundingConvention = CompoundingConvention.SEMIANNUAL

    @model_validator(mode="after")
    def validate_contract(self) -> "BondTerms":
        if not self.instrument_id.strip():
            raise BondXValidationError("instrument_id", "instrument ID cannot be blank")
        if self.currency.upper() != self.currency:
            raise BondXValidationError("currency", "currency must be uppercase")
        if not self.currency.isalpha():
            raise BondXValidationError(
                "currency", "currency must contain three alphabetic characters"
            )
        if self.maturity_date <= self.issue_date:
            raise BondXValidationError(
                "maturity_date", "maturity date must be after issue date"
            )
        if self.settlement_date < self.issue_date:
            raise BondXValidationError(
                "settlement_date", "settlement date cannot precede issue date"
            )
        if self.settlement_date > self.maturity_date:
            raise BondXValidationError(
                "settlement_date", "settlement date cannot be after maturity date"
            )
        if self.coupon_rate > 0 and self.coupon_frequency is None:
            raise BondXValidationError(
                "coupon_frequency",
                "coupon_frequency is required for a positive coupon rate",
            )
        if self.coupon_rate == 0 and self.coupon_frequency is None:
            # Zero-coupon bonds are represented by a missing frequency.
            pass
        if self.first_coupon_date is not None:
            if not (self.issue_date < self.first_coupon_date <= self.maturity_date):
                raise BondXValidationError(
                    "first_coupon_date",
                    "first coupon date must be after issue and no later than maturity",
                )
        if self.last_coupon_date is not None:
            if not (self.issue_date < self.last_coupon_date <= self.maturity_date):
                raise BondXValidationError(
                    "last_coupon_date",
                    "last coupon date must be after issue and no later than maturity",
                )
        if (
            self.first_coupon_date is not None
            and self.last_coupon_date is not None
            and self.last_coupon_date < self.first_coupon_date
        ):
            raise BondXValidationError(
                "last_coupon_date",
                "last coupon date cannot precede first coupon date",
            )
        if self.business_calendar.upper() not in {"NONE", "WEEKENDS_ONLY"}:
            raise BondXValidationError(
                "business_calendar",
                "unsupported business calendar; use NONE or WEEKENDS_ONLY",
            )
        if (
            self.business_day_convention != BusinessDayConvention.UNADJUSTED
            and self.business_calendar.upper() == "NONE"
        ):
            raise BondXValidationError(
                "business_calendar",
                "a business calendar is required for adjusted payment dates",
            )
        return self

    @property
    def effective_redemption(self) -> Decimal:
        return (
            self.redemption_value
            if self.redemption_value is not None
            else self.face_value
        )

    @property
    def effective_yield_day_count_convention(self) -> DayCountConvention:
        return self.yield_day_count_convention or self.day_count_convention
