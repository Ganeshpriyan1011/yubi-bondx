"""Reproducible concurrent synthetic API load test for a local BondX server."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import json
import math
import sys
import time
from typing import Any, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from src.api.sample_data import SAMPLE_SNAPSHOT_ID, sample_bond_payload


@dataclass(frozen=True)
class EndpointSpec:
    name: str
    method: str
    path: str
    body: dict[str, Any] | None = None


@dataclass(frozen=True)
class RequestResult:
    status_code: int | None
    latency_ms: float
    error: str | None
    response: Any = None


ENDPOINT_NAMES = ("health", "snapshot", "pricing", "ytm", "risk", "batch")
DEFAULT_CONCURRENCY = (1, 5, 10, 25)


def _send(
    base_url: str,
    endpoint: EndpointSpec,
    timeout: float,
) -> RequestResult:
    body = (
        None
        if endpoint.body is None
        else json.dumps(endpoint.body, separators=(",", ":")).encode("utf-8")
    )
    request = Request(
        base_url.rstrip("/") + endpoint.path,
        data=body,
        headers={"Content-Type": "application/json"},
        method=endpoint.method,
    )
    started = time.perf_counter()
    try:
        with urlopen(request, timeout=timeout) as response:
            status_code = response.status
            raw_body = response.read()
    except HTTPError as error:
        status_code = error.code
        try:
            raw_body = error.read()
        finally:
            error.close()
    except (TimeoutError, URLError, OSError) as error:
        return RequestResult(
            status_code=None,
            latency_ms=(time.perf_counter() - started) * 1000,
            error=type(error).__name__,
        )

    elapsed_ms = (time.perf_counter() - started) * 1000
    try:
        response_body = json.loads(raw_body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return RequestResult(
            status_code=status_code,
            latency_ms=elapsed_ms,
            error=f"http_{status_code}:invalid_json",
        )

    if status_code != 200:
        error = (
            response_body.get("error", {}).get("code")
            if isinstance(response_body, dict)
            else None
        )
        error_key = f"http_{status_code}"
        if error:
            error_key = f"{error_key}:{error}"
        return RequestResult(status_code, elapsed_ms, error_key, response_body)

    return RequestResult(status_code, elapsed_ms, None, response_body)


def percentile(values: Sequence[float], quantile: float) -> float:
    """Return a nearest-rank percentile from a non-empty sequence."""
    if not values:
        raise ValueError("percentile requires at least one observation")
    if not 0 <= quantile <= 1:
        raise ValueError("quantile must be between zero and one")
    ordered = sorted(values)
    index = max(0, math.ceil(quantile * len(ordered)) - 1)
    return ordered[index]


def summarize_results(
    results: Sequence[RequestResult],
    *,
    concurrency: int,
    elapsed_seconds: float,
) -> dict[str, Any]:
    if not results:
        raise ValueError("at least one request result is required")
    if elapsed_seconds <= 0 or not math.isfinite(elapsed_seconds):
        raise ValueError("elapsed time must be positive and finite")

    latencies = [result.latency_ms for result in results]
    errors = Counter(
        result.error
        for result in results
        if result.error is not None
    )
    successful = sum(
        result.status_code == 200 and result.error is None
        for result in results
    )
    total = len(results)
    return {
        "concurrency": concurrency,
        "requests": total,
        "successful": successful,
        "failed": total - successful,
        "error_distribution": dict(sorted(errors.items())),
        "p50_ms": percentile(latencies, 0.50),
        "p95_ms": percentile(latencies, 0.95),
        "p99_ms": percentile(latencies, 0.99),
        "elapsed_seconds": elapsed_seconds,
        "requests_per_second": total / elapsed_seconds,
        "successful_requests_per_second": successful / elapsed_seconds,
    }


def _require_success(
    base_url: str,
    endpoint: EndpointSpec,
    timeout: float,
) -> dict[str, Any]:
    result = _send(base_url, endpoint, timeout)
    if result.error is not None or not isinstance(result.response, dict):
        raise RuntimeError(
            f"setup request {endpoint.name} failed: "
            f"status={result.status_code}, error={result.error}"
        )
    return result.response


def _endpoints(
    base_url: str,
    timeout: float,
    batch_size: int,
) -> tuple[EndpointSpec, ...]:
    bond = sample_bond_payload()
    health = EndpointSpec("health", "GET", "/health")
    snapshot = EndpointSpec(
        "snapshot",
        "GET",
        f"/v1/market-data/snapshots/{SAMPLE_SNAPSHOT_ID}",
    )
    pricing = EndpointSpec(
        "pricing",
        "POST",
        "/v1/pricing",
        {"bond": bond, "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID},
    )

    _require_success(base_url, health, timeout)
    _require_success(base_url, snapshot, timeout)
    price_response = _require_success(base_url, pricing, timeout)
    ytm = EndpointSpec(
        "ytm",
        "POST",
        "/v1/yield-to-maturity",
        {
            "bond": bond,
            "market_price": price_response["dirty_price"],
            "market_price_type": "dirty",
        },
    )
    ytm_response = _require_success(base_url, ytm, timeout)
    risk = EndpointSpec(
        "risk",
        "POST",
        "/v1/risk",
        {"bond": bond, "annual_yield": ytm_response["annual_yield"]},
    )
    batch = EndpointSpec(
        "batch",
        "POST",
        "/v1/pricing/batch",
        {
            "market_data_snapshot_id": SAMPLE_SNAPSHOT_ID,
            "bonds": [
                sample_bond_payload(f"LOAD-{index:04d}")
                for index in range(batch_size)
            ],
        },
    )
    return health, snapshot, pricing, ytm, risk, batch


def run_load_test(
    *,
    base_url: str,
    requests_per_endpoint: int,
    concurrency_levels: Sequence[int],
    batch_size: int,
    timeout: float,
    selected_endpoints: Sequence[str] = ENDPOINT_NAMES,
) -> dict[str, Any]:
    if requests_per_endpoint < 1:
        raise ValueError("requests per endpoint must be positive")
    if batch_size < 1:
        raise ValueError("batch size must be positive")
    if timeout <= 0 or not math.isfinite(timeout):
        raise ValueError("request timeout must be positive and finite")
    if not concurrency_levels or any(level < 1 for level in concurrency_levels):
        raise ValueError("concurrency levels must be positive")

    endpoints = _endpoints(base_url, timeout, batch_size)
    by_name = {endpoint.name: endpoint for endpoint in endpoints}
    unknown = set(selected_endpoints) - set(by_name)
    if unknown:
        raise ValueError(f"unknown endpoint names: {', '.join(sorted(unknown))}")

    runs = []
    for endpoint_name in selected_endpoints:
        endpoint = by_name[endpoint_name]
        for concurrency in concurrency_levels:
            warmup = _send(base_url, endpoint, timeout)
            if warmup.error is not None:
                raise RuntimeError(
                    f"warm-up request {endpoint.name} failed: "
                    f"status={warmup.status_code}, error={warmup.error}"
                )

            started = time.perf_counter()
            with ThreadPoolExecutor(max_workers=concurrency) as executor:
                futures = [
                    executor.submit(_send, base_url, endpoint, timeout)
                    for _ in range(requests_per_endpoint)
                ]
                results = [future.result() for future in as_completed(futures)]
            elapsed = time.perf_counter() - started
            runs.append(
                {
                    "endpoint": endpoint.name,
                    **summarize_results(
                        results,
                        concurrency=concurrency,
                        elapsed_seconds=elapsed,
                    ),
                }
            )

    return {
        "base_url": base_url.rstrip("/"),
        "market_data": "bundled deterministic synthetic snapshot",
        "requests_per_endpoint": requests_per_endpoint,
        "batch_size_bonds": batch_size,
        "warmups_and_setup_requests_excluded": True,
        "latency_method": "urllib request wall-clock; nearest-rank percentiles",
        "runs": runs,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure concurrent BondX API latency against a local server."
    )
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--requests-per-endpoint", type=int, default=100)
    parser.add_argument(
        "--concurrency",
        type=int,
        nargs="+",
        default=list(DEFAULT_CONCURRENCY),
    )
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument(
        "--endpoints",
        choices=ENDPOINT_NAMES,
        nargs="+",
        default=list(ENDPOINT_NAMES),
    )
    args = parser.parse_args(argv)
    try:
        report = run_load_test(
            base_url=args.base_url,
            requests_per_endpoint=args.requests_per_endpoint,
            concurrency_levels=args.concurrency,
            batch_size=args.batch_size,
            timeout=args.timeout,
            selected_endpoints=args.endpoints,
        )
    except (RuntimeError, ValueError) as error:
        print(f"BondX load test failed: {error}", file=sys.stderr)
        return 2

    print(json.dumps(report, indent=2, sort_keys=True))
    failures = sum(run["failed"] for run in report["runs"])
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
