# BondX — Precision Bond Pricing & Analytics Engine

BondX is a deterministic, offline-capable Python bond pricing and analytics engine developed for Yubi Engineering Campus Challenge — Problem Statement 1.

## One-Command Execution

**The primary requirement of this submission is to make the complete application executable through a single command, without requiring evaluators to manually install dependencies, configure the environment, or start individual services.**

Run the following command from the repository root:

```powershell
python -m src.api.run_evaluation
```

This command automatically:

1. Builds the Docker image using the pinned runtime environment.
2. Starts the application container.
3. Executes the complete offline sample evaluation.
4. Verifies the returned API results and expected outcomes.
5. Enforces the competition's 180-second execution deadline.

The command exits with code `0` only when the Docker build and complete sample evaluation pass. Build or evaluation failures return a non-zero exit code.

**Latest recorded verification:** The no-cache Docker build and sample evaluation completed successfully in **21.125 seconds**, below the 180-second limit. Runtime packages were downloaded during the build. This timing does not include pulling the base image from an empty Docker cache.

The evaluation uses bundled deterministic synthetic market data. It does not require credentials or live market-data services. An uncached Docker build may require access to the container registry and package index for its pinned inputs.

## Competition Mandate Verification

BondX addresses the five non-negotiable technical mandates as follows:

### 1. One-command execution

The command `python -m src.api.run_evaluation` builds the Docker image, starts the container, executes the offline sample evaluation, verifies results, and enforces the 180-second deadline. The latest recorded run completed successfully in 21.125 seconds.

### 2. Strict dependency pinning and reproducibility

The Docker base image uses Python 3.12.12 slim Bookworm pinned by an immutable SHA-256 digest. BondX maintains separate, fully pinned dependency lock files for development/testing and Docker runtime environments. These lock files have different scopes and package counts.

- **Development and testing:** `src/config/dependencies/requirements.lock.txt` — 29 pinned package entries, including dependencies required for development and testing.
- **Docker runtime:** `src/config/dependencies/requirements-runtime.lock.txt` — 19 pinned package entries required to run the application inside the Docker container.

The development lock includes the runtime dependencies, while the runtime lock contains only the packages required by the application at execution time.

The smaller `requirements.txt` manifests document direct dependencies. They are not the authoritative reproducible installation inputs; the corresponding lock files must be used for reproducible installations.

Verification results:

- Development environment: **29/29** locked package versions matched the project environment.
- Development dependency validation: `pip check` reported no broken requirements.
- Docker runtime environment: **19/19** runtime lock versions matched the installed container environment.

The 29 development entries and 19 runtime entries represent separate environment-specific dependency scopes, not conflicting dependency counts.

### 3. Automated invariant and correctness testing

The latest complete test run passed **231 tests**. Coverage includes financial invariants, independent reference calculations, schedule boundaries, curve coverage, pricing, yield solving, risk analytics, demand scenarios, API validation, and adversarial inputs.

### 4. Dynamic and adversarial generalization

A seeded synthetic generator produced 1,200 distinct bond configurations, 96 distinct curve configurations, and 1,200 distinct bond-curve combinations.

The held-out set contains 240 bonds evaluated against 48 curves disjoint from the development curves. Bond, curve, and pair overlap are zero.

A separate 25,000-record stress run completed with 25,000 successful records, zero recognized domain failures, and zero unexpected exceptions.

These are synthetic validation results, not real-world market validation.

### 5. Code freeze and submission integrity

The final submission must identify the exact Git commit SHA that was frozen and submitted. The SHA must be verified from the final repository state and recorded in `SUBMISSION.md` or the organizer's submission metadata. No post-deadline changes or pushes should be made.

## Local Installation and Development

The one-command Docker evaluation above is the primary evaluator entry point. The following instructions are provided for developers who want to install, inspect, test, or run BondX locally.

**Prerequisite:** Python 3.12.

### Create the virtual environment

```powershell
py -3.12 -m venv .venv
```

### Install pinned development dependencies

```powershell
.\.venv\Scripts\python.exe -m pip install --requirement src/config/dependencies/requirements.lock.txt
```

### Run the automated test suite

```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -p no:hypothesispytest -q
```

### Run the offline sample evaluation without Docker

```powershell
.\.venv\Scripts\python.exe -m src.api.sample_evaluation
```

