# BondX Adversarial Testing & Independent Financial Validation

**Audit date:** 2026-12-04
**Scope:** Existing BondX source, tests, dependencies, API, Docker workflow, and
the new independent/adversarial tests in
[`tests/stress/test_independent_validation.py`](../../tests/stress/test_independent_validation.py).

Status labels mean: **PASS** was executed and met its stated check; **FAIL**
was demonstrated; **NOT VERIFIED** lacks sufficient evidence; **NOT SUPPORTED**
is outside the implementation.

**Latest Phase 8.1 update:** The full suite passed 231 tests. The seeded
generator produced 1,200 distinct bonds across 96 curves; 960 development
bonds use 48 curves and 240 held-out bonds use 48 disjoint curves. Bond, curve,
and bond-curve overlap are all zero. The 25,000-row stress run had 25,000
successes, zero domain failures, and zero unexpected exceptions; pricing took
7.743 seconds. Docker evaluation passed in 21.125 seconds. Section 17 contains
the current methods and results and supersedes earlier figures where they
conflict; earlier sections are historical audit snapshots.

QuantLib availability statements in historical sections describe the
environment at those earlier checks. QuantLib was not imported or used for the
Phase 8.1 work; no external-library comparison is claimed.

## 1. Executive summary

The tested pricing, YTM, risk, curve interpolation, coupon schedule, and demand
calculations matched independent small reference calculations within tolerances
chosen for double-precision reference math. The final suite contains **188
passing tests**, including **27 new independent/adversarial cases**. The batch
engine priced 10,000 deterministic synthetic bonds with zero row failures in
4.143 seconds in a single stress run.

No production calculation defect was demonstrated, so no production formula,
API behavior, or convention was changed. The original audit recorded QuantLib
as unavailable at that time; it did not perform a QuantLib comparison. The
audit did identify two submission-readiness
items: the existing `SUBMISSION.md` still reports the earlier 155-test total,
and the local development virtual environment has `idna 3.20` while the
runtime lock pins `idna 3.21`. The Docker image built from the runtime lock
contains all 19 pinned runtime versions exactly.

**Overall:** Core calculations and execution workflow **PASS** for the tested
scope. Full competition-readiness is **NOT VERIFIED** until submission evidence
is refreshed and a clean, exact development-lock environment is demonstrated.

## 2. Architecture reviewed

| Area | Actual responsibility |
|---|---|
| `src/models/bonds.py` | Frozen Pydantic term sheet; dates, amounts, currency, frequency, conventions, and supported calendar validation |
| `src/conventions/day_count.py` | Actual/Actual ISDA, Actual/360, Actual/365 Fixed, and 30/360 US fractions |
| `src/schedules/coupon_schedule.py` | Backward schedule generation, or forward generation from an explicit first coupon; optional weekend payment adjustment |
| `src/cashflows/cashflows.py` | Contractual accrual periods, coupon amounts, single bullet redemption, payment dates, and accrued interest |
| `src/market_data/models.py`, `curve.py` | Immutable snapshots; validated nodes; binary-search node bracketing and quote-space interpolation |
| `src/pricing/engine.py` | Settlement-relative curve-discounted cash-flow pricing |
| `src/pricing/yield_math.py`, `yield_solver.py` | Dated cash-flow yield discounting; Brent solves periodic YTM in log-compounding space and continuous YTM directly in yield space |
| `src/analytics/bond_risk.py`, `sensitivity.py` | Yield-based risk metrics and exact dirty-price shock repricing plus local approximations |
| `src/pricing/batch.py` | Sequential typed batch pricing; expected domain failures isolated by input row |
| `src/demand/elasticity.py` | Independent constant-elasticity scenario model |
| `src/api/` | Typed FastAPI adapter, immutable snapshot registry, structured errors, synthetic evaluation data |

The batch API validates mappings into `BondTerms`; the domain batch function
itself documents and expects validated `BondTerms`, not raw mappings.

## 3. Financial conventions verified

