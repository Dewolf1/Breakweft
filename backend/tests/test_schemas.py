"""Unit tests for server-side validation, bounds, allowlist, and corrupted inputs."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from breakweft.config import validate_internal_url
from breakweft.schemas import FaultConfig, ResiliencePolicy, ScenarioConfig, WorkloadMix


def test_validate_internal_url_allows_known_services() -> None:
    assert validate_internal_url("http://order-api:8001/", "ORDER") == "http://order-api:8001"
    assert validate_internal_url("http://127.0.0.1:8002", "INV") == "http://127.0.0.1:8002"
    assert validate_internal_url("http://payment:8003", "PAY") == "http://payment:8003"


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://example.com",
        "http://169.254.169.254/latest/meta-data",
        "http://8.8.8.8:80",
        "ftp://inventory:8002",
        "file:///etc/passwd",
    ],
)
def test_validate_internal_url_rejects_external_or_bad_scheme(bad_url: str) -> None:
    with pytest.raises(ValueError):
        validate_internal_url(bad_url, "TEST_URL")


def test_scenario_rejects_out_of_bounds_and_extra_fields() -> None:
    with pytest.raises(ValidationError):
        ScenarioConfig(name="too-fast", rps=500)
    with pytest.raises(ValidationError):
        ScenarioConfig(name="too-long", duration_s=999)
    with pytest.raises(ValidationError):
        ScenarioConfig(name="extra-field", unknown_key="nope")  # type: ignore[call-arg]
    with pytest.raises(ValidationError):
        ScenarioConfig(name="bad-dep", fault={"dependency": "external-db"})  # type: ignore[arg-type]


def test_fault_window_validation() -> None:
    with pytest.raises(ValidationError):
        FaultConfig(start_offset_s=10, end_offset_s=5)
    with pytest.raises(ValidationError):
        FaultConfig(fault_type="delay", fault_pct=50, delay_ms=0)
    with pytest.raises(ValidationError):
        ScenarioConfig(
            name="window-overflow",
            duration_s=5,
            fault=FaultConfig(start_offset_s=2, end_offset_s=8),
        )


def test_workload_mix_rejects_all_zeros() -> None:
    with pytest.raises(ValidationError):
        WorkloadMix(create_order=0.0, check_inventory=0.0, get_order=0.0)


def test_resilience_policy_bounds() -> None:
    with pytest.raises(ValidationError):
        ResiliencePolicy(max_retries=99)
    with pytest.raises(ValidationError):
        ResiliencePolicy(timeout_ms=5)
    assert ResiliencePolicy.for_mode("naive").circuit_breaker_enabled is False
    assert ResiliencePolicy.for_mode("naive").idempotency_enabled is False
    assert ResiliencePolicy.for_mode("resilient").circuit_breaker_enabled is True
    assert ResiliencePolicy.for_mode("resilient").idempotency_enabled is True