### Start the API locally

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api.app:app --host 127.0.0.1 --port 8000
```

Once running, API documentation is available at:

`http://127.0.0.1:8000/docs`

### Dependency lock files

BondX maintains two authoritative dependency lock files:

| Environment | Lock file | Pinned entries |
|---|---|---:|
| Local development and testing | `src/config/dependencies/requirements.lock.txt` | 29 |
| Docker runtime | `src/config/dependencies/requirements-runtime.lock.txt` | 19 |

The development lock contains the complete pinned environment for local development and testing, including runtime dependencies.

The runtime lock contains the complete pinned environment needed to execute the application inside Docker.

**Install development dependencies:**

```powershell
.\.venv\Scripts\python.exe -m pip install --requirement src/config/dependencies/requirements.lock.txt
```

Docker installs runtime dependencies from:

```text
src/config/dependencies/requirements-runtime.lock.txt
```

The smaller `requirements.txt` manifests document direct dependencies only. They are not authoritative reproducible installation inputs. Always use the appropriate lock file for the environment being installed.

## Financial Foundation and Pricing

BondX provides validated bond term sheets, day-count conventions, contractual coupon schedules, cash-flow records, settlement-date accrued interest, market-data curves, discounted-cash-flow pricing, and a yield-to-maturity solver.

## Supported Day-Count Conventions

- Actual/Actual ISDA
- Actual/360
- Actual/365 Fixed
- 30/360 US

### Day-count formulas

Actual/Actual ISDA divides an interval into normal and leap-year calendar portions:

`normal_days / 365 + leap_days / 366`

Actual/360:

`calendar_days / 360`

Actual/365 Fixed:

`calendar_days / 365`

30/360 US:

`(360*(Y2-Y1) + 30*(M2-M1) + (D2-D1))/360`

The 30/360 US implementation applies US/NASD February and 31-day month-end adjustments.

## Accrual and Payment Date Treatment

- `accrual_start` and `accrual_end` describe contractual coupon-period boundaries.
- `contractual_payment_date` is the unadjusted contractual payment date.
- `payment_date` is the optionally adjusted date on which the cash flow is paid.
- `settlement_date` determines the elapsed coupon-period fraction.
- Discounting time is measured from the curve reference date for curve discount factors and from settlement for YTM calculations.

## Market Curves and Pricing Conventions

- Zero-rate nodes are annual continuously compounded rates.
- Time to a node is Actual/365 Fixed from the curve reference date.
- The discount factor is calculated as `DF(t) = exp(-zero_rate * t)`.
- Zero rates are linearly interpolated in zero-rate space.
- Discount-factor nodes are linearly interpolated in discount-factor space.
- The curve defines `DF(reference date) = 1`.
- Queries outside the supplied node range are rejected, including settlement dates outside node coverage. The engine does not extrapolate.
- Settlement-relative pricing discounts each remaining cash flow by `DF(payment date) / DF(settlement date)`.
- Remaining cash flows must have adjusted payment dates strictly after settlement. Same-day and earlier adjusted payments are excluded under the documented post-payment settlement convention.
- Dirty price is the present value of remaining cash flows.
- Accrued interest uses the same contractual day-count convention as coupon accrual.
- Clean price is dirty price minus accrued interest.
- Prices are currency units per instrument, not per 100 face.

### Yield-to-maturity conventions

YTM uses each adjusted payment date's time fraction from settlement, under `yield_day_count_convention` when supplied, otherwise `day_count_convention`.

Coupon accrual always uses `day_count_convention`.

Annual, semiannual, quarterly, and monthly compounding use:

`(1 + y/m)^(-m*t)`

Continuous compounding uses:

`exp(-y*t)`

Periodic negative yields must satisfy:

`y > -m`

Invalid domains and solver non-convergence raise explicit errors.

Periodic-compounding YTM is solved in log-compounding space. Continuous-compounding YTM is solved directly in yield space.

Near the periodic lower bound, discounting uses a Decimal logarithm before float conversion. The root is converted back to the returned yield and repriced to validate its residual.

A yield inside its mathematical domain is not necessarily numerically representable. SciPy and float intermediates mean YTM is not arbitrary-precision.

## Bond Risk and Yield Sensitivity

- Macaulay duration is the PV-weighted average time to each remaining adjusted payment date.
- Modified duration and convexity use the effective yield day-count fraction and configured yield compounding convention.
- Coupon accrual remains controlled independently by the coupon day-count convention.

