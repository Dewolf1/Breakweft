"""Exact metrics, quantile calculation, recovery time, and honest comparison logic."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from breakweft import SCHEMA_VERSION
from breakweft.schemas import (
    ComparisonReport,
    MetricDelta,
    RunDetailOut,
    RunMetrics,
    ScenarioConfig,
    ThresholdEvaluation,
    TimelineBucket,
)


class EventLike(Protocol):
    seq: int
    actual_elapsed_ms: float
    latency_ms: float
    outcome: str
    attempts: int
    circuit_state: str
    idempotent_replay: bool
    duplicate_charge_risk: bool


def percentile(values: Sequence[float], q: float) -> float:
    """Compute linear-interpolation percentile for q in [0, 100]."""
    if not values:
        return 0.0
    if q <= 0:
        return round(float(min(values)), 2)
    if q >= 100:
        return round(float(max(values)), 2)

    sorted_vals = sorted(float(v) for v in values)
    n = len(sorted_vals)
    if n == 1:
        return round(sorted_vals[0], 2)

    rank = (q / 100.0) * (n - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    weight = rank - low
    interpolated = sorted_vals[low] * (1.0 - weight) + sorted_vals[high] * weight
    return round(interpolated, 2)


def compute_recovery_time_ms(
    events: Sequence[EventLike],
    config: ScenarioConfig,
    consecutive_healthy: int = 5,
) -> float | None:
    """Measure time after fault window end until N consecutive successes occur."""
    if config.fault.fault_type == "none" or config.fault.fault_pct == 0:
        return None

    end_ms = config.fault.end_offset_s * 1000.0
    post_events = sorted(
        (e for e in events if e.actual_elapsed_ms >= end_ms and e.outcome != "cancelled"),
        key=lambda e: e.actual_elapsed_ms,
    )
    if not post_events:
        return None

    # Only report recovery if there was actually a failure inside the fault window
    window_failures = sum(
        1
        for e in events
        if config.fault.start_offset_s * 1000.0 <= e.actual_elapsed_ms <= end_ms
        and e.outcome != "success"
    )
    if window_failures == 0:
        return 0.0

    streak = 0
    for ev in post_events:
        if ev.outcome == "success" and ev.circuit_state == "closed":
            streak += 1
            if streak >= consecutive_healthy:
                return round(max(0.0, ev.actual_elapsed_ms - end_ms), 2)
        else:
            streak = 0
    return None


def compute_metrics(
    events: Sequence[EventLike],
    config: ScenarioConfig,
    total_planned: int,
    wall_duration_ms: float = 0.0,
) -> RunMetrics:
    if not events:
        return RunMetrics(total_planned=total_planned, wall_duration_ms=round(wall_duration_ms, 2))

    latencies = [float(e.latency_ms) for e in events if e.outcome != "cancelled"]
    success_count = sum(1 for e in events if e.outcome == "success")
    timeout_count = sum(1 for e in events if e.outcome == "timeout")
    error_5xx_count = sum(1 for e in events if e.outcome == "error_5xx")
    unavailable_count = sum(1 for e in events if e.outcome == "unavailable")
    circuit_open_count = sum(1 for e in events if e.outcome == "circuit_open")
    cancelled_count = sum(1 for e in events if e.outcome == "cancelled")
    completed_count = len(events)
    effective_total = completed_count - cancelled_count
    failure_count = max(0, effective_total - success_count)
    success_rate = round((success_count / effective_total) * 100.0, 2) if effective_total else 0.0

    total_attempts = sum(int(e.attempts) for e in events)
    retry_count = sum(max(0, int(e.attempts) - 1) for e in events)
    retry_amp = round(total_attempts / completed_count, 3) if completed_count else 1.0
    idempotent_replays = sum(1 for e in events if e.idempotent_replay)
    dup_risk = sum(1 for e in events if e.duplicate_charge_risk)

    buckets: dict[int, list[EventLike]] = defaultdict(list)
    for ev in events:
        sec = max(0, int(ev.actual_elapsed_ms // 1000.0))
        buckets[sec].append(ev)

    timeline: list[TimelineBucket] = []
    for sec in sorted(buckets):
        grp = buckets[sec]
        grp_lat = [float(e.latency_ms) for e in grp if e.outcome != "cancelled"]
        timeline.append(
            TimelineBucket(
                second=sec,
                total=len(grp),
                success=sum(1 for e in grp if e.outcome == "success"),
                failure=sum(1 for e in grp if e.outcome not in {"success", "cancelled"}),
                timeout=sum(1 for e in grp if e.outcome == "timeout"),
                circuit_open=sum(1 for e in grp if e.outcome == "circuit_open"),
                p95_ms=percentile(grp_lat, 95),
                retries=sum(max(0, int(e.attempts) - 1) for e in grp),
                in_fault_window=(
                    config.fault.fault_type != "none"
                    and config.fault.start_offset_s <= sec <= config.fault.end_offset_s
                ),
            )
        )

    mean_ms = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    max_ms = round(max(latencies), 2) if latencies else 0.0

    return RunMetrics(
        total_planned=total_planned,
        total_completed=completed_count,
        success_count=success_count,
        failure_count=failure_count,
        success_rate_pct=success_rate,
        timeout_count=timeout_count,
        error_5xx_count=error_5xx_count,
        unavailable_count=unavailable_count,
        circuit_open_count=circuit_open_count,
        cancelled_count=cancelled_count,
        total_attempts=total_attempts,
        retry_count=retry_count,
        retry_amplification=retry_amp,
        idempotent_replays=idempotent_replays,
        duplicate_charge_risk_count=dup_risk,
        p50_ms=percentile(latencies, 50),
        p95_ms=percentile(latencies, 95),
        p99_ms=percentile(latencies, 99),
        mean_ms=mean_ms,
        max_ms=max_ms,
        recovery_time_ms=compute_recovery_time_ms(events, config),
        wall_duration_ms=round(wall_duration_ms, 2),
        timeline=timeline,
    )


def evaluate_thresholds(metrics: RunMetrics, config: ScenarioConfig) -> ThresholdEvaluation:
    violations: list[str] = []
    th = config.thresholds
    if metrics.success_rate_pct < th.min_success_rate_pct:
        violations.append(
            f"Success rate {metrics.success_rate_pct:.2f}% < threshold "
            f"{th.min_success_rate_pct:.2f}%"
        )
    if metrics.p95_ms > th.max_p95_ms:
        violations.append(f"p95 latency {metrics.p95_ms:.1f} ms > threshold {th.max_p95_ms:.1f} ms")
    if metrics.retry_amplification > th.max_retry_amplification:
        violations.append(
            f"Retry amplification {metrics.retry_amplification:.3f}x > threshold "
            f"{th.max_retry_amplification:.3f}x"
        )
    return ThresholdEvaluation(passed=len(violations) == 0, violations=violations)


def build_comparison(baseline: RunDetailOut, candidate: RunDetailOut) -> ComparisonReport:
    bm = baseline.metrics
    cm = candidate.metrics
    rec_delta: float | None = None
    if bm.recovery_time_ms is not None and cm.recovery_time_ms is not None:
        rec_delta = round(cm.recovery_time_ms - bm.recovery_time_ms, 2)

    deltas = MetricDelta(
        success_rate_pct_delta=round(cm.success_rate_pct - bm.success_rate_pct, 2),
        p50_ms_delta=round(cm.p50_ms - bm.p50_ms, 2),
        p95_ms_delta=round(cm.p95_ms - bm.p95_ms, 2),
        p99_ms_delta=round(cm.p99_ms - bm.p99_ms, 2),
        retry_amplification_delta=round(cm.retry_amplification - bm.retry_amplification, 3),
        retry_count_delta=cm.retry_count - bm.retry_count,
        timeout_count_delta=cm.timeout_count - bm.timeout_count,
        circuit_open_count_delta=cm.circuit_open_count - bm.circuit_open_count,
        duplicate_charge_risk_delta=(
            cm.duplicate_charge_risk_count - bm.duplicate_charge_risk_count
        ),
        recovery_time_ms_delta=rec_delta,
    )

    plan_match = baseline.plan_hash == candidate.plan_hash
    caveats: list[str] = [
        "Wall-clock latency includes OS scheduling and local network jitter; "
        "planned fault decisions are deterministic, but network timings will vary between runs."
    ]

    if not plan_match:
        caveats.append(
            "WARNING: Baseline and candidate plan_hash values differ. "
            "They did NOT execute the exact same workload/fault decision sequence."
        )
    if baseline.status != "completed" or candidate.status != "completed":
        caveats.append(
            f"Incomplete run status detected (baseline={baseline.status}, "
            f"candidate={candidate.status}); treat deltas as partial evidence."
        )
    if deltas.retry_amplification_delta > 0.05:
        caveats.append(
            f"Retry amplification increased by +{deltas.retry_amplification_delta:.3f}x "
            f"({bm.retry_amplification:.3f}x → {cm.retry_amplification:.3f}x), "
            "adding extra load to the dependency during faults."
        )
    if deltas.success_rate_pct_delta < 0:
        caveats.append(
            f"Candidate success rate was LOWER by {deltas.success_rate_pct_delta:.2f} pp "
            f"({bm.success_rate_pct:.2f}% → {cm.success_rate_pct:.2f}%). "
            "This can happen with aggressive timeouts or circuit breaking trading "
            "immediate availability for fail-fast protection."
        )
    if deltas.p95_ms_delta > 0:
        caveats.append(
            f"Candidate p95 latency was HIGHER by +{deltas.p95_ms_delta:.1f} ms "
            "(retries and backoff can extend tail latency even when success rate improves)."
        )
    if cm.circuit_open_count > 0:
        caveats.append(
            f"Circuit breaker rejected {cm.circuit_open_count} request(s) fast "
            "while open, protecting the downstream service from retry storms."
        )

    return ComparisonReport(
        schema_version=SCHEMA_VERSION,
        generated_at=datetime.now(UTC),
        baseline=baseline,
        candidate=candidate,
        plan_hash_match=plan_match,
        deltas=deltas,
        baseline_thresholds=evaluate_thresholds(bm, baseline.config_snapshot),
        candidate_thresholds=evaluate_thresholds(cm, candidate.config_snapshot),
        caveats=caveats,
    )
