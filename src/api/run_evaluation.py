"""Build and execute the BondX Docker sample evaluation with a deadline."""

import argparse
import subprocess
import sys
import time
from pathlib import Path
from typing import Sequence


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_IMAGE = "bondx-evaluator:local"
DEFAULT_TIMEOUT_SECONDS = 180.0


class ExecutionFailure(Exception):
    """A build or container evaluation step failed."""


def _elapsed(start: float) -> float:
    return time.monotonic() - start


def _remaining(start: float, timeout: float) -> float:
    remaining = timeout - _elapsed(start)
    if remaining <= 0:
        raise ExecutionFailure(
            f"three-minute execution deadline exceeded after {timeout:.0f} seconds"
        )
    return remaining


def _run_command(
    command: Sequence[str],
    *,
    cwd: Path,
    timeout: float,
) -> int:
    try:
        completed = subprocess.run(
            list(command),
            cwd=str(cwd),
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ExecutionFailure(
            f"command timed out: {' '.join(command)}"
        ) from error
    except FileNotFoundError as error:
        raise ExecutionFailure(
            f"required executable was not found: {command[0]}"
        ) from error
    return completed.returncode


def run_evaluation(
    *,
    image: str = DEFAULT_IMAGE,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    docker_command: str = "docker",
    no_cache: bool = True,
) -> int:
    """Build, run, and enforce the complete offline evaluation deadline."""
    start = time.monotonic()
    print(
        f"[BondX] Building image '{image}' "
        f"from repository root: {REPOSITORY_ROOT}",
        flush=True,
    )

    build_command = [docker_command, "build"]
    if no_cache:
        build_command.append("--no-cache")
    build_command.extend(["--tag", image, "."])
    build_result = _run_command(
        build_command,
        cwd=REPOSITORY_ROOT,
        timeout=_remaining(start, timeout),
    )
    if build_result != 0:
        raise ExecutionFailure(
            f"Docker image build failed with exit code {build_result}"
        )

    print(
        "[BondX] Build passed; running complete offline sample evaluation",
        flush=True,
    )
    run_result = _run_command(
        [
            docker_command,
            "run",
            "--rm",
            image,
            "python",
            "-m",
            "src.api.sample_evaluation",
        ],
        cwd=REPOSITORY_ROOT,
        timeout=_remaining(start, timeout),
    )
    if run_result != 0:
        raise ExecutionFailure(
            f"Container sample evaluation failed with exit code {run_result}"
        )

    elapsed = _elapsed(start)
    if elapsed > timeout:
        raise ExecutionFailure(
            f"three-minute execution deadline exceeded: {elapsed:.3f}s"
        )
    print(
        f"[BondX] SUCCESS: Docker build and complete sample evaluation passed "
        f"in {elapsed:.3f}s (limit {timeout:.0f}s)",
        flush=True,
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build BondX and run its complete offline Docker evaluation.",
    )
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Maximum total seconds including Docker build and evaluation.",
    )
    parser.add_argument(
        "--docker-command",
        default="docker",
        help=argparse.SUPPRESS,
    )
    parser.add_argument(
        "--cache",
        action="store_true",
        help="Allow Docker build cache (the default is cold build with --no-cache).",
    )
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        print(
            "[BondX] FAILURE: timeout must be positive",
            file=sys.stderr,
        )
        return 2

    try:
        return run_evaluation(
            image=args.image,
            timeout=args.timeout,
            docker_command=args.docker_command,
            no_cache=not args.cache,
        )
    except ExecutionFailure as error:
        print(f"[BondX] FAILURE: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