For periodic compounding with `m` periods per year and `a = 1 + y/m`:

`D_modified = D_Macaulay / a`

`Convexity = sum(PV_i * (t_i^2 + t_i/m)) / (Price * a^2)`

For continuous compounding:

`Modified duration = Macaulay duration`

`Convexity = sum(PV_i * t_i^2) / Price`

Both duration measures are in years; convexity is in years squared.

### DV01

DV01 is a positive approximate dirty-price loss in currency units per instrument for a 1bp yield increase:

`DV01 = dirty_price * modified_duration * 0.0001`

The corresponding signed price change is approximately negative DV01.

### Yield-shock scenarios

Yield-shock scenarios reprice the dirty value of remaining dated cash flows.

Accrued interest is reported separately and held fixed because it depends on contractual accrual dates, not yield.

Scenario price changes are signed currency differences. Percentage changes are signed percent values, not decimal fractions, relative to base dirty price.

### Duration approximations

Duration and duration-plus-convexity changes are local Taylor approximations:

`-P * D_modified * dy`

`P * (-D_modified * dy + 0.5 * Convexity * dy^2)`

They are not substitutes for actual repricing and can be materially inaccurate for large yield moves.

## Demand Elasticity Scenarios

The separate demand module implements the configurable constant-elasticity model:

`Q(P) = Q0 * (P/P0)^epsilon`

Positive `Q0`, `P0`, and scenario prices are required. `epsilon` may be positive, zero, or negative.

- Negative elasticity models demand falling as price rises.
- Zero elasticity leaves demand unchanged.
- Positive elasticity models demand rising as price rises.

Returned quantity changes use the baseline quantity's units. Percentage changes are signed percent values, not decimal fractions.

Elasticity is a user-configured modeling assumption, not an empirically calibrated market estimate. This model does not affect bond valuation or risk analytics.

## Irregular Coupons

All coupon amounts use:

`face value * annual coupon rate * day-count fraction`

for their contractual accrual period.

Coupon frequency determines schedule spacing; it does not replace the selected day-count convention.

Short and long stubs use their actual contractual dates. A final stub coupon is paid with maturity redemption. The `end_of_month` term-sheet flag controls schedule date generation.

## Business-Day Calendar Limitation

The only implemented adjustment calendar is `WEEKENDS_ONLY`, which treats Monday to Friday as business days and does not model public holidays.

`NONE` is valid only with unadjusted dates.

Real NSE and TARGET holiday calendars are not claimed or supported.

## Testing and Validation

Run the complete test suite:

```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -p no:hypothesispytest -q
```

The latest complete post-change run passed **231 tests**, including 27 independent/adversarial reference cases and 28 dynamic generalization tests.

Independent reference calculations used Python `datetime`, `Fraction`, and `math` calculations. QuantLib was not used for this validation, and no external financial-library comparison is claimed.

Automated coverage includes:

- Coupon stubs and schedule boundaries
- Curve interpolation and coverage
- Dirty price, clean price, and accrued interest
- Yield-to-maturity and solver boundaries
- Duration, convexity, and DV01
- Demand scenarios
- API validation and error handling
- Dynamic synthetic generalization
- Adversarial invalid bond and curve inputs

The separately executed stress runner covered 1,000, 10,000, and 25,000 generated records.

### Risk derivative checks

Risk derivative checks use central finite differences with a 10bp step.

- First-derivative comparison tolerance: 2ppm.
- Second-derivative comparison tolerance: 5ppm.
- The 1bp DV01 comparison permits at most 200ppm relative deviation from the first-order estimate.
- The convexity-adjusted Taylor estimate is separately checked within 10ppm.

## Performance Measurements

Benchmarks are kept separate from ordinary test discovery in `tests/performance/bench_pricing.py`.

Workloads are synthesized at runtime. Bond, curve, and demand inputs are prepared outside each timed operation. Batch sizes were 1, 10, 100, and 1,000 bonds.

Each reported value is the median of three separate benchmark sessions. Ranges show the minimum and maximum of those session medians. Pytest-benchmark warm-up was enabled; its adaptive round count varied by case, with at least five rounds per case.

These are the recorded Phase 5 measurements, before the later YTM returned-price residual validation change.

### Benchmark reproduction

```powershell
.\.venv\Scripts\python.exe -m pytest tests\performance\bench_pricing.py -q --benchmark-min-rounds=5 --benchmark-max-time=0.25 --benchmark-warmup=on
```

