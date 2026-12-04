from io import BytesIO
from urllib.error import HTTPError

import pytest

from tests.performance.api_load import (
    EndpointSpec,
    RequestResult,
    _send,
    percentile,
    summarize_results,
)


def test_percentile_uses_nearest_rank_for_small_samples():
    assert percentile((4, 1, 3, 2), 0.50) == 2
    assert percentile((4, 1, 3, 2), 0.95) == 4
    assert percentile((4, 1, 3, 2), 0.00) == 1


def test_load_summary_counts_successes_errors_and_throughput():
    results = (
        RequestResult(200, 1.0, None),
        RequestResult(200, 2.0, None),
        RequestResult(422, 3.0, "http_422:request_validation_error"),
        RequestResult(None, 4.0, "TimeoutError"),
    )

    summary = summarize_results(
        results,
        concurrency=5,
        elapsed_seconds=2.0,
    )

    assert summary["requests"] == 4
    assert summary["successful"] == 2
    assert summary["failed"] == 2
    assert summary["error_distribution"] == {
        "TimeoutError": 1,
        "http_422:request_validation_error": 1,
    }
    assert summary["p50_ms"] == 2.0
    assert summary["p95_ms"] == 4.0
    assert summary["p99_ms"] == 4.0
    assert summary["requests_per_second"] == 2.0
    assert summary["successful_requests_per_second"] == 1.0


def test_http_error_response_is_closed_after_read(monkeypatch):
    body = BytesIO(b'{"error":{"code":"request_validation_error"}}')
    error = HTTPError(
        "http://127.0.0.1/invalid",
        422,
        "Unprocessable Entity",
        {},
        body,
    )

    def raise_http_error(*args, **kwargs):
        raise error

    monkeypatch.setattr("tests.performance.api_load.urlopen", raise_http_error)
    result = _send(
        "http://127.0.0.1",
        EndpointSpec("invalid", "POST", "/invalid", {}),
        1.0,
    )

    assert body.closed
    assert result.status_code == 422
    assert result.error == "http_422:request_validation_error"


@pytest.mark.parametrize(
    ("values", "quantile", "message"),
    (
        ((), 0.5, "at least one"),
        ((1.0,), -0.1, "between zero and one"),
        ((1.0,), 1.1, "between zero and one"),
    ),
)
def test_percentile_rejects_invalid_inputs(values, quantile, message):
    with pytest.raises(ValueError, match=message):
        percentile(values, quantile)
