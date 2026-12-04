# Yubi Engineering Campus Challenge Submission

- **Problem Number & Title:** Problem Statement 1 — High-Precision Bond Pricing Engine
- **Candidate Name:** Ganeshpriyan M
- **Institution & Roll Identifier:** Madras Institute of Technology (MIT), Anna University | 2023503505
- **GitHub Repository Link:** https://github.com/Ganeshpriyan1011/yubi-bondx
- **Target Commit Hash:** [REPLACE WITH EXACT FINAL 7–40 CHARACTER SHA]

## 1. Problem Definition

BondX provides deterministic bond valuations across conventions, irregular schedules, market snapshots, settlements, and risk measures. Contractual accrual, adjusted payment dates, yield times, and curve-reference dates remain distinct.

## 2. Solution Approach with usecase

Workflow:

1. Select bond terms and market snapshot.
2. API validates terms, snapshot ID, and currency compatibility.
3. Engine builds contractual cash flows and adjusted payment dates.
4. Pricing discounts remaining flows and returns dirty, accrued, and clean values.
5. YTM solves dated flows and reprices the returned yield.
6. Risk and sensitivity calculate duration, convexity, DV01, and shocked prices.
7. API returns typed results or structured errors.

Decimal inputs and financial outputs are retained where practical, but curve exponentiation and YTM solving use float/SciPy intermediates; this is not arbitrary-precision computation. Strict curve coverage rejects extrapolation.

## 3. User Interface Design wherever applicable

Swagger/OpenAPI and HTTP are the interface; no graphical frontend exists. Run `python -m src.api.run_evaluation` for offline synthetic evaluation. Example request:

```json
{"market_data_snapshot_id":"sample-inr-v1",
 "bond":{"instrument_id":"SAMPLE-INR-5Y","face_value":"1000",
 "coupon_rate":"0.045","currency":"INR"}}
```

## 4. System Architecture & Technical Approach

Frozen Pydantic terms and snapshots feed convention, schedule, and cash-flow modules for day counts, stubs, coupons, and adjustments. Curves linearly interpolate zero rates or discount factors; DCF uses `DF(payment)/DF(settlement)` and rejects uncovered dates. Clean = dirty − accrued; redemption occurs once. Periodic YTM uses Brent in log space (`y > -m`); continuous YTM solves in yield space. Brent's bracketed solver provides robust convergence without derivatives; yield-domain and repricing-residual checks validate the result. Dated cash flows drive duration, convexity, positive DV01, and sensitivity; demand uses constant elasticity. Typed FastAPI and non-root Docker expose the engine. Float intermediates limit precision.

## 5. Invariants, Concurrency & Edge Conditions

Invariants: clean = dirty − accrued; principal occurs once; adjusted payments on or before settlement are excluded; extrapolation is rejected and valuation dates require curve coverage. Batches preserve order, isolate expected row errors, and propagate unexpected errors. Invalid inputs receive structured validation errors. The 231-test suite covers stubs, leap/EOM dates, settlement boundaries, negative/near-boundary yields, curve interpolation/coverage, overflow/underflow, currency mismatch, and mixed batches. Split: 960 development bonds/48 curves; 240 held-out bonds/48 disjoint curves; zero bond, curve, or pair overlap. Public holidays are unsupported.

## 6. Empirical Benchmarks & Performance Metrics

Python 3.12.0; Windows 11 build 10.0.26300; Intel64 Family 6 Model 183 Stepping 1; 24 logical CPUs. Three warmed sessions (at least five rounds; 0.25-second per-case cap); medians.

| Workload | Median |
|---|---:|
| Single pricing / YTM | 14.60 / 48.30 µs |
| Risk / three-shock sensitivity | 266.50 / 596.00 µs |
| 250 demand scenarios | 10.492 ms |
| Batch 1 / 10 / 100 / 1,000 bonds | 15.90 µs / 1.811 ms / 51.638 ms / 543.628 ms |

YTM: 48.30 µs versus Phase 5's 37.60 µs (+28.5%) after returned-yield repricing; not a controlled A/B comparison. Three synthetic 10,000-bond runs: 5.509-second median, 1,815 bonds/s (5.484–5.580), zero row failures; construction excluded. API load: one local Uvicorn process, 2,400 HTTP requests, six endpoints, 100 each at concurrency 1/5/10/25. Success means HTTP 200 plus parseable JSON, not batch-row success. At concurrency 25, pricing p50/p95/p99 was 35.333/38.014/40.234 ms; 10-bond batch was 66.681/71.276/72.905 ms. No-cache Docker evaluation: **21.125 seconds**. Results are synthetic and machine-specific, not production guarantees.

## 7. Trade-Off Analysis & Scalability Limits

At 10× scale, these are projections, not measurements; none is implemented. The main throughput bottleneck is sequential per-bond processing, especially repeated curve-date searches and YTM solving.

- **Batch:** bounded workers can preserve order/isolation but add scheduling and CPU/memory contention.
- **Curve:** snapshot/date caching saves searches but costs memory.
- **Schedules:** terms/convention/calendar caching saves regeneration but costs memory; incomplete keys risk incorrect reuse.
- **API:** tests use one Uvicorn process; load-balanced workers require measurement and add deployment complexity.
- **Large batches:** bounded job queues, admission limits, and status retrieval avoid long synchronous requests but add state and operational complexity.

Current scope: O(log n) curve lookup, sequential batches, synthetic curves, uncalibrated demand, weekends-only calendars; no credit, amortization, or options.

## 8. AI Assistance Audit Log (Mandatory)

GitHub Copilot Agent and ChatGPT assisted implementation, debugging, test generation, documentation, and review. An AI-assisted YTM implementation treated Brent's internal root residual as sufficient; repricing the returned Decimal yield exposed a `−2.95e−16` log-price residual. The solver was corrected to reprice the returned yield and report that residual. Near-boundary discounting gained a Decimal logarithm and regression tests. Independent reference calculations covered these corrections, not every AI contribution.