Measured environment: Python 3.12.0, Windows 11 build 10.0.26300, Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs; pytest 9.2.0, pytest-benchmark 5.3.1, NumPy 2.5.5, SciPy 1.18.1, and Pydantic 2.14.4.

### Phase 5 benchmark results

| Operation | Baseline median (session range) | Final median (session range) | Final throughput | Median latency change |
|---|---:|---:|---:|---:|
| Single dirty/clean pricing | 20.80 us (20.70–20.90) | 14.60 us (14.60–14.80) | 68,493 bonds/s | −29.8% |
| YTM solve | 37.90 us (37.30–38.30) | 37.60 us (37.10–37.90) | 26,596 solves/s | −0.8% |
| Risk analytics | 253.50 us (252.80–254.50) | 252.70 us (251.70–254.00) | 3,957 analyses/s | −0.3% |
| Three-shock sensitivity | 563.50 us (562.20–573.60) | 562.85 us (562.80–564.60) | 1,777 analyses/s | −0.1% |
| 250 demand scenarios | 10.398 ms (10.332–10.589) | 10.603 ms (10.579–10.855) | 23,578 projections/s | +2.0% |
| Batch, 1 bond | 22.00 us (21.90–22.30) | 15.90 us (15.60–16.10) | 62,893 bonds/s | −27.7% |
| Batch, 10 bonds | 2.826 ms (2.809–2.832) | 1.751 ms (1.748–1.776) | 5,712 bonds/s | −38.1% |
| Batch, 100 bonds | 84.415 ms (82.691–85.626) | 51.213 ms (50.818–52.240) | 1,953 bonds/s | −39.3% |
| Batch, 1,000 bonds | 900.034 ms (893.005–902.911) | 552.779 ms (542.197–554.148) | 1,809 bonds/s | −38.6% |

The two measured optimizations were reuse of one generated coupon schedule for cash flows and accrued interest, and binary search over validated curve nodes.

The first reduced the profiled 100-bond batch from 0.201 s to 0.163 s. After both changes it was 0.125 s under cProfile. Profiled timing includes profiler overhead and is not comparable to benchmark latency.

`tracemalloc` peak Python-tracked memory for the final batch calls was 1,616 bytes (1 bond), 70,744 bytes (10), 301,492 bytes (100), and 828,084 bytes (1,000). Native allocations are not included.

Measurements are specific to this machine and synthetic workload; they are not production guarantees.

### Historical adversarial synthetic stress result

An earlier audit priced 10,000 runtime-generated bonds in one sequential batch in **4.143 seconds (2,414 bonds/second)** with zero row failures. Input construction was outside the timed section; this was a single stress run, not a repeated benchmark median.

The cold Docker build plus complete offline sample evaluation took **29.312 seconds**, within the 180-second execution limit.

These are historical measurements superseded by the later Phase 8.1 measurements below. Independent mathematical reference checks were used; QuantLib was not used.

### Post-audit numerical and performance measurements

The same nine-case benchmark command was run in three new sessions after adding returned-yield repricing validation.

Each session used warm-up, at least five rounds, and a 0.25-second per-case maximum.

Values are medians across the three session medians. Ranges show each session median and include observed outliers. The comparison column is the previously recorded Phase 5 final median, not a controlled A/B result.

| Operation | Phase 5 final | Current median (session range) | Observed median change |
|---|---:|---:|---:|
| Single pricing | 14.60 us | 14.60 us (14.50–14.80) | 0.0% |
| YTM | 37.60 us | 48.30 us (48.00–48.40) | +28.5% |
| Risk | 252.70 us | 266.50 us (266.00–267.00) | +5.5% |
| Three-shock sensitivity | 562.85 us | 596.00 us (585.90–604.60) | +5.9% |
| 250 demand scenarios | 10.603 ms | 10.492 ms (10.442–10.907) | −1.0% |
| Batch, 1 bond | 15.90 us | 15.90 us (15.80–43.80) | 0.0% |
| Batch, 10 bonds | 1.751 ms | 1.811 ms (1.765–5.224) | +3.4% |
| Batch, 100 bonds | 51.213 ms | 51.638 ms (50.635–151.039) | +0.8% |
| Batch, 1,000 bonds | 552.779 ms | 543.628 ms (541.026–897.769) | −1.7% |

These are synthetic local measurements on a shared Windows host, not statistically controlled performance claims.

