"""Run deterministic multi-size synthetic pricing and memory workloads."""

from __future__ import annotations

import argparse
from collections import defaultdict
import gc
import json
import time
import tracemalloc
from typing import Sequence

from src.pricing.engine import price_bond
from src.validation.errors import (
    BondXMarketDataError,
    BondXPricingError,
    BondXValidationError,
)
from tests.stress.configuration_generator import (
    GENERATION_SEED,
    adversarial_bond_inputs,
    adversarial_curve_inputs,
    configuration_counts,
    generate_valid_cases,
)


def _curve_groups(cases):
    groups = defaultdict(list)
    snapshots = {}
    for case in cases:
        key = id(case.snapshot.curve)
        snapshots[key] = case.snapshot
        groups[key].append(case)
    return tuple(
        (snapshots[key], tuple(group))
        for key, group in groups.items()
    )


def _price_cases(cases, snapshot):
    successful_rows = 0
    expected_domain_failures = 0
    unexpected_failure_details = []
    for case in cases:
        try:
            price_bond(case.terms, snapshot)
        except (BondXMarketDataError, BondXValidationError, BondXPricingError):
            expected_domain_failures += 1
        except Exception as error:
            unexpected_failure_details.append(
                {
                    "generation_index": case.generation_index,
                    "instrument_id": case.terms.instrument_id,
                    "exception_type": type(error).__name__,
                    "message": str(error),
                }
            )
        else:
            successful_rows += 1
    return {
        "successful_rows": successful_rows,
        "expected_domain_failures": expected_domain_failures,
        "unexpected_failures": len(unexpected_failure_details),
        "unexpected_failure_details": unexpected_failure_details,
    }


def _price_groups(groups):
    successful_rows = 0
    expected_domain_failures = 0
    unexpected_failure_details = []
    for snapshot, cases in groups:
        group_counts = _price_cases(cases, snapshot)
        successful_rows += group_counts["successful_rows"]
        expected_domain_failures += group_counts["expected_domain_failures"]
        unexpected_failure_details.extend(
            group_counts["unexpected_failure_details"]
        )
    return {
        "successful_rows": successful_rows,
        "expected_domain_failures": expected_domain_failures,
        "unexpected_failures": len(unexpected_failure_details),
        "unexpected_failure_details": unexpected_failure_details,
    }


def _measure_peak_traced_python_bytes(groups) -> tuple[int, dict[str, object]]:
    gc.collect()
    tracemalloc.start()
    try:
        counts = _price_groups(groups)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return peak, counts


def run_workload(
    size: int,
    *,
    seed: int,
    curve_count: int,
    measure_memory: bool,
) -> dict[str, object]:
    generation_started = time.perf_counter()
    cases = generate_valid_cases(size, seed=seed, curve_count=curve_count)
    generation_seconds = time.perf_counter() - generation_started

    counts = configuration_counts(cases)
    groups = _curve_groups(cases)
    pricing_started = time.perf_counter()
    pricing_counts = _price_groups(groups)
    pricing_seconds = time.perf_counter() - pricing_started
    memory_replay = None
    peak_traced_python_bytes = None
    if measure_memory:
        peak_traced_python_bytes, memory_replay_counts = (
            _measure_peak_traced_python_bytes(groups)
        )
        memory_replay = memory_replay_counts

    result = {
        **counts,
        "generation_seed": seed,
        "curve_count_requested": curve_count,
        "generation_seconds": generation_seconds,
        "pricing_seconds": pricing_seconds,
        "throughput_records_per_second": size / pricing_seconds,
        **pricing_counts,
        "peak_traced_python_bytes": peak_traced_python_bytes,
        "memory_replay": memory_replay,
    }
    if (
        result["successful_rows"]
        + result["expected_domain_failures"]
        + result["unexpected_failures"]
        != size
    ):
        raise AssertionError("pricing outcomes do not match generated record count")
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure deterministic synthetic BondX configuration workloads."
    )
    parser.add_argument(
        "--sizes",
        type=int,
        nargs="+",
        default=(1000, 10000, 25000),
    )
    parser.add_argument("--seed", type=int, default=GENERATION_SEED)
    parser.add_argument("--curves", type=int, default=96)
    parser.add_argument(
        "--memory-sizes",
        type=int,
        nargs="*",
        default=(10000,),
        help="Sizes to replay under tracemalloc (default: 10000).",
    )
    args = parser.parse_args(argv)
    if any(size < 1 for size in args.sizes):
        parser.error("all workload sizes must be positive")
    if args.curves < 2:
        parser.error("--curves must be at least two for a disjoint split")
    memory_sizes = set(args.memory_sizes)
    if any(size < 1 for size in memory_sizes):
        parser.error("memory workload sizes must be positive")

    workloads = [
        run_workload(
            size,
            seed=args.seed,
            curve_count=args.curves,
            measure_memory=size in memory_sizes,
        )
        for size in args.sizes
    ]
    unexpected_failures = sum(
        workload["unexpected_failures"]
        + (
            workload["memory_replay"]["unexpected_failures"]
            if workload["memory_replay"] is not None
            else 0
        )
        for workload in workloads
    )
    report = {
        "status": "failed" if unexpected_failures else "completed",
        "unexpected_failures": unexpected_failures,
        "unexpected_failures_occurred": unexpected_failures > 0,
        "methodology": (
            "generation and sequential per-record pricing are timed separately; "
            "expected domain exceptions and unexpected exceptions are counted "
            "separately; memory is a separate tracemalloc replay and excludes "
            "generated inputs"
        ),
        "synthetic_not_production_performance": True,
        "intentionally_invalid_bond_inputs": len(adversarial_bond_inputs()),
        "intentionally_invalid_curve_inputs": len(adversarial_curve_inputs()),
        "workloads": workloads,
    }
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if unexpected_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