| Topic | Implemented behaviour and formula | Assumptions / edge limits |
|---|---|---|
| Bond validation | Positive face and redemption; nonnegative coupon; ISO dates; uppercase three-letter alphabetic currency; maturity after issue; settlement within issue/maturity. A zero-coupon bond uses no coupon frequency. | Bullet bonds only. No amortization, floating coupons, embedded options, or ex-coupon date model. |
| Actual/Actual ISDA | For half-open `[start,end)`, sum `days_in_year / 365` for normal calendar-year portions and `days_in_year / 366` for leap-year portions. Reversed intervals reject; empty intervals are zero. | Not Actual/Actual ISMA/ICMA; no reference-period coupon normalization. |
| Actual/360 | `(end - start).days / 360`. | Calendar days; reversed interval rejected. |
| Actual/365 Fixed | `(end - start).days / 365`, including leap days in the numerator. | Fixed denominator, not Actual/Actual. |
| 30/360 US | Apply US/NASD February-end and day-31 adjustments, then `[360*(Y2-Y1)+30*(M2-M1)+(D2-D1)]/360`. | Distinct from 30E/360 and other 30/360 variants. |
| Frequency / schedule | Annual, semiannual, quarterly, monthly. Regular dates are generated from maturity backwards; an explicit first coupon anchors forward generation. `end_of_month` controls month-end preservation. | Explicit first/last coupon dates represent stubs; the engine does not model ICMA reference periods. |
| Coupon amount / stubs | `face * annual_coupon_rate * day_count_fraction(accrual_start, accrual_end)`. Short and long stubs use their actual contractual endpoints. Final stub coupon is paid with redemption. | Simple day-count coupon accrual; no stub compounding. |
| Contractual/payment dates | Accrual boundaries and contractual payment dates remain unadjusted. Payment adjustment changes the cash-flow payment/discount date only. | `NONE` and `WEEKENDS_ONLY` calendars only; following, modified following, preceding, and unadjusted conventions. Public holidays are unsupported. |
| Settlement / accrued | Accrued coupon uses contractual period dates and coupon day count; it resets to zero on a contractual coupon date. Same-day or earlier **adjusted payment dates** are excluded from remaining pricing cash flows. | Settlement dates are range-checked but are not required to be business days. A weekend settlement on a contractual coupon date can therefore have zero accrued interest while the following-adjusted coupon remains a future payment. |
| Curve | Continuous zero rates use ACT/365 Fixed from curve reference and `DF(t)=exp(-zero_rate*t)`. Zero rates interpolate linearly in zero-rate space; DF nodes interpolate linearly in DF space. Pricing uses `DF(payment)/DF(settlement)`. `DF(reference_date)=1`; no extrapolation outside supplied node coverage. | Positive finite DF nodes are required, but DF monotonicity/no-arbitrage is not enforced. Queries before the first supplied node (other than the exact reference date) reject. |
| Dirty/clean | Dirty is PV of remaining cash flows; accrued is contractual; clean = dirty − accrued. Thus dirty = clean + accrued. Values are per instrument, not per 100 face. | Pricing can return zero at contractual maturity once no future adjusted payments remain. |
| YTM | Each remaining adjusted payment date has its own yield-time fraction. Periodic DF is `(1+y/m)^(-m*t)`; continuous DF is `exp(-y*t)`. Clean quote is converted to dirty by adding accrued interest. Periodic YTM uses Brent in log-compounding space; continuous YTM uses Brent directly in yield space. | Periodic domain is `y > -m`; continuous yields are unbounded mathematically, but both have finite numeric representability limits. SciPy/math float intermediates mean the whole solver is not arbitrary-precision Decimal. |
| Risk | Macaulay duration is PV-weighted time; periodic modified duration is `Dmac/(1+y/m)`; periodic convexity is `ΣPV*(t²+t/m)/(P*(1+y/m)²)`; continuous modified duration is Macaulay and convexity is `ΣPV*t²/P`. DV01 is positive `dirty*modified*1bp`. | Dated cash flows and configured yield day count/compounding; DV01 is a first-order loss magnitude, not exact one-bp repricing. |
| Sensitivity | Exact dirty-price repricing for each yield shock; accrued interest stays fixed. Reports signed currency/percent changes and duration / duration-plus-convexity Taylor approximations. | Taylor approximations are local and degrade for large shocks. |
| Batch | Sequential, ordered, one result per input. Market-data, validation, and pricing domain errors are row-local; unexpected errors propagate. Snapshot is reused without mutation. | No parallelization; very large batches consume memory proportional to inputs and outcomes. |
| Demand | `Q(P)=Q0*(P/P0)^epsilon`; implementation evaluates the power through Decimal logarithm/exponential at precision 34. Positive baseline quantity/reference price/scenario prices; elasticity may be negative, zero, or positive. | Synthetic/configurable economic assumption; no market observation or calibration is claimed. |

## 4. Independent financial validation

The original audit's environment check reported
`importlib.util.find_spec("QuantLib")` as `None`; this is a historical result,
not a Phase 8.1 validation. No third-party reference library was used.
Independent
test oracles use Python `datetime`, `Fraction`, and `math`, separate from
production day-count, curve, and yield functions. Price/risk oracles consume
the generated dated cash-flow records; separate explicit schedule assertions
check stub dates, dates, redemption count, and accrual boundaries.

| Input / comparison | BondX output | Independent reference | Absolute / relative difference | Tolerance | Result |
|---|---:|---:|---:|---:|---|
| Actual/Actual ISDA, 2019-07-01 to 2021-07-01 | 2 | 2 | 0 / 0 | `<1e-26` absolute | PASS |
| 30/360 US, 2024-02-29 to 2024-08-31 | 0.5 | 0.5 | 0 / 0 | `<1e-26` absolute | PASS |
| Irregular 5-flow bond, INR 1,000 face, 6.7% semiannual coupon, settlement 2024-04-15; flat 3.5% continuous-zero curve, ACT/365F | Dirty `1074.950491590275792996120896` | `1074.9504915902755` | `2.2737367544e-13` / `2.1152013718e-16` | `1e-12` relative | PASS |
| Same irregular bond, YTM generated at 4.3%, ACT/360 yield time, semiannual compounding | `0.04299999999989937` | `0.043` | `1.0062783939e-13` | `1e-10` absolute | PASS |
| Same bond, dirty value at solved yield | `1059.314448462362184601643835` | `1059.3144484621712` | `1.9099388737e-10` / `1.8029952074e-13` | `1e-10` relative | PASS |
| Same bond, Macaulay / modified duration | `1.82560074455889` / `1.78717645086537` years | `1.825600744558876` / `1.7871764508652725` | relative `7.54e-15` / `5.69e-14` | `1e-10` relative each | PASS |
| Same bond, convexity / DV01 | `4.20440463551264` years² / `0.189318183635338` INR | `4.2044046355121845` / `0.18931818363529268` INR | relative `1.08e-13` / `2.37e-13` | `1e-10` relative each | PASS |
| Par bond: INR 1,000 face, annual 5% coupon/yield, 30/360 US, two annual periods | Risk PV approximately 1,000 | Direct two-payment PV 1,000 | Within asserted `1e-12` relative/absolute | `1e-12` | PASS |

