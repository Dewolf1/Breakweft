"""Versioned JSON and concise Markdown report exporters."""

from __future__ import annotations

import json

from breakweft.schemas import ComparisonReport, RunDetailOut


def comparison_to_json(report: ComparisonReport) -> str:
    return json.dumps(report.model_dump(mode="json"), indent=2)


def _fmt_delta(value: float, suffix: str = "", precision: int = 2) -> str:
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.{precision}f}{suffix}"


def _fmt_recovery(val: float | None) -> str:
    if val is None:
        return "n/a"
    return f"{val:.1f} ms"


def comparison_to_markdown(report: ComparisonReport) -> str:
    b = report.baseline
    c = report.candidate
    bm = b.metrics
    cm = c.metrics
    d = report.deltas
    cfg = b.config_snapshot

    lines = [
        f"# Breakweft Comparison Report (schema v{report.schema_version})",
        "",
        f"- **Generated:** {report.generated_at.isoformat()}",
        f"- **Scenario:** `{cfg.name}` (seed `{cfg.seed}`, duration `{cfg.duration_s}s`, "
        f"rate `{cfg.rps} RPS`, concurrency `{cfg.max_concurrency}`)",
        f"- **Injected Fault:** `{cfg.fault.dependency}` → `{cfg.fault.fault_type}` "
        f"({cfg.fault.fault_pct}% primary, {cfg.fault.retry_fault_pct}% retry, "
        f"window `{cfg.fault.start_offset_s}s–{cfg.fault.end_offset_s}s`, "
        f"delay `{cfg.fault.delay_ms} ms`)",
        f"- **Plan Hash Match:** {'YES' if report.plan_hash_match else 'NO (MISMATCH)'} "
        f"(`{b.plan_hash[:12]}` vs `{c.plan_hash[:12]}`)",
        f"- **Baseline:** `{b.id}` ({b.mode}, status `{b.status}`)",
        f"- **Candidate:** `{c.id}` ({c.mode}, status `{c.status}`)",
        "",
        "## Measured Metrics",
        "",
        "| Metric | Baseline | Candidate | Delta |",
        "|---|---:|---:|---:|",
        f"| Success rate | {bm.success_rate_pct:.2f}% | {cm.success_rate_pct:.2f}% | "
        f"{_fmt_delta(d.success_rate_pct_delta, ' pp')} |",
        f"| Completed / Planned | {bm.total_completed}/{bm.total_planned} | "
        f"{cm.total_completed}/{cm.total_planned} | — |",
        f"| Latency p50 | {bm.p50_ms:.1f} ms | {cm.p50_ms:.1f} ms | "
        f"{_fmt_delta(d.p50_ms_delta, ' ms', 1)} |",
        f"| Latency p95 | {bm.p95_ms:.1f} ms | {cm.p95_ms:.1f} ms | "
        f"{_fmt_delta(d.p95_ms_delta, ' ms', 1)} |",
        f"| Latency p99 | {bm.p99_ms:.1f} ms | {cm.p99_ms:.1f} ms | "
        f"{_fmt_delta(d.p99_ms_delta, ' ms', 1)} |",
        f"| Retry amplification | {bm.retry_amplification:.3f}x | {cm.retry_amplification:.3f}x | "
        f"{_fmt_delta(d.retry_amplification_delta, 'x', 3)} |",
        f"| Retries | {bm.retry_count} | {cm.retry_count} | {d.retry_count_delta:+d} |",
        f"| Timeouts | {bm.timeout_count} | {cm.timeout_count} | {d.timeout_count_delta:+d} |",
        f"| Circuit-open rejects | {bm.circuit_open_count} | {cm.circuit_open_count} | "
        f"{d.circuit_open_count_delta:+d} |",
        f"| Recovery time | {_fmt_recovery(bm.recovery_time_ms)} | "
        f"{_fmt_recovery(cm.recovery_time_ms)} | "
        + (
            _fmt_delta(d.recovery_time_ms_delta, " ms", 1)
            if d.recovery_time_ms_delta is not None
            else "n/a"
        )
        + " |",
        f"| Duplicate charge risks | {bm.duplicate_charge_risk_count} | "
        f"{cm.duplicate_charge_risk_count} | {d.duplicate_charge_risk_delta:+d} |",
        "",
        "## Threshold Evaluation",
        "",
        f"- **Baseline:** {'PASS' if report.baseline_thresholds.passed else 'FAIL'}"
        + (
            ""
            if report.baseline_thresholds.passed
            else " — " + "; ".join(report.baseline_thresholds.violations)
        ),
        f"- **Candidate:** {'PASS' if report.candidate_thresholds.passed else 'FAIL'}"
        + (
            ""
            if report.candidate_thresholds.passed
            else " — " + "; ".join(report.candidate_thresholds.violations)
        ),
        "",
        "## Caveats & Tradeoffs",
        "",
    ]
    for caveat in report.caveats:
        lines.append(f"- {caveat}")
    lines.append("")
    return "\n".join(lines)


def run_to_markdown(run: RunDetailOut) -> str:
    m = run.metrics
    cfg = run.config_snapshot
    return "\n".join(
        [
            f"# Breakweft Run Report: `{run.id}`",
            "",
            f"- **Scenario:** `{cfg.name}` (seed `{cfg.seed}`)",
            f"- **Mode:** `{run.mode}` | **Status:** `{run.status}`",
            f"- **Plan Hash:** `{run.plan_hash}`",
            f"- **Fault Reset Confirmed:** {'yes' if run.fault_reset_confirmed else 'no'}",
            "",
            f"- Success rate: **{m.success_rate_pct:.2f}%** "
            f"({m.success_count}/{m.total_completed})",
            f"- Latency: p50 `{m.p50_ms:.1f} ms` | p95 `{m.p95_ms:.1f} ms` "
            f"| p99 `{m.p99_ms:.1f} ms`",
            f"- Retry amplification: `{m.retry_amplification:.3f}x` ({m.retry_count} retries)",
            f"- Timeouts: `{m.timeout_count}` | Circuit opens: `{m.circuit_open_count}`",
            f"- Recovery time: `{_fmt_recovery(m.recovery_time_ms)}`",
            "",
        ]
    )
