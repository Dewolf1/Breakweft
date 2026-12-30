"""Tests for versioned JSON and Markdown report exports and offline Gemini fallback."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from breakweft.config import Settings
from breakweft.insights import generate_run_insights
from breakweft.metrics import build_comparison
from breakweft.reports import comparison_to_json, comparison_to_markdown
from breakweft.schemas import ResiliencePolicy, RunDetailOut, RunMetrics, ScenarioConfig


def _sample_run(run_id: str, mode: str, sr: float, p95: float) -> RunDetailOut:
    cfg = ScenarioConfig(name="report-test", seed=42, duration_s=12, rps=4)
    return RunDetailOut(
        id=run_id,
        scenario_id="sc-1",
        scenario_name=cfg.name,
        mode=mode,  # type: ignore[arg-type]
        status="completed",
        plan_hash="abcdef123456",
        fault_reset_confirmed=True,
        metrics=RunMetrics(
            total_planned=20,
            total_completed=20,
            success_count=int(20 * sr / 100),
            failure_count=20 - int(20 * sr / 100),
            success_rate_pct=sr,
            p95_ms=p95,
            retry_amplification=1.25 if mode == "resilient" else 1.0,
        ),
        config_snapshot=cfg,
        resilience_policy=ResiliencePolicy.for_mode(mode),  # type: ignore[arg-type]
        events_count=20,
        created_at=datetime.now(UTC),
    )


def test_report_exports_versioned_json_and_markdown() -> None:
    report = build_comparison(
        _sample_run("base-0001", "naive", 60.0, 1600.0),
        _sample_run("cand-0002", "resilient", 95.0, 420.0),
    )
    parsed = json.loads(comparison_to_json(report))
    assert parsed["schema_version"] == "1.0"
    assert parsed["plan_hash_match"] is True
    assert parsed["deltas"]["success_rate_pct_delta"] == 35.0

    md = comparison_to_markdown(report)
    assert "Breakweft Comparison Report (schema v1.0)" in md
    assert "+35.00 pp" in md
    assert "Retry amplification increased" in md


def test_insights_disabled_cleanly_without_api_key(tmp_path) -> None:
    settings = Settings(
        host="127.0.0.1",
        port=8000,
        db_url=f"sqlite:///{tmp_path / 'i.db'}",
        order_api_url="http://127.0.0.1:8001",
        inventory_url="http://127.0.0.1:8002",
        payment_url="http://127.0.0.1:8003",
        cors_origins=(),
        scenarios_dir=tmp_path,
        gemini_api_key=None,
        gemini_model="gemini-helium",
    )
    insight = generate_run_insights(
        settings=settings,
        run=_sample_run("r1", "naive", 50.0, 900.0),
        events=[],
    )
    assert insight.available is False
    assert "GEMINI_API_KEY" in insight.summary