The six day-count cases use a day-by-day/year-segment Fraction oracle and a
separate US 30/360 adjustment calculation. Curve interpolation was checked at
four non-node dates across two nonuniformly spaced zero-rate/discount-factor
curves with `1e-15` absolute tolerance. The YTM tests also reconstruct prices
for annual, semiannual, quarterly, monthly, continuous, and exact zero yield.
Tolerances reflect double-precision math/SciPy conversion and are materially
looser than the observed reference differences; no tolerance was relaxed after
seeing a failure.

## 5. Adversarial test scenarios

All 30 requested categories have test or executed-workload evidence. The
reference suite is synthetic and deterministic.

| # | Scenario | Evidence | Status |
|---:|---|---|---|
| 1 | Zero coupon | `tests/unit/test_pricing.py`, `test_cashflow_invariants.py` | PASS |
| 2 | Very low coupon | `tests/stress/test_quantitative_stress.py` | PASS |
| 3 | High coupon | `tests/stress/test_quantitative_stress.py` | PASS |
| 4 | Premium-priced | Offline sample: calculated dirty price exceeds INR 1,000 face; regular premium coupon test | PASS |
| 5 | Discount-priced | Zero-coupon reference price 900 below 1,000 face; yield solver tests | PASS |
| 6 | Near maturity | New one-day remaining-horizon reference test | PASS |
| 7 | Long maturity | Century-maturity solver/risk stress test | PASS |
| 8 | Irregular coupon periods | Short/long first/final stub tests and irregular YTM/risk reference | PASS |
| 9 | Leap-year maturity | New 2028-02-29 maturity schedule test | PASS |
| 10 | Month-end dates | EOM and non-EOM no-drift schedule tests | PASS |
| 11 | Settlement on coupon date | Pricing, YTM, risk, and accrued-interest boundary tests | PASS |
| 12–13 | Immediately before/after coupon date | New 2024-06-29/30 and 2024-07-01 adjusted-payment cases | PASS |
| 14 | Negative yields | Periodic interior and near-boundary plus continuous negative-yield tests | PASS |
| 15 | Flat curve | New independent flat continuous-zero price comparison | PASS |
| 16 | Upward-sloping curve | Bundled synthetic increasing zero-rate nodes | PASS |
| 17 | Downward-sloping curve | Nonuniform reference curve includes a descending zero-rate segment | PASS |
| 18 | Nonuniform node spacing | Four query points across nonuniform nodes | PASS |
| 19 | Missing curve coverage | Market-data and pricing tests assert explicit coverage error | PASS |
| 20 | Duplicate curve nodes | Curve validation test | PASS |
| 21 | Invalid curve inputs | Non-finite/zero DF and overflow tests | PASS |
| 22 | Currency mismatch | Pricing, batch, and API error-isolation tests | PASS |
| 23 | Invalid face value | Pydantic/domain/API validation tests | PASS |
| 24 | Invalid coupon rate | Bond/API validation tests | PASS |
| 25 | Invalid dates | Bond, schedule, settlement, and API validation tests | PASS |
| 26 | Empty batch | Batch unit test | PASS |
| 27 | Large batch | 1,000-bond stress test and automated 10,000-bond test | PASS |
| 28 | Mixed-validity batch | Unit/API tests preserve valid rows and isolate invalid rows | PASS |
| 29 | Extreme valid numerical values | `1e300` notional and representable extreme discount-factor stress cases | PASS |
| 30 | Demand price decreases/equality/increases | Demand tests for signed, zero, negative, and positive elasticity | PASS |

The 10,000-row run used runtime-generated inputs; term construction was outside
the timed pricing section. All 10,000 outcomes succeeded in that workload.

## 6. System invariants

The dedicated `tests/invariants` command passed **4 tests**. Across invariant,
unit, stress, edge-case, and API suites, evidence also covers:

1. Dirty = clean + accrued.
2. Bullet redemption occurs exactly once at maturity.
3. Coupon dates and accrual periods follow contractual schedule inputs.
4. Payment adjustment does not move accrual boundaries.
5. Same-day/earlier adjusted payments are excluded from future pricing.
6. Discount factors must be positive and finite.
7. Interpolation occurs in declared quote space.
8. Out-of-coverage queries reject; extrapolation is disabled.
9. YTM reconstructs the input price within the selected tolerance.
10. DV01 is positive for a positive-yield bump and has documented per-instrument units.
11. Batch ordering and original indices are preserved.
12. Expected row failures do not corrupt successful rows.
13. Unexpected batch/API programming errors propagate or become logged, sanitized 500s.
14. Demand output follows its configurable constant-elasticity equation.

**Invariant coverage:** 14 listed invariant categories have executed evidence;
the standalone invariant directory contains 4 tests, with additional tests in
the domain/API suites.

## 7. Numerical accuracy analysis

The reference comparisons above pass. Day-count computations use Decimal in
production and rational fractions in the reference; curve zero-rate conversion
and yield solving use float-based `exp`/SciPy intermediates. Price and risk
comparison tolerances are relative `1e-10`, yield recovery tolerance is
absolute `1e-10`, and curve query checks use absolute `1e-15`. Observed
irregular-case relative risk differences were between approximately `1e-14`
and `2.4e-13`; the solved-yield error was approximately `1.0e-13`.

No property-based library was introduced. Extreme-value tests demonstrate
explicit rejection when numeric output ceases to be finite/positive. Decimal
API serialization does not imply arbitrary-precision yield solving.

## 8. Performance and memory

### Reproduced pytest-benchmark run

Command:

```powershell
.\.venv\Scripts\python.exe -m pytest tests\performance\bench_pricing.py -q --benchmark-min-rounds=5 --benchmark-max-time=0.25 --benchmark-warmup=on
```

