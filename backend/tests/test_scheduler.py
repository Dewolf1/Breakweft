"""Unit tests for deterministic seeded scheduling and plan hashing."""

from __future__ import annotations

from breakweft.scheduler import generate_plan
from breakweft.schemas import FaultConfig, ScenarioConfig


def test_same_seed_produces_identical_plan_and_hash() -> None:
    cfg = ScenarioConfig(
        name="repro-test",
        seed=12345,
        duration_s=10,
        rps=5,
        fault=FaultConfig(
            dependency="payment",
            fault_type="error_5xx",
            fault_pct=65,
            start_offset_s=2,
            end_offset_s=7,
            retry_fault_pct=25,
        ),
    )
    plan_a, hash_a = generate_plan(cfg)
    plan_b, hash_b = generate_plan(cfg)
    assert hash_a == hash_b
    assert plan_a == plan_b
    assert len(plan_a) == 50


def test_different_seed_changes_plan_hash() -> None:
    cfg_a = ScenarioConfig(name="seed-a", seed=1, duration_s=10, rps=4)
    cfg_b = ScenarioConfig(name="seed-a", seed=2, duration_s=10, rps=4)
    _, hash_a = generate_plan(cfg_a)
    _, hash_b = generate_plan(cfg_b)
    assert hash_a != hash_b


def test_faults_only_scheduled_inside_window() -> None:
    cfg = ScenarioConfig(
        name="window-check",
        seed=7,
        duration_s=10,
        rps=4,
        fault=FaultConfig(
            dependency="inventory",
            fault_type="unavailable",
            fault_pct=100,
            start_offset_s=3,
            end_offset_s=6,
            delay_ms=0,
        ),
    )
    plan, _ = generate_plan(cfg)
    for item in plan:
        if 3000 <= item.scheduled_offset_ms <= 6000:
            assert item.in_fault_window is True
            assert item.planned_fault == "unavailable"
        else:
            assert item.in_fault_window is False
            assert item.planned_fault == "none"


def test_total_requests_hard_capped() -> None:
    cfg = ScenarioConfig(name="capped", seed=42, duration_s=120, rps=50)
    plan, _ = generate_plan(cfg)
    assert len(plan) == 2000