The observed YTM increase is consistent with the added final reprice/residual validation. cProfile measured that helper at 9.2 ms across 1,000 solves with profiling enabled. The solver still uses SciPy Brent and floating-point intermediates.

The 10,000-bond synthetic workload was repeated three times with input creation outside the timed section: **5.509 seconds median**, **1,815 bonds/second**, range **5.484–5.580 seconds**, and zero row failures.

This earlier repeated workload contains 180 unique economic bond configurations and one 32-node INR curve. It is different from the newer Phase 8.1 dynamic workload, which generates 10,000 distinct economic bond configurations across 96 curves. Their timings are not directly comparable.

The earlier 4.143-second single run is historical. Neither result represents production-market performance.

## Concurrent Local API Load Check

Start Uvicorn in one terminal, then run in another:

```powershell
.\.venv\Scripts\python.exe -m tests.performance.api_load --base-url http://127.0.0.1:8000 --requests-per-endpoint 100 --concurrency 1 5 10 25 --batch-size 10
```

The matrix covers health, snapshot detail, pricing, YTM, risk, and 10-bond batch pricing: **2,400 measured HTTP requests**.

A request counts as successful only when it returns HTTP 200 with parseable JSON. This does not establish that every individual batch row succeeded.

The workload uses bundled synthetic data against one local Uvicorn process. Each endpoint and concurrency level is measured separately; setup and warm-up calls are excluded.

Latency is local `urllib` wall-clock time with nearest-rank percentiles, including request connection overhead.

This is not a multi-process or production-capacity test.

At concurrency 25:

| Endpoint | p50 ms | p95 ms | p99 ms | Requests/s |
|---|---:|---:|---:|---:|
| Health | 28.564 | 31.649 | 34.179 | 827.7 |
| Snapshot detail | 35.719 | 55.475 | 56.262 | 602.3 |
| Pricing | 35.333 | 38.014 | 40.234 | 680.5 |
| YTM | 37.086 | 40.551 | 41.898 | 647.3 |
| Risk | 34.778 | 38.009 | 38.970 | 688.3 |
| Batch, 10 bonds | 66.681 | 71.276 | 72.905 | 365.0 |

This is a local synthetic-data test against one Uvicorn process, not a multi-worker or production-capacity result.

The full 1/5/10/25 matrix and per-endpoint output are recorded in [`src/docs/ADVERSARIAL_VALIDATION_REPORT.md`](src/docs/ADVERSARIAL_VALIDATION_REPORT.md).

## Phase 8.1 — Dynamic Synthetic Generalization

The deterministic generator uses seed `20261204`.

Canonical SHA-256 identities include economically relevant bond terms and curve nodes while excluding IDs, versions, and descriptive metadata.

In the 1,200-case generalization set there are:

- **1,200 distinct bond configurations**
- **96 distinct curves**
- **1,200 distinct bond-curve combinations**
- **Zero duplicates**

Development has 960 bonds on 48 curves. The held-out set has 240 bonds on 48 disjoint curves.

Bond, curve, and pair overlap are zero.

Each split includes all eight currencies, both quote representations, four curve shapes, and four node spacings. The 1,200 cases passed pricing and financial invariants.

This is synthetic validation, not real-world market validation.

The generator spans all four implemented day counts and coupon frequencies, zero coupons, five yield compounding conventions, weekend business-day rules, and irregular first/final periods. It does not imply FX support.

The older performance fixture remains unchanged: its 10,000 rows contain only 180 distinct economic bond configurations and one 32-node INR curve. The new stress generator avoids identifiers-only diversity.

### Reproduce dynamic stress runs

```powershell
.\.venv\Scripts\python.exe -B -m tests.stress.run_dynamic_workloads --sizes 1000 10000 25000 --memory-sizes 10000
```

Generation and sequential per-record pricing are timed separately. Records/s uses pricing time only.

The runner separately counts successes, recognized domain failures, and unexpected exceptions. Unexpected exceptions are reported and make the run exit nonzero.

| Records | Distinct bonds | Curves | Generation s | Pricing s | Records/s | Successful | Domain failures | Unexpected |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 1,000 | 96 | 0.197 | 0.242 | 4,139 | 1,000 | 0 | 0 |
| 10,000 | 10,000 | 96 | 1.007 | 2.389 | 4,186 | 10,000 | 0 | 0 |
| 25,000 | 25,000 | 96 | 3.177 | 7.743 | 3,229 | 25,000 | 0 | 0 |