Result: **9 passed in 12.80s**. Python 3.12.0, Windows 11 build 10.0.26300,
Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs; pytest-benchmark
5.3.1. Input fixtures were constructed outside benchmarked function calls;
warm-up was enabled, minimum five rounds, maximum 0.25 seconds per case.
Current medians are from one benchmark session (the recorded Phase 5 values
below were medians of three sessions), so differences are indicative and not a
controlled before/after experiment.

| Workload | Current one-session median | Recorded Phase 5 final median | Observation |
|---|---:|---:|---|
| Single pricing | 11.70 us | 14.60 us | Current session lower; not a controlled speedup claim |
| YTM | 29.10 us | 37.60 us | Same caveat |
| Risk | 197.60 us | 252.70 us | Same caveat |
| Three-shock sensitivity | 440.30 us | 562.85 us | Same caveat |
| 250 demand scenarios | 7.943 ms | 10.603 ms | Current session lower; prior Phase 5 demand result was 2% slower than its baseline |
| Batch 1 / 10 / 100 / 1,000 | 12.50 us / 1.337 ms / 39.809 ms / 428.333 ms | 15.90 us / 1.751 ms / 51.213 ms / 552.779 ms | Indicative only; different session count |

The Phase 5 historical baseline/final comparison in README/SUBMISSION is not
recomputed against pre-optimization source in this audit. No unmeasured
improvement is claimed.

### Separate synthetic scaling run

One `time.perf_counter()` run per batch size, inputs and snapshot constructed
outside the timed section, no warm-up/repetition; therefore these measurements
are operational stress evidence, not benchmark confidence intervals:

| Bonds | Elapsed | Latency/bond | Throughput | Row failures |
|---:|---:|---:|---:|---:|
| 1 | 0.000055 s | 0.0546 ms | 18,315/s | 0 |
| 10 | 0.001438 s | 0.1438 ms | 6,954/s | 0 |
| 100 | 0.038200 s | 0.3820 ms | 2,618/s | 0 |
| 1,000 | 0.402446 s | 0.4024 ms | 2,485/s | 0 |
| 10,000 | 4.143094 s | 0.4143 ms | 2,414/s | 0 |

Separately, `tracemalloc` reported **6,146,220 bytes peak Python-traced heap**
for 10,000 outcomes after inputs were constructed. This excludes input object
memory and is not process RSS or total container memory. No 10,000-row
latency/memory claim is extrapolated.

## 9. API and Docker validation

**Automated:** Existing API tests exercise all nine routes, decimal-string
responses, clean/dirty YTM basis, invalid data, unknown snapshots, error
envelopes, batch isolation/order, and unexpected error sanitization.

**Live container:** Image user inspected as `bondx`; Docker health reached
`healthy`. Real localhost HTTP results:

| Check | Result |
|---|---|
| `GET /health` | 200 |
| Valid `POST /v1/pricing` | 200 |
| Mixed valid/currency-mismatch `POST /v1/pricing/batch` | 200; row statuses success/failure |
| Invalid face value `POST /v1/pricing` | 422, `request_validation_error` |

The cold one-command evaluation was run exactly as documented:

```powershell
python -m src.api.run_evaluation
```

Exit code **0**, wrapper-reported complete image build plus container sample
evaluation **29.312s**, below 180 seconds. The bundled snapshot is deterministic;
the evaluation makes no live market-data calls. Docker build necessarily pulls
the pinned base/dependencies when unavailable locally; that is separate from
the offline evaluation data path.

The pinned Python 3.12.12 slim base digest and non-root Docker configuration
were inspected. Docker image runtime versions matched all **19/19** entries in
`requirements-runtime.lock.txt`; build and evaluation succeeded.

## 10. Demand elasticity audit

The implemented formula is `Q(P)=Q0*(P/P0)^epsilon`; input checks require
positive finite `Q0`, `P0`, and scenario price, while elasticity may be
negative, zero, or positive. Tests confirm baseline-price identity, positive
and negative price moves, both elasticity signs, zero elasticity, ordered
scenarios, and extreme numeric failure behavior.

**PASS:** Mathematical projection and configured inputs are tested.
**NOT SUPPORTED:** Empirical calibration, observed demand, market fitting, and
causal interpretation. No such claim should be made.

## 11. Bugs and defects found

**No production financial/API defect was demonstrated** in the audit cases.
No production code correction was made.

Two non-calculation readiness findings:

1. **FAIL — Submission test count is stale.** `SUBMISSION.md` says 155 tests;
   this audit's final suite contains 188 after adding tests. The submission
   evidence should be reconciled before final freeze.
2. **FAIL — Local environment does not exactly match runtime lock.** The
   project `.venv` has `idna 3.20`, while `requirements-runtime.lock.txt`
   requires `idna 3.21`. `pip check` is clean and Docker contains the pinned
   `idna 3.21`, but the local development environment is not an exact runtime
   lock realization.

The weekend-settlement/coupon-boundary behavior described in Section 3 is
explicitly reproduced and internally consistent with the separation of
contractual accrual and adjusted payment dates. It remains a market-calendar
limitation, not a demonstrated arithmetic defect.

## 12. Corrections and changes made

- Added 27 parameterized/ordinary tests in
  `tests/stress/test_independent_validation.py`.
- Added this audit report.
- Changed **no** financial formulas, domain behavior, API behavior, dependency
  manifests, Docker settings, or existing tests.
- The original audit did not install dependencies; its QuantLib-unavailable
  observation is historical and was not a Phase 8.1 comparison.

## 13. Remaining risks and unsupported features

