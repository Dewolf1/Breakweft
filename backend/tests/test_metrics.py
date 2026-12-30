"""Unit tests for quantiles, retry amplification, recovery time, and comparisons."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from breakweft.metrics import (
    build_comparison,
    compute_metrics,
    compute_recovery_time_ms,
    percentile,
)
from breakweft.schemas import FaultConfig, ResiliencePolicy, RunDetailOut, ScenarioConfig


@dataclass
class FakeEvent:
    seq: int
    actual_elapsed_ms: float
    latency_ms: float
    outcome: str = "success"
    attempts: int = 1
    circuit_state: str = "closed"
    idempotent_replay: bool = False
    duplicate_charge_risk: bool = False


def test_percentile_linear_interpolation() -> None:
    assert percentile([], 50) == 0.0
    assert percentile([42.0], 99) == 42.0
    data = [10, 20, 30, 40, 50]
    assert percentile(data, 50) == 30.0
    assert percentile(data, 95) == 48.0
    assert percentile(data, 99) == 49.6
    assert percentile(data, 0) == 10.0
    assert percentile(data, 100) == 50.0


def test_compute_metrics_and_recovery_time() -> None:
    cfg = ScenarioConfig(
        name="metrics-test",
        duration_s=10,
        rps=2,
        fault=FaultConfig(
            dependency="payment",
            fault_type="unavailable",
            fault_pct=100,
            start_offset_s=2,
            end_offset_s=4,
            delay_ms=0,
        ),
    )
    events = [
        FakeEvent(seq=0, actual_elapsed_ms=500, latency_ms=20, outcome="success", attempts=1),
        FakeEvent(seq=1, actual_elapsed_ms=2500, latency_ms=100, outcome="unavailable", attempts=2),
        FakeEvent(
            seq=2,
            actual_elapsed_ms=3500,
            latency_ms=120,
            outcome="circuit_open",
            attempts=1,
            circuit_state="open",
        ),
        FakeEvent(
            seq=3,
            actual_elapsed_ms=4200,
            latency_ms=50,
            outcome="success",
            attempts=1,
            circuit_state="closed",
        ),
        FakeEvent(
            seq=4,
            actual_elapsed_ms=4500,
            latency_ms=45,
            outcome="success",
            attempts=1,
            circuit_state="closed",
        ),
        FakeEvent(
            seq=5,
            actual_elapsed_ms=4800,
            latency_ms=40,
            outcome="success",
            attempts=1,
            circuit_state="closed",
        ),
        FakeEvent(
            seq=6,
            actual_elapsed_ms=5100,
            latency_ms=35,
            outcome="success",
            attempts=1,
            circuit_state="closed",
        ),
        FakeEvent(
            seq=7,
            actual_elapsed_ms=5400,
            latency_ms=30,
            outcome="success",
            attempts=1,
            circuit_state="closed",
        ),
    ]
    metrics = compute_metrics(events, cfg, total_planned=8, wall_duration_ms=5500)
    assert metrics.total_completed == 8
    assert metrics.success_count == 6
    assert metrics.failure_count == 2
    assert metrics.success_rate_pct == 75.0
    assert metrics.retry_count == 1
    assert metrics.total_attempts == 9
    assert metrics.retry_amplification == 1.125
    assert metrics.circuit_open_count == 1
    assert compute_recovery_time_ms(events, cfg) == 1400.0


def test_comparison_flags_regression_honestly() -> None:
    cfg = ScenarioConfig(name="honest-compare", duration_s=12, rps=4)
    now = datetime.now(UTC)
    baseline = RunDetailOut(
        id="b1",
        scenario_id="s1",
        scenario_name=cfg.name,
        mode="naive",
        status="completed",
        plan_hash="aaa",
        fault_reset_confirmed=True,
        metrics=compute_metrics(
            [
                FakeEvent(seq=i, actual_elapsed_ms=i * 100, latency_ms=50, outcome="success")
                for i in range(4)
            ],
            cfg,
            4,
        ),
        config_snapshot=cfg,
        resilience_policy=ResiliencePolicy.for_mode("naive"),
        events_count=4,
        created_at=now,
    )
    candidate = RunDetailOut(
        id="c1",
        scenario_id="s1",
        scenario_name=cfg.name,
        mode="resilient",
        status="completed",
        plan_hash="bbb",
        fault_reset_confirmed=True,
        metrics=compute_metrics(
            [
                FakeEvent(
                    seq=0, actual_elapsed_ms=0, latency_ms=200, outcome="timeout", attempts=3
                ),
                FakeEvent(
                    seq=1, actual_elapsed_ms=100, latency_ms=150, outcome="success", attempts=2
                ),
            ],
            cfg,
            4,
        ),
        config_snapshot=cfg,
        resilience_policy=ResiliencePolicy.for_mode("resilient"),
        events_count=2,
        created_at=now,
    )
    report = build_comparison(baseline, candidate)
    assert report.plan_hash_match is False
    assert report.deltas.success_rate_pct_delta == -50.0
    assert any("plan_hash values differ" in c for c in report.caveats)
    assert any("LOWER" in c for c in report.caveats)
    assert any("Retry amplification increased" in c for c in report.caveats)
    assert any("p95 latency was HIGHER" in c for c in report.caveats)
