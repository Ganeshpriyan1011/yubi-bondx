"""Deterministic generators and canonical identities for synthetic validation."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import hashlib
import json
import math
import random
from typing import Any, Mapping

from src.market_data.models import (
    CurveNode,
    CurveQuoteType,
    MarketDataSnapshot,
    YieldCurve,
)
from src.models.bonds import (
    BondTerms,
    BusinessDayConvention,
    CompoundingConvention,
    DayCountConvention,
    Frequency,
)


GENERATION_SEED = 20261204
DEFAULT_CURVE_COUNT = 96
DEFAULT_VALID_CASE_COUNT = 1200
DEFAULT_DEVELOPMENT_FRACTION = 0.8
SUPPORTED_CURRENCIES = ("INR", "USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF")
_FREQUENCY_MONTHS = {
    Frequency.ANNUAL: 12,
    Frequency.SEMIANNUAL: 6,
    Frequency.QUARTERLY: 3,
    Frequency.MONTHLY: 1,
}
_CURVE_STEPS_MONTHS = (1, 3, 6, 12)
_CURVE_SHAPES = ("flat", "upward", "downward", "humped")
_CURVE_LAST_DATE = date(2090, 1, 1)


@dataclass(frozen=True)
class BondMarketCase:
    terms: BondTerms
    snapshot: MarketDataSnapshot
    generation_index: int


def _decimal_key(value: Decimal | None) -> str | None:
    if value is None:
        return None
    normalized = value.normalize()
    return "0" if normalized == 0 else format(normalized, "f")


def economic_bond_key(terms: BondTerms) -> tuple[str | None, ...]:
    """Canonical economic terms; identifier and descriptive metadata are omitted."""
    return (
        _decimal_key(terms.face_value),
        terms.currency,
        _decimal_key(terms.coupon_rate),
        terms.coupon_frequency.value if terms.coupon_frequency else None,
        terms.issue_date.isoformat(),
        terms.maturity_date.isoformat(),
        terms.settlement_date.isoformat(),
        terms.first_coupon_date.isoformat() if terms.first_coupon_date else None,
        terms.last_coupon_date.isoformat() if terms.last_coupon_date else None,
        terms.end_of_month,
        terms.day_count_convention.value,
        (
            terms.yield_day_count_convention.value
            if terms.yield_day_count_convention
            else None
        ),
        terms.business_day_convention.value,
        terms.business_calendar.upper(),
        _decimal_key(terms.effective_redemption),
        terms.compounding_convention.value,
    )


def economic_curve_key(curve: YieldCurve) -> tuple[Any, ...]:
    """Canonical curve inputs; curve ID and version are not economic fields."""
    return (
        curve.reference_date.isoformat(),
        curve.currency,
        curve.quote_type.value,
        curve.interpolation.value,
        curve.extrapolation.value,
        tuple(
            (node.maturity_date.isoformat(), _decimal_key(node.value))
            for node in curve.nodes
        ),
    )


def _configuration_hash(value: Any) -> str:
    payload = json.dumps(value, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def economic_bond_hash(terms: BondTerms) -> str:
    return _configuration_hash(economic_bond_key(terms))


def economic_curve_hash(curve: YieldCurve) -> str:
    return _configuration_hash(economic_curve_key(curve))


def economic_bond_curve_hash(case: BondMarketCase) -> str:
    return _configuration_hash(
        (
            economic_bond_key(case.terms),
            economic_curve_hash(case.snapshot.curve),
        )
    )


def configuration_counts(cases: tuple[BondMarketCase, ...]) -> dict[str, int | float]:
    bond_hashes = set()
    curve_hashes = set()
    combination_hashes = set()
    curve_hash_by_object = {}
    for case in cases:
        bond_key = economic_bond_key(case.terms)
        bond_hash = _configuration_hash(bond_key)
        curve = case.snapshot.curve
        curve_hash = curve_hash_by_object.get(id(curve))
        if curve_hash is None:
            curve_hash = economic_curve_hash(curve)
            curve_hash_by_object[id(curve)] = curve_hash
        bond_hashes.add(bond_hash)
        curve_hashes.add(curve_hash)
        combination_hashes.add(_configuration_hash((bond_key, curve_hash)))
    record_count = len(cases)
    return {
        "records": record_count,
        "distinct_bonds": len(bond_hashes),
        "distinct_curves": len(curve_hashes),
        "distinct_bond_curve_combinations": len(combination_hashes),
        "duplicate_bond_configuration_rate": (
            (record_count - len(bond_hashes)) / record_count
            if record_count
            else 0.0
        ),
        "duplicate_bond_curve_combination_rate": (
            (record_count - len(combination_hashes)) / record_count
            if record_count
            else 0.0
        ),
    }


def _add_months(
    value: date,
    months: int,
    preserve_end_of_month: bool = True,
) -> date:
    month_index = value.year * 12 + value.month - 1 + months
    year, month_zero = divmod(month_index, 12)
    month = month_zero + 1
    is_month_end = value.day == calendar.monthrange(value.year, value.month)[1]
    target_last_day = calendar.monthrange(year, month)[1]
    day = (
        target_last_day
        if preserve_end_of_month and is_month_end
        else min(value.day, target_last_day)
    )
    return date(year, month, day)


def _curve_node_dates(reference_date: date, step_months: int) -> tuple[date, ...]:
    dates = []
    current = reference_date + timedelta(days=30)
    while current <= _CURVE_LAST_DATE:
        dates.append(current)
        current = _add_months(current, step_months)
    return tuple(dates)


def _shape_adjustment(shape: str, fraction: float) -> float:
    if shape == "upward":
        return 0.006 * fraction
    if shape == "downward":
        return 0.006 * (1.0 - fraction)
    if shape == "humped":
        return 0.008 * 4.0 * fraction * (1.0 - fraction)
    return 0.0


def _generate_curve_pool(
    count: int,
    seed: int,
) -> tuple[MarketDataSnapshot, ...]:
    if count < 2:
        raise ValueError("curve_count must be at least two for a disjoint split")

    development_count = count // 2
    heldout_count = count - development_count
    snapshots = []
    for index in range(count):
        heldout = index >= development_count
        local_index = index - development_count if heldout else index
        local_count = heldout_count if heldout else development_count
        currency_index = local_index % len(SUPPORTED_CURRENCIES)
        quote_index = (
            local_index // len(SUPPORTED_CURRENCIES)
        ) % len(CurveQuoteType)
        repetition = local_index // (
            len(SUPPORTED_CURRENCIES) * len(CurveQuoteType)
        )
        reference_offset = (
            repetition * 2 + currency_index + quote_index
        ) % 6
        reference_date = date(2020 + reference_offset, 1, 1)
        currency = SUPPORTED_CURRENCIES[currency_index]
        quote_type = (
            CurveQuoteType.CONTINUOUS_ZERO_RATE
            if quote_index == 0
            else CurveQuoteType.DISCOUNT_FACTOR
        )
        shape_index = (repetition + currency_index + quote_index) % len(
            _CURVE_SHAPES
        )
        shape = _CURVE_SHAPES[shape_index]
        step_index = (
            repetition + currency_index // 2 + 2 * quote_index
        ) % len(_CURVE_STEPS_MONTHS)
        step_months = _CURVE_STEPS_MONTHS[
            step_index
        ]
        base_rate = (
            (local_index - (local_count - 1) / 2) / 10000.0
            + (seed % 1000) / 1_000_000.0
            + (0.0001 if heldout else 0.0)
        )
        nodes = []
        for node_date in _curve_node_dates(reference_date, step_months):
            time = (node_date - reference_date).days / 365.0
            fraction = min(time / 30.0, 1.0)
            rate = base_rate + _shape_adjustment(shape, fraction)
            if quote_type == CurveQuoteType.CONTINUOUS_ZERO_RATE:
                value = Decimal(str(rate))
            else:
                value = Decimal(str(math.exp(-rate * time)))
            nodes.append(CurveNode(maturity_date=node_date, value=value))

        curve = YieldCurve(
            curve_id=f"GENERALIZATION-CURVE-{index:04d}",
            version=f"seed-{seed}-curve-{index:04d}",
            reference_date=reference_date,
            currency=currency,
            quote_type=quote_type,
            nodes=tuple(nodes),
        )
        snapshots.append(
            MarketDataSnapshot(
                snapshot_id=f"GENERALIZATION-SNAPSHOT-{index:04d}",
                version=f"seed-{seed}-snapshot-{index:04d}",
                curve=curve,
            )
        )
    return tuple(snapshots)


def _issue_date(rng: random.Random) -> date:
    year = rng.randrange(2030, 2040)
    month = rng.choice((1, 2, 3, 6, 9, 12))
    final_day = calendar.monthrange(year, month)[1]
    if rng.random() < 0.5:
        day = final_day
    else:
        day = rng.randint(1, final_day)
    return date(year, month, day)


def _coupon_stub_date(
    rng: random.Random,
    issue_date: date,
    maturity_date: date,
    *,
    first: bool,
    index: int,
) -> date | None:
    total_days = (maturity_date - issue_date).days
    if total_days < 2:
        return None
    if first:
        if index % 4 == 0:
            offset = rng.randint(1, min(30, total_days - 1))
        else:
            low = min(90, total_days - 1)
            high = min(720, total_days - 1)
            offset = rng.randint(low, high) if high >= low else total_days - 1
        return issue_date + timedelta(days=offset)

    if index % 4 == 1:
        gap = rng.randint(1, min(30, total_days - 1))
    else:
        low = min(90, total_days - 1)
        high = min(720, total_days - 1)
        gap = rng.randint(low, high) if high >= low else total_days - 1
    return maturity_date - timedelta(days=gap)


def _generate_bond(
    index: int,
    rng: random.Random,
    currency: str,
) -> BondTerms:
    issue_date = _issue_date(rng)
    maturity_days = rng.choice(
        (30, 60, 90, 180, 365, 3 * 365, 10 * 365, 20 * 365, 30 * 365, 35 * 365)
    )
    if index % 3 == 0:
        maturity_days = rng.randint(366, 25 * 365)
    maturity_date = issue_date + timedelta(days=maturity_days)
    settlement_limit = max(1, maturity_days - 14)
    settlement_date = issue_date + timedelta(
        days=rng.randrange(settlement_limit)
    )

    is_zero_coupon = rng.randrange(6) == 0
    coupon_rate = (
        Decimal("0")
        if is_zero_coupon
        else Decimal(rng.randrange(1, 100000)) / Decimal("1000000")
    )
    frequency = (
        None
        if is_zero_coupon
        else rng.choice(tuple(Frequency))
    )
    first_coupon_date = None
    last_coupon_date = None
    if not is_zero_coupon and rng.random() < 0.32:
        first_coupon_date = _coupon_stub_date(
            rng, issue_date, maturity_date, first=True, index=index
        )
    if not is_zero_coupon and rng.random() < 0.28:
        last_coupon_date = _coupon_stub_date(
            rng, issue_date, maturity_date, first=False, index=index
        )
        if (
            last_coupon_date is not None
            and first_coupon_date is not None
            and last_coupon_date < first_coupon_date
        ):
            last_coupon_date = None

    convention = rng.choice(tuple(BusinessDayConvention))
    calendar_name = (
        rng.choice(("NONE", "WEEKENDS_ONLY"))
        if convention == BusinessDayConvention.UNADJUSTED
        else "WEEKENDS_ONLY"
    )
    face_value = rng.choice(
        (
            Decimal("100"),
            Decimal("1000"),
            Decimal("10000"),
            Decimal("1000000"),
        )
    )
    redemption_factor = rng.choice(
        (None, Decimal("0.95"), Decimal("1"), Decimal("1.05"))
    )
    redemption_value = (
        None
        if redemption_factor is None
        else face_value * redemption_factor
    )

    return BondTerms(
        instrument_id=f"GEN-{index:07d}",
        face_value=face_value,
        currency=currency,
        coupon_rate=coupon_rate,
        coupon_frequency=frequency,
        issue_date=issue_date,
        maturity_date=maturity_date,
        settlement_date=settlement_date,
        first_coupon_date=first_coupon_date,
        last_coupon_date=last_coupon_date,
        end_of_month=rng.choice((True, False)),
        day_count_convention=rng.choice(tuple(DayCountConvention)),
        yield_day_count_convention=(
            None
            if rng.random() < 0.5
            else rng.choice(tuple(DayCountConvention))
        ),
        business_day_convention=convention,
        business_calendar=calendar_name,
        redemption_value=redemption_value,
        compounding_convention=rng.choice(tuple(CompoundingConvention)),
    )


def _generated_coupon_dates(terms: BondTerms) -> tuple[date, ...]:
    if terms.coupon_frequency is None:
        return ()
    month_step = _FREQUENCY_MONTHS[terms.coupon_frequency]
    if terms.first_coupon_date is None:
        dates = [terms.maturity_date]
        step = 1
        while True:
            candidate = _add_months(
                terms.maturity_date,
                -month_step * step,
                terms.end_of_month,
            )
            if candidate <= terms.issue_date:
                break
            dates.append(candidate)
            step += 1
        dates.reverse()
    else:
        dates = [terms.first_coupon_date]
        step = 1
        while dates[-1] < terms.maturity_date:
            candidate = _add_months(
                terms.first_coupon_date,
                month_step * step,
                terms.end_of_month,
            )
            if candidate >= terms.maturity_date:
                dates.append(terms.maturity_date)
                break
            dates.append(candidate)
            step += 1
    if terms.last_coupon_date is not None:
        dates = [value for value in dates if value <= terms.last_coupon_date]
        if not dates or dates[-1] != terms.last_coupon_date:
            dates.append(terms.last_coupon_date)
    if terms.maturity_date not in dates:
        dates.append(terms.maturity_date)
    return tuple(sorted(set(dates)))


def _weekend_adjusted_date(
    value: date,
    convention: BusinessDayConvention,
) -> date:
    if convention == BusinessDayConvention.UNADJUSTED:
        return value
    direction = -1 if convention == BusinessDayConvention.PRECEDING else 1
    adjusted = value
    while adjusted.weekday() >= 5:
        adjusted += timedelta(days=direction)
    if (
        convention == BusinessDayConvention.MODIFIED_FOLLOWING
        and adjusted.month != value.month
    ):
        adjusted = value
        while adjusted.weekday() >= 5:
            adjusted -= timedelta(days=1)
    return adjusted


def _has_distinct_generated_payment_dates(terms: BondTerms) -> bool:
    contractual_dates = _generated_coupon_dates(terms)
    payment_dates = tuple(
        _weekend_adjusted_date(value, terms.business_day_convention)
        for value in contractual_dates
    )
    return len(payment_dates) == len(set(payment_dates))


def generate_valid_cases(
    count: int = DEFAULT_VALID_CASE_COUNT,
    *,
    seed: int = GENERATION_SEED,
    curve_count: int = DEFAULT_CURVE_COUNT,
    development_fraction: float = DEFAULT_DEVELOPMENT_FRACTION,
) -> tuple[BondMarketCase, ...]:
    """Generate deterministic cases with separate development and held-out curves."""
    if count < 1:
        raise ValueError("count must be positive")
    if not 0 < development_fraction < 1:
        raise ValueError("development_fraction must be between zero and one")
    if curve_count < 2:
        raise ValueError("curve_count must be at least two")
    split_index = int(count * development_fraction)
    if split_index == 0 or split_index == count:
        raise ValueError("both development and held-out sets must be non-empty")

    rng = random.Random(seed)
    snapshots = _generate_curve_pool(curve_count, seed)
    development_curve_count = curve_count // 2
    development_snapshots = snapshots[:development_curve_count]
    heldout_snapshots = snapshots[development_curve_count:]
    cases = []
    for index in range(count):
        if index < split_index:
            snapshot = development_snapshots[index % len(development_snapshots)]
        else:
            heldout_index = index - split_index
            snapshot = heldout_snapshots[heldout_index % len(heldout_snapshots)]
        for _ in range(1000):
            terms = _generate_bond(index, rng, snapshot.curve.currency)
            if _has_distinct_generated_payment_dates(terms):
                break
        else:
            raise RuntimeError(
                f"could not generate valid coupon dates for case {index}"
            )
        cases.append(
            BondMarketCase(
                terms=terms,
                snapshot=snapshot,
                generation_index=index,
            )
        )
    return tuple(cases)


def split_development_and_heldout(
    cases: tuple[BondMarketCase, ...],
    *,
    development_fraction: float = DEFAULT_DEVELOPMENT_FRACTION,
) -> tuple[tuple[BondMarketCase, ...], tuple[BondMarketCase, ...]]:
    if not 0 < development_fraction < 1:
        raise ValueError("development_fraction must be between zero and one")
    split_index = int(len(cases) * development_fraction)
    if split_index == 0 or split_index == len(cases):
        raise ValueError("both development and held-out sets must be non-empty")
    development = cases[:split_index]
    heldout = cases[split_index:]
    bond_overlap = {
        economic_bond_hash(case.terms) for case in development
    } & {economic_bond_hash(case.terms) for case in heldout}
    curve_overlap = {
        economic_curve_hash(case.snapshot.curve) for case in development
    } & {economic_curve_hash(case.snapshot.curve) for case in heldout}
    pair_overlap = {
        economic_bond_curve_hash(case) for case in development
    } & {economic_bond_curve_hash(case) for case in heldout}
    if bond_overlap or curve_overlap or pair_overlap:
        raise ValueError(
            "development and held-out sets must have disjoint economic configurations"
        )
    return development, heldout


def adversarial_bond_inputs() -> tuple[tuple[str, Mapping[str, Any]], ...]:
    baseline = BondTerms(
        instrument_id="INVALID-TEMPLATE",
        face_value=Decimal("1000"),
        currency="INR",
        coupon_rate=Decimal("0.05"),
        coupon_frequency=Frequency.SEMIANNUAL,
        issue_date=date(2024, 1, 1),
        maturity_date=date(2026, 1, 1),
        settlement_date=date(2024, 1, 1),
        first_coupon_date=date(2024, 7, 1),
        last_coupon_date=date(2025, 7, 1),
        day_count_convention=DayCountConvention.ACT_365_FIXED,
    ).model_dump()
    invalid_overrides = (
        ("negative-coupon", {"coupon_rate": Decimal("-0.01")}),
        ("invalid-coupon-frequency", {"coupon_frequency": "weekly"}),
        ("malformed-currency", {"currency": "US"}),
        ("settlement-after-maturity", {"settlement_date": date(2026, 1, 2)}),
        ("first-coupon-on-issue", {"first_coupon_date": date(2024, 1, 1)}),
        ("last-coupon-before-first", {"last_coupon_date": date(2024, 6, 30)}),
        ("unsupported-calendar", {"business_calendar": "PUBLIC_HOLIDAYS"}),
        (
            "adjustment-without-calendar",
            {
                "business_day_convention": BusinessDayConvention.FOLLOWING,
                "business_calendar": "NONE",
            },
        ),
        ("infinite-face-value", {"face_value": Decimal("Infinity")}),
        ("nonpositive-redemption", {"redemption_value": Decimal("0")}),
    )
    return tuple(
        (name, {**baseline, **overrides})
        for name, overrides in invalid_overrides
    )


def adversarial_curve_inputs() -> tuple[tuple[str, Mapping[str, Any]], ...]:
    reference_date = date(2024, 1, 1)
    common = {
        "curve_id": "INVALID-CURVE",
        "version": "adversarial",
        "reference_date": reference_date,
        "currency": "INR",
        "quote_type": CurveQuoteType.DISCOUNT_FACTOR,
    }
    earlier = {"maturity_date": date(2025, 1, 1), "value": Decimal("0.95")}
    later = {"maturity_date": date(2026, 1, 1), "value": Decimal("0.90")}
    return (
        ("duplicate-node-date", {**common, "nodes": (earlier, dict(earlier))}),
        (
            "nonpositive-discount-factor",
            {
                **common,
                "nodes": ({"maturity_date": date(2025, 1, 1), "value": Decimal("0")},),
            },
        ),
        (
            "nan-discount-factor",
            {
                **common,
                "nodes": (
                    {"maturity_date": date(2025, 1, 1), "value": Decimal("NaN")},
                ),
            },
        ),
        ("unsorted-node-dates", {**common, "nodes": (later, earlier)}),
        (
            "node-on-reference-date",
            {
                **common,
                "nodes": (
                    {"maturity_date": reference_date, "value": Decimal("1")},
                ),
            },
        ),
    )