- No QuantLib or other market-grade independent library comparison was
  performed; references are small independent calculations.
- Coupon stubs use the selected day-count fraction directly; Actual/Actual
  ICMA reference periods are not implemented.
- Only bullet principal repayment is implemented.
- No public holidays, business-day settlement validation, ex-coupon rules,
  live market data, credit/default modeling, or empirical demand calibration.
- Curves reject out-of-node coverage and do not enforce discount-factor
  monotonicity/no-arbitrage.
- Yield solving and zero-rate exponentials use binary floating-point
  intermediates.
- Historical Phase 5 measurements were not recreated from the pre-optimization
  source; current benchmark comparisons are not a controlled A/B experiment.
- Clean development-lock installation was not performed. The runtime lock was
  verified by actual Docker build and installed-version inspection.
- `SUBMISSION.md` and the local environment pin mismatch should be corrected
  or explicitly reconciled before freeze.

## 14. Competition-readiness assessment

**Calculation and runtime evidence: PASS for audited scope.**
**Complete independent market-library validation: NOT VERIFIED.**
**Final submission readiness: NOT READY TO FREEZE** until the stale
`SUBMISSION.md` test count and local development-lock drift are resolved and
the final validation is repeated. Passing tests alone is not represented as
proof of market-wide correctness.

## Exact audit commands and outcomes

| Command | Outcome |
|---|---|
| `python -m pytest -q` (before additions) | 161 passed in 1.74s |
| `.\.venv\Scripts\python.exe -m pytest tests\stress\test_independent_validation.py -q` | 27 passed in 4.71s |
| `.\.venv\Scripts\python.exe -m pytest tests\invariants -q` | 4 passed |
| `.\.venv\Scripts\python.exe -m pytest -p no:hypothesispytest -q` | 188 passed in 5.93s |
| `.\.venv\Scripts\python.exe -m pytest tests\performance\bench_pricing.py -q --benchmark-min-rounds=5 --benchmark-max-time=0.25 --benchmark-warmup=on` | 9 passed in 12.80s |
| `.\.venv\Scripts\python.exe -m pip check` | No broken requirements |
| Runtime lock version check inside `bondx-evaluator:local` | 19 pins matched |
| `.venv` versus runtime lock check | One mismatch: `idna` 3.20 installed, 3.21 pinned |
| `.\.venv\Scripts\python.exe -m compileall -q src tests` and core imports | Passed |
| `python -m src.api.run_evaluation` | Exit 0; 29.312s |
| Live Docker HTTP/health check | Health healthy; pricing/batch 200; invalid request 422 |

## 15. Final documentation and reproducibility follow-up

The findings and readiness conclusion in Sections 1, 11, 13, and 14 describe
the state at the time of the adversarial audit. The documentation and local
environment issues have since been reconciled:

- `SUBMISSION.md` then reported 188 tests, the adversarial/reference coverage,
  the synthetic 10,000-bond result, the then-recorded QuantLib status, and both recorded
  cold Docker measurements. It contains the required eight sections and is
  780 whitespace-delimited words.
- `idna==3.21` was installed into the project `.venv` from the existing pinned
  development lock; no dependency lock was changed. The final environment
  matched all 29 development pins, and `pip check` found no broken requirements.
- Final validation: `.\.venv\Scripts\python.exe -m pytest -p
  no:hypothesispytest -q` passed 188 tests in 6.33s; compileall and core
  imports passed.
- The final cold `python -m src.api.run_evaluation` completed with exit code 0.
  The wrapper measured image build plus full offline evaluation at 28.969s
  (the outer process measured 29.025s), below the 180-second limit. The
  deterministic sample evaluation passed all nine checks.
- After that build, the Docker runtime image matched all 19 runtime lock pins.
  Documentation validation passed. No dependencies or lock files were changed.

These results resolve the stale test-count and development-environment findings.
They do not resolve the documented market-model limitations or provide a
QuantLib comparison. This follow-up supersedes the earlier "NOT READY TO
FREEZE" conclusion only with respect to the corrected documentation and
dependency reproducibility checks; a final freeze decision remains with the
project owner.

## 16. Post-audit precision correction, performance, and load results

This section records the later numerical correction and current verification.
Earlier sections are retained as historical audit snapshots; this section
supersedes their test-count, YTM-residual, benchmark, stress, and cold-Docker
figures for the current working tree.

### Numerical regression and correction

A focused independent repricing case showed that the former solver residual
could be zero in Brent's float log-price function while repricing the returned
Decimal yield produced a nonzero log-price difference of about `-2.95e-16`.
The solver now converts very negative periodic roots back to yields using
Decimal exponentiation and reports `ln(repriced_dirty / target_dirty)` at the
returned yield. The regression case returns yield `0.05000000000000035` and
residual `-2.9500000000000004351250000000000855745833333333523e-16`; an
independent calculation gives the same residual (difference `0e-65`).

The periodic discount-factor path also avoids cancellation near `y = -m` by
forming `(m+y)/m` in Decimal and taking its Decimal logarithm before float
conversion. For annual yield `-0.9999999999995`, the prior float path had
relative error about `8.89e-5`; the current value is
`2000000000000.002` against a Decimal reference of `2e12`, relative error
`1e-15`. This preserves the mathematical compounding formula and yield domain;
it changes only the numerical evaluation near the boundary. Explicit
overflow/underflow failures remain tested. SciPy and float intermediates mean
the solver is not arbitrary-precision.

### Current automated and dependency verification

- Full suite: **203 passed**. It includes the earlier 27 independent and
  adversarial reference tests plus 15 focused numerical/load-tool tests.
