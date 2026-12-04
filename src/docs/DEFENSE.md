# BondX Technical Defense Guide

## Architecture

The engine is modular: `src/models` validates term sheets, `src/conventions`
implements day counts, `src/schedules` builds contractual coupon dates,
`src/cashflows` calculates coupons and accrued interest, `src/market_data`
owns curves and snapshots, `src/pricing` handles DCF and YTM, `src/analytics`
calculates risk and sensitivity, `src/demand` implements elasticity, and
`src/api` is a thin HTTP adapter.

## Pricing conventions

Actual/Actual ISDA splits leap and non-leap calendar segments. ACT/360 and
ACT/365 Fixed use actual calendar days over 360 or 365. 30/360 US applies NASD
month-end and February adjustments. Coupon accrual uses the bond convention;
yield time fractions are independently configurable.

Irregular schedules preserve issue, first-coupon, last-coupon, and maturity
boundaries. Adjusted payment dates affect payment and discounting; they do not
change contractual accrual periods. Principal is repaid once, and same-day or
earlier payments are excluded from pricing.

Curves interpolate zero rates or discount factors according to their declared
quote type. Zero-rate curve times use ACT/365 Fixed from the reference date.
Pricing discounts each payment with `DF(payment)/DF(settlement)`. Coverage and
extrapolation are rejected explicitly.

## Dirty, clean, and YTM

Dirty price is the present value of remaining cash flows. Accrued interest is
separate, and clean price is dirty minus accrued. YTM supports clean and dirty
quotes, periodic and continuous compounding, and adjusted payment dates. The
negative periodic-yield boundary is enforced. Periodic-compounding YTM is
solved in log-compounding space; continuous-compounding YTM is solved directly
in yield space. The reported log-price residual is calculated by
repricing the returned yield against the dirty target, not by exposing Brent's
internal root residual. Near the periodic lower boundary, Decimal logarithms
avoid cancellation before float conversion; this improves the tested discount
factor relative error from about `8.89e-5` to `1e-15`. SciPy and float
intermediates remain, so YTM is not arbitrary precision.

## Risk and demand

Macaulay duration, modified duration, convexity, and DV01 use the remaining
dated cash flows. Duration is in years, convexity in years squared, and DV01 is
the positive dirty-price loss estimate for a one-basis-point yield increase.
Sensitivity reports exact dirty-price repricing and local duration approximations.

Demand is `Q(P) = Q0*(P/P0)^epsilon`. It is configurable, independent of bond
valuation, and not empirically calibrated.

## Batch and performance

Batch pricing is deterministic and sequential. It preserves input order and
returns one outcome per input. One immutable snapshot is reused. Schedule
reuse and binary-search curve lookup were the measured optimizations.

The current three-session synthetic benchmark medians include 14.60 us for
pricing, 48.30 us for YTM, and 543.628 ms for 1,000 bonds. The YTM increase
versus the prior 37.60-us median accompanies final returned-yield repricing
validation.

Two different 10,000-record workloads were measured and must be interpreted
separately:

- **Earlier repeated workload:** 10,000 records with 180 unique economic bond
  configurations and one curve. Its median pricing time was 5.509 seconds
  across three runs, approximately 1,815 records per second.
- **Phase 8.1 dynamic workload:** 10,000 distinct economic bond configurations
  across 96 distinct curves. Its recorded pricing time was 2.389 seconds,
  approximately 4,186 records per second.

The Phase 8.1 generator also processed 1,000 records in 0.242 seconds and
25,000 records in 7.743 seconds. The two 10,000-record measurements are not
directly comparable performance experiments because their workload
composition, curve diversity, and measurement procedures differ. The
5.509-second result is the older repeated workload; the 2.389-second result
is the newer dynamic workload. Both are synthetic, environment-specific
measurements, not production throughput guarantees.

| Workload | Records | Distinct bond configurations | Curves | Pricing time |
|---|---:|---:|---:|---:|
| Earlier repeated workload | 10,000 | 180 | 1 | 5.509 s median across 3 runs |
| Phase 8.1 dynamic workload | 10,000 | 10,000 | 96 | 2.389 s |

The local API load tool measures health, snapshot detail, pricing, YTM, risk,
and 10-bond batches at concurrency 1, 5, 10, and 25. The recorded matrix has
2,400 measured HTTP requests; success means HTTP 200 with parseable JSON, not
that every individual batch row succeeded. It uses one local Uvicorn process,
synthetic data, `urllib` wall-clock latency, and nearest-rank percentiles; it
is not a multi-worker capacity test.

## Invariants and failure handling

Principal is repaid exactly once. Remaining cash flows must have adjusted
payment dates strictly after settlement. Same-day and earlier adjusted
payments are excluded under the documented post-payment settlement convention.
Discount factors must be positive and finite. Invalid curves, yields, and solver
outcomes raise explicit errors. The API separates malformed input 422 responses,
unknown snapshots 404, row-local batch failures, and sanitized unexpected 500
responses.

## Trade-offs and limitations

The implementation favors auditability and precise decimal/scenario handling
over parallel execution. No public-holiday calendar, live market feed,
authentication, or empirical calibration is claimed. Demand and synthetic
benchmarks are not market evidence. Periodic yields must be inside `y > -m`,
but domain validity does not guarantee numerical representability; SciPy and
float intermediates impose finite precision and range limits. Independent
reference calculations used Python `datetime`, `Fraction`, and `math`.
QuantLib was not used for this validation, and no external financial-library
comparison is claimed.