The separate 10,000-row `tracemalloc` replay peaked at **309,580 bytes** of Python-traced heap, excluding generated inputs and snapshots. It is not process RSS.

The runner prices per record for exception classification, so memory is not comparable to the prior batch-outcome replay.

These synthetic, machine-specific rates are not production performance. Timings are one run, not stable throughput guarantees.

Fifteen invalid bond/curve payloads are tested separately and never counted as successful pricing rows.

Public-holiday calendars, Actual/Actual ICMA, amortization, floating coupons, options, FX conversion, and live-market validation remain unsupported.

## Phase 6 — API and Reproducible Execution

The FastAPI application is a thin adapter over the existing pricing, YTM, risk, sensitivity, batch, and demand modules.

Request and response schemas are separate from the financial domain objects. JSON monetary values and rates use decimal strings to avoid avoidable binary-float conversion.

### API endpoints

- `GET /health`
- `GET /v1/market-data/snapshots`
- `GET /v1/market-data/snapshots/{snapshot_id}`
- `POST /v1/pricing`
- `POST /v1/yield-to-maturity`
- `POST /v1/risk`
- `POST /v1/sensitivity`
- `POST /v1/pricing/batch`
- `POST /v1/demand/scenarios`

Pricing requests include an explicit `market_data_snapshot_id`.

The bundled `sample-inr-v1` snapshot is synthetic and immutable. No live market-data service is used.

Unknown snapshot IDs return 404. Invalid request data returns 422 in a structured `error` envelope. YTM responses echo the effective settlement date.

Batch outcomes preserve input order and isolate expected row-level errors.

Prices are currency units per instrument, not per 100 face. Pricing returns dirty and clean prices with:

`dirty = clean + accrued_interest`

YTM requests identify their quote as `clean` or `dirty`.

Coupon accrual uses the bond's coupon day-count convention. Yield calculations use the independent yield day-count setting when provided, otherwise the coupon convention. Periodic or continuous compounding comes from the bond terms.

Yield curves interpolate in their declared quote space and do not extrapolate.

Duration is reported in years, convexity in years squared, and DV01 as a positive dirty-price loss magnitude per basis point.

Business-day adjustments support weekends only, not public holidays. Demand elasticity is a configurable assumption and is not empirically calibrated.

Swagger/OpenAPI documentation is available at `/docs` when the service is running.

### Offline sample evaluation

Run the end-to-end API checks in-process using FastAPI's test client:

```powershell
.\.venv\Scripts\python.exe -m src.api.sample_evaluation
```

This command checks health, snapshot inspection, pricing, YTM, risk, sensitivity, batch pricing, demand scenarios, and invalid input. It then prints a detailed report using calculated response values.

It uses synthetic local data only and reports `status: passed` in the recorded evaluation.

### Docker details

The image uses the pinned Python 3.12.12 slim Bookworm base with an immutable digest, complete pinned runtime dependencies, and a non-root runtime user.

Tests and local virtual environments are excluded from the build context.

To build and run the API container manually:

```powershell
docker build --tag bondx-api:phase6 .
docker run --rm -p 8000:8000 bondx-api:phase6
```

The container serves on `0.0.0.0:8000`. Its Docker health check calls `/health`.

Docker installs `src/config/dependencies/requirements-runtime.lock.txt`, which contains 19 pinned runtime dependencies.

The recorded no-cache build and evaluation took **21.125 seconds** and exited successfully. The live container reached `healthy`; runtime dependency versions matched 19/19 pins, and real HTTP pricing, batch pricing, and structured invalid-input checks returned 200, 200, and 422.

The sample evaluation uses only bundled deterministic data. An uncached Docker build may download the pinned base image and packages.

## Root Metadata Exceptions

`.gitignore` and `.dockerignore` remain at the repository root because Git and Docker require or conventionally discover those metadata files from the root.

`.gitignore` excludes local virtual environments and generated Python caches. It also excludes pytest-benchmark's generated `.benchmarks/` directory.

`.dockerignore` excludes Git metadata, virtual environments, caches, tests, and other files not needed by the runtime image.

These two files do not replace or move any of the five required company root entries.

## Technical Defense Guide

The concise technical defense guide is available at [`src/docs/DEFENSE.md`](src/docs/DEFENSE.md).