- API integration subset: **23 passed**.
- Stress, edge-case, and invariant subset: **54 passed**.
- Focused numerical and load tests: **49 passed**.
- Development lock: **29/29 exact** against installed distributions;
  `pip check` reported no broken requirements.
- Docker runtime lock: **19/19 exact** in the running image.
- Python 3.12.0 project imports passed. All source and test modules were
  compiled from source without creating bytecode caches.
- The earlier audit recorded QuantLib as unavailable at that time; Phase 8.1
  did not import or use it. Independent date, Fraction, and math references
  were used.

### Repeated synthetic pricing benchmarks

Command for each of three post-correction sessions:

```powershell
.\.venv\Scripts\python.exe -m pytest -p no:cacheprovider -p no:hypothesispytest tests\performance\bench_pricing.py -q --benchmark-min-rounds=5 --benchmark-max-time=0.25 --benchmark-warmup=on
```

Each session passed all 9 benchmarks. Session durations were 27.30, 14.45, and
14.54 seconds. Current medians are the median of those three session medians;
the range shows their minimum and maximum. The comparison values are the
recorded Phase 5 final medians, from a different period and not a controlled
before/after experiment.

| Operation | Phase 5 final median | Current median | Current session range |
|---|---:|---:|---:|
| Single pricing | 14.60 us | 14.60 us | 14.50-14.80 us |
| YTM | 37.60 us | 48.30 us | 48.00-48.40 us |
| Risk | 252.70 us | 266.50 us | 266.00-267.00 us |
| Three-shock sensitivity | 562.85 us | 596.00 us | 585.90-604.60 us |
| 250 demand scenarios | 10.603 ms | 10.492 ms | 10.442-10.907 ms |
| Batch, 1 bond | 15.90 us | 15.90 us | 15.80-43.80 us |
| Batch, 10 bonds | 1.751 ms | 1.811 ms | 1.765-5.224 ms |
| Batch, 100 bonds | 51.213 ms | 51.638 ms | 50.635-151.039 ms |
| Batch, 1,000 bonds | 552.779 ms | 543.628 ms | 541.026-897.769 ms |

The observed YTM median is 28.5% above the Phase 5 final median. This is
consistent with adding a returned-yield reprice and residual validation, but
the sessions are not a controlled A/B test. The broad ranges, especially for
batch cases, show environmental timing noise. Single-run `cProfile` of 1,000
YTM calls recorded 224,001 calls in 0.137178 seconds; `_repriced_dirty_price`
accounted for 9.192 ms cumulative under profiler overhead. A single profiled
1,000-bond batch recorded 2,962,092 calls; cash-flow and coupon-schedule
generation were the largest cumulative components, followed by curve
discount-factor lookups. No new caching or formula change was justified by
these measurements.

The 10,000-bond workload was repeated three times with input generation outside
the timed section:

| Run | Elapsed | Throughput | Row failures |
|---:|---:|---:|---:|
| 1 | 5.509420 s | 1,815.1 bonds/s | 0 |
| 2 | 5.580482 s | 1,792.0 bonds/s | 0 |
| 3 | 5.483878 s | 1,823.5 bonds/s | 0 |

Median: **5.509420 seconds**, **1,815.1 bonds/second**; range:
**5.483878-5.580482 seconds**. The earlier 4.143094-second result was one
historical run. It is not directly comparable to the repeated measurement and
neither is a production-market throughput claim. **This workload is distinct
from the Phase 8.1 dynamic 10,000-bond workload, which priced 10,000 distinct
economic bond configurations across 96 curves in 2.389 seconds (Section 17.1
and Section 17.4).** The earlier workload contains only 180 distinct economic
bond configurations and uses one curve; the Phase 8.1 workload uses unique
bond configurations and a diverse curve pool. The timings therefore describe
different workloads and should not be interpreted as a like-for-like speed
comparison.

### Concurrent API load matrix

Command:

```powershell
.\.venv\Scripts\python.exe -m tests.performance.api_load --base-url http://127.0.0.1:8000 --requests-per-endpoint 100 --concurrency 1 5 10 25 --batch-size 10
```

The test ran against one local Uvicorn process using the bundled synthetic
snapshot. Each endpoint/concurrency pair performed 100 measured requests;
setup and warm-up calls were excluded, leaving **2,400 measured HTTP requests**.
A request counts as successful when it returns HTTP 200 with parseable JSON.
This does not establish that all individual batch rows succeeded. Latency is
`urllib` wall-clock time, nearest-rank percentiles, including local connection
setup. Throughput is requests per second; batch rows contain 10 bonds.

