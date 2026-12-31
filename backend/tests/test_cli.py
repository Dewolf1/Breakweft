"""Tests for Breakweft Typer CLI commands and threshold breach exit codes."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from typer.testing import CliRunner

from breakweft.cli import app

runner = CliRunner()


def test_cli_validate_accepts_sample_scenarios() -> None:
    scenarios_dir = Path(__file__).resolve().parents[2] / "scenarios"
    for path in sorted(scenarios_dir.glob("*.yaml")):
        result = runner.invoke(app, ["validate", str(path)])
        assert result.exit_code == 0, f"{path.name} failed: {result.output}"
        assert "Valid scenario:" in result.output


def test_cli_validate_rejects_corrupted_yaml(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: broken\nrps: 99999\n", encoding="utf-8")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1
    assert "Invalid scenario" in result.output


def test_cli_validate_json_reports_validated_scenario() -> None:
    sample = Path(__file__).resolve().parents[2] / "scenarios/payment-timeout-spike.yaml"
    result = runner.invoke(app, ["validate", str(sample), "--json"])
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["valid"] is True
    assert payload["scenario"]["name"] == "payment-timeout-spike"
    assert payload["scenario"]["seed"] == 42
    assert payload["scenario"]["fault"]["dependency"] == "payment"


@pytest.mark.parametrize(
    ("contents", "expected"),
    [
        ("name: [", "Invalid scenario definition"),
        ("name: example\nrps: 0\n", "rps"),
        (None, "Scenario file not found"),
    ],
)
def test_cli_validate_json_errors(tmp_path: Path, contents: str | None, expected: str) -> None:
    path = tmp_path / "scenario.yaml"
    if contents is not None:
        path.write_text(contents, encoding="utf-8")
    result = runner.invoke(app, ["validate", "--json", str(path)])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["valid"] is False
    assert expected in payload["error"]


def test_cli_run_exits_nonzero_on_threshold_breach(tmp_path: Path) -> None:
    sc_file = tmp_path / "sc.yaml"
    sc_file.write_text(
        """
name: cli-breach
seed: 10
duration_s: 2
rps: 2
fault:
  dependency: payment
  fault_type: error_5xx
  fault_pct: 50
  start_offset_s: 0
  end_offset_s: 2
  delay_ms: 0
thresholds:
  min_success_rate_pct: 95
  max_p95_ms: 500
  max_retry_amplification: 1.5
""".strip(),
        encoding="utf-8",
    )

    def fake_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/api/scenarios":
            return httpx.Response(201, json={"id": "sc-1"})
        if request.method == "POST" and request.url.path == "/api/runs":
            return httpx.Response(202, json={"id": "run-1"})
        if request.method == "GET" and request.url.path == "/api/runs/run-1":
            return httpx.Response(
                200,
                json={
                    "id": "run-1",
                    "status": "completed",
                    "plan_hash": "0123456789abcdef",
                    "metrics": {
                        "success_rate_pct": 50.0,
                        "p95_ms": 1200.0,
                        "retry_amplification": 2.2,
                    },
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(fake_handler)
    real_client = httpx.Client

    def patched_client(**kwargs):
        return real_client(transport=transport, **kwargs)

    with patch("breakweft.cli.httpx.Client", side_effect=patched_client):
        result = runner.invoke(app, ["run", str(sc_file), "--mode", "naive"])
    assert result.exit_code == 2
    assert "Reliability threshold breach" in result.output
