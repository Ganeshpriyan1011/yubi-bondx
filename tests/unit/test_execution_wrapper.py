import subprocess

import pytest

from src.api import run_evaluation


def test_execution_wrapper_success(monkeypatch):
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(run_evaluation.subprocess, "run", fake_run)

    assert run_evaluation.run_evaluation(timeout=180) == 0
    assert calls[0][0][:3] == ["docker", "build", "--no-cache"]
    assert "--tag" in calls[0][0]
    assert calls[0][0][-1] == "."
    assert calls[1][0][:3] == ["docker", "run", "--rm"]
    assert calls[1][0][-3:] == [
        "python",
        "-m",
        "src.api.sample_evaluation",
    ]


def test_execution_wrapper_propagates_build_failure(monkeypatch):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 23)

    monkeypatch.setattr(run_evaluation.subprocess, "run", fake_run)

    with pytest.raises(run_evaluation.ExecutionFailure, match="build failed"):
        run_evaluation.run_evaluation(timeout=180)


def test_execution_wrapper_propagates_evaluation_failure(monkeypatch):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0 if command[1] == "build" else 31)

    monkeypatch.setattr(run_evaluation.subprocess, "run", fake_run)

    with pytest.raises(
        run_evaluation.ExecutionFailure,
        match="sample evaluation failed",
    ):
        run_evaluation.run_evaluation(timeout=180)


def test_execution_wrapper_handles_missing_docker(monkeypatch):
    def fake_run(command, **kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(run_evaluation.subprocess, "run", fake_run)

    with pytest.raises(run_evaluation.ExecutionFailure, match="not found"):
        run_evaluation.run_evaluation(
            timeout=180,
            docker_command="docker-not-installed",
        )


def test_execution_wrapper_handles_timeout(monkeypatch):
    def fake_run(command, **kwargs):
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(run_evaluation.subprocess, "run", fake_run)

    with pytest.raises(run_evaluation.ExecutionFailure, match="timed out"):
        run_evaluation.run_evaluation(timeout=180)