| Endpoint | Concurrency | p50 ms | p95 ms | p99 ms | Requests/s | Failures |
|---|---:|---:|---:|---:|---:|---:|
| Health | 1 | 1.939 | 23.786 | 25.175 | 128.0 | 0 |
| Health | 5 | 4.032 | 20.854 | 26.879 | 791.2 | 0 |
| Health | 10 | 9.595 | 24.006 | 26.484 | 729.2 | 0 |
| Health | 25 | 28.564 | 31.649 | 34.179 | 827.7 | 0 |
| Snapshot detail | 1 | 1.695 | 20.372 | 26.092 | 167.5 | 0 |
| Snapshot detail | 5 | 4.117 | 19.099 | 22.550 | 796.4 | 0 |
| Snapshot detail | 10 | 12.755 | 28.387 | 32.410 | 633.4 | 0 |
| Snapshot detail | 25 | 35.719 | 55.475 | 56.262 | 602.3 | 0 |
| Pricing | 1 | 2.150 | 21.426 | 25.717 | 136.2 | 0 |
| Pricing | 5 | 4.726 | 21.215 | 23.817 | 623.5 | 0 |
| Pricing | 10 | 10.168 | 25.014 | 29.911 | 759.3 | 0 |
| Pricing | 25 | 35.333 | 38.014 | 40.234 | 680.5 | 0 |
| YTM | 1 | 3.676 | 24.127 | 27.858 | 102.7 | 0 |
| YTM | 5 | 5.467 | 21.517 | 23.899 | 581.7 | 0 |
| YTM | 10 | 11.710 | 28.360 | 33.059 | 659.6 | 0 |
| YTM | 25 | 37.086 | 40.551 | 41.898 | 647.3 | 0 |
| Risk | 1 | 2.409 | 24.790 | 26.596 | 127.1 | 0 |
| Risk | 5 | 5.328 | 20.245 | 23.522 | 691.1 | 0 |
| Risk | 10 | 12.239 | 24.473 | 29.376 | 681.6 | 0 |
| Risk | 25 | 34.778 | 38.009 | 38.970 | 688.3 | 0 |
| Batch, 10 bonds | 1 | 3.391 | 25.095 | 27.016 | 132.0 | 0 |
| Batch, 10 bonds | 5 | 10.889 | 25.081 | 27.575 | 386.7 | 0 |
| Batch, 10 bonds | 10 | 24.484 | 36.048 | 42.028 | 380.2 | 0 |
| Batch, 10 bonds | 25 | 66.681 | 71.276 | 72.905 | 365.0 | 0 |

The concurrent measurements are local single-process evidence, not multi-worker
or production-capacity results. The HTTP client opens ordinary local requests;
no external market-data service is involved.

### Cold Docker and live HTTP verification

The documented command was run exactly:

```powershell
python -m src.api.run_evaluation
```

Exit code **0**; the wrapper measured the no-cache Docker build and complete
sample evaluation at **40.344 seconds**, under 180 seconds. The base image was
already present locally; pinned dependencies were reinstalled. All nine sample
checks passed and printed calculated financial values from the bundled
synthetic snapshot. No live market-data request was made.

A separate real HTTP run reached Docker health `healthy` as the non-root
`bondx` user. Runtime pins matched **19/19**. Health and pricing returned 200;
two-bond batch pricing returned 200 with ordered outcomes `0,1`; invalid face
value returned 422 with `request_validation_error`. The container was stopped
after verification.

No dependencies or lock files were changed in this follow-up.

## 17. Phase 8 dynamic generalization and adversarial audit

This update adds only test-support code and documentation. No production
financial formula, API behavior, dependency lock, Docker configuration, or
benchmark implementation was changed.

### 17.1 Generator methodology and economic uniqueness

`tests/stress/configuration_generator.py` uses `random.Random(20261204)` for
bond terms and deterministic seeded formulas for its curve pool. It creates
validated `BondTerms` and matching immutable snapshots at runtime. IDs and
versions are deliberately excluded from uniqueness. Canonical bond identity
includes face, currency, coupon and frequency, issue/maturity/settlement,
explicit first/last coupon dates, end-of-month, coupon and yield day counts,
business-day/calendar conventions, effective redemption, and compounding.
Curve identity includes reference date, currency, quote representation,
interpolation/extrapolation conventions, and every node date and normalized
quote. Bond-curve identity is the pair of those canonical identities.

The pre-existing `tests/performance/workloads.py` generator was also measured
with the same economic-field definition. Its 1,000-row workload contains 180
distinct bond configurations (82.0% duplicate rate); its 10,000-row workload
also contains 180 (98.2% duplicate rate). Both use one INR discount-factor
curve with 32 nodes, so there are 180 distinct bond-curve combinations and one
curve configuration. It intentionally creates zero invalid inputs. Its
10,000-success result remains a valid execution result, but is not evidence of
10,000 distinct economic configurations.

The Phase 8.1 generator produced 1,200 records: **1,200 distinct bonds, 96
distinct curves, 1,200 distinct bond-curve combinations, and zero duplicate
bond or combination configurations**. Hashing excludes IDs and descriptive
metadata. The 96 curves comprise 48 continuous-zero-rate and 48
discount-factor representations, eight matching currencies, four curve
shapes, four node spacings (monthly, quarterly, semiannual, annual), six
reference dates, and 65–840 nodes per curve. The generated terms use all four
implemented day counts, four coupon frequencies plus zero coupon, five
compounding conventions, all four business-day rules, `NONE` and
`WEEKENDS_ONLY`, four face-value levels, and optional non-par redemption.
They include 204 zero coupons, 327 explicit first coupons and 247 explicit
last coupons; maturity spans 30–12,775 days. Eight currencies are tested only
against same-currency curves; FX conversion is not supported.

### 17.2 Development and held-out separation

The fixed-seed set is split by generation order into **960 development bonds
across 48 curves** and **240 held-out bonds across 48 different curves**.
Development and held-out bond, curve, and bond-curve key intersections are all
zero. Each curve pool contains all eight currencies, both quote
representations, four curve shapes, and four node spacings. All 240 held-out
rows were priced and passed clean/dirty/accrued, redemption-count, currency,
result-order, and snapshot invariants. Independent references cover 48
held-out schedules/prices/accruals, 16 held-out YTM and risk cases, and 8
yield-shock cases. This is synthetic out-of-sample validation from the same
generator, not independent market data or real-world market validation.

### 17.3 Independent references, adversarial inputs, and metamorphic checks

Independent test helpers use calendar/date arithmetic and `Fraction` for the
four supported day counts, explicit coupon-date generation, weekend
adjustment, coupon/redemption arithmetic, and accrued interest. A separate
curve reference scans nodes and interpolates in the declared quote space;
Decimal exponential calculations are used for reference discount factors.
YTM, risk, and shock references discount each dated cash flow independently.
Demand reference values use the standard-library `math` log/exponential
formula. Tolerances are unchanged by prior failures: dates and principal
counts are exact; cash-flow amounts use `1e-25`, accrued uses `1e-24`, curve
DFs use `1e-15`, DCF prices use `1e-12`, risk uses `1e-10`, independent
returned-yield residual uses `1e-9`, and demand uses `2e-14` relative
tolerance. Float-based standard-library demand references and production
SciPy/math intermediates limit numerical conclusions; this is not
arbitrary-precision validation.

The new invalid-input generator supplies **10 invalid bond payloads** and
**5 invalid curve payloads** (including malformed frequencies/currencies,
inconsistent dates/calendars, non-finite face/curve values, duplicate or
unsorted nodes, and non-positive discount factors). Separate runtime tests
reject missing curve coverage and currency mismatch. The 15 generated invalid
payloads are not included in successful pricing counts. Existing tests also
cover leap/month-end schedules, near-boundary negative yields, and extreme
finite/unrepresentable values.

Initial generator validation found terms whose weekend-adjusted coupon dates
collided. The generator now checks adjusted-date uniqueness and retries those
candidates before returning a valid case; none enter the priced corpus. A
proportional-scaling assertion allows `1e-25` relative tolerance for Decimal
operation rounding; no production validation or financial tolerance changed.

Generated metamorphic checks confirm: increasing a positive flat zero rate
lowers PV for fixed positive flows; increasing a positive coupon raises dirty
price; proportional scaling of face and redemption scales accrued and prices
within Decimal rounding tolerance; clean plus accrued equals dirty; batch
outcomes match individual pricing in input order; and solved yields reprice
within the stated tolerance. Equivalent zero-rate and discount-factor curves
are compared at their exact shared node dates only, avoiding a claim that
linear interpolation in different quote spaces is equivalent between nodes.

### 17.4 Reproducible stress results

Command:

```powershell
.\.venv\Scripts\python.exe -B -m tests.stress.run_dynamic_workloads --sizes 1000 10000 25000 --memory-sizes 10000
```

Inputs were generated before timing. Generation and sequential per-record
pricing are timed separately; group preparation is excluded from pricing time.
The runner counts successful rows, recognized domain exceptions, and
unexpected exceptions separately. Unexpected exceptions are included with
type/message in the report and cause a nonzero exit. The memory figure is a
separate `tracemalloc` replay and excludes generated input/snapshot objects; it
is Python-traced heap, not process RSS or total container memory.

| Records | Distinct bonds | Curves | Bond-curve pairs | Generation s | Pricing s | Records/s | Success | Expected domain failures | Unexpected failures | Peak traced bytes |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1,000 | 1,000 | 96 | 1,000 | 0.197 | 0.242 | 4,139 | 1,000 | 0 | 0 | Not measured |
| 10,000 | 10,000 | 96 | 10,000 | 1.007 | 2.389 | 4,186 | 10,000 | 0 | 0 | 309,580 |
| 25,000 | 25,000 | 96 | 25,000 | 3.177 | 7.743 | 3,229 | 25,000 | 0 | 0 | Not measured |

These are deterministic synthetic workloads on the current Windows/Python
environment, not production throughput claims; timings are one run and are not
reproducible performance guarantees. Invalid inputs were exercised by tests
separately and were never counted as successful stress rows. This
runner now prices per record to account for unexpected exceptions; its memory
figure is not comparable to the prior batch-outcome replay. The recorded
10,000-row memory replay also had 10,000 successes, zero expected domain
failures, and zero unexpected exceptions.

### 17.5 Test, benchmark, dependency, and Docker verification

- Baseline before Phase 8: **203 passed**. Final full suite:
  `.\.venv\Scripts\python.exe -B -m pytest -p no:cacheprovider -p no:hypothesispytest -q`
  — **231 passed in 17.25s**. The targeted dynamic module passed **28 tests
  in 8.49s**.
- Existing performance suite: **9 passed in 15.55s**. This is one noisy
  verification run, not a controlled performance comparison; prior
  triplicate benchmark medians remain the recorded performance baseline.
- **63** Python files compiled from source and **32** source modules imported.
  The development lock matched **29/29** pinned package versions in the project
  environment. The Docker runtime image matched **19/19** pinned versions in
  `requirements-runtime.lock.txt`. `pip check` reported no broken requirements.
- The documented command `python -m src.api.run_evaluation` performed a Docker
  build and complete deterministic offline evaluation. Exit code **0**;
  **21.125 seconds** total, below the 180-second
  requirement; all **9**
  evaluation checks passed. Pinned runtime dependencies were installed during
  the build; the measured run does not establish a base-image pull from an
  empty Docker cache.

### 17.6 Supported scope and remaining limitations

No unsupported convention was silently generated: day counts are ISDA,
ACT/360, ACT/365 Fixed, and 30/360 US; coupon frequencies are annual,
semiannual, quarterly, and monthly; calendars are only `NONE` and
`WEEKENDS_ONLY`; curve interpolation is linear in zero-rate or discount-factor
space with no extrapolation. Coupon stubs use contractual endpoints and the
selected day count; Actual/Actual ICMA reference-period conventions are not
implemented. Public holidays, floating-rate coupons, amortization, embedded
options, FX conversion, and calibrated/live market data remain unsupported.
Generated cases do not establish production generalization or market accuracy.
The previous Phase 8 audit recorded a QuantLib module spec; Phase 8.1 did not
import or use QuantLib. No external financial library comparison or dependency
is claimed.
