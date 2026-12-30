"""End-to-end ASGI integration tests through order_api -> inventory and payment."""

from __future__ import annotations

import asyncio

import httpx
import pytest


@pytest.mark.asyncio
async def test_end_to_end_naive_vs_resilient_and_replay_preserves_plan(demo_stack) -> None:
    controller_app, services, _client_factory = demo_stack
    runner = controller_app.state.runner

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=controller_app), base_url="http://controller"
    ) as client:
        # 1. Verify system health sees all 4 services
        health = await client.get("/api/system/status")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"
        assert len(health.json()["services"]) == 4

        # 2. Create deterministic transient 5xx scenario
        sc_resp = await client.post(
            "/api/scenarios",
            json={
                "name": "int-transient-5xx",
                "description": "Transient payment 5xx integration test",
                "seed": 99,
                "duration_s": 2,
                "rps": 6,
                "max_concurrency": 3,
                "workload_mix": {"create_order": 1.0, "check_inventory": 0.0, "get_order": 0.0},
                "fault": {
                    "dependency": "payment",
                    "fault_type": "error_5xx",
                    "fault_pct": 100,
                    "start_offset_s": 0,
                    "end_offset_s": 2,
                    "delay_ms": 0,
                    "retry_fault_pct": 0,
                },
                "thresholds": {
                    "min_success_rate_pct": 80,
                    "max_p95_ms": 1500,
                    "max_retry_amplification": 2.5,
                },
            },
        )
        assert sc_resp.status_code == 201
        scenario_id = sc_resp.json()["id"]

        # 3. Run naive baseline
        run_b = await client.post("/api/runs", json={"scenario_id": scenario_id, "mode": "naive"})
        assert run_b.status_code == 202
        baseline_id = run_b.json()["id"]
        await runner.wait_for_run(baseline_id, timeout_s=15.0)

        b_detail = (await client.get(f"/api/runs/{baseline_id}")).json()
        assert b_detail["status"] == "completed"
        assert b_detail["fault_reset_confirmed"] is True
        assert b_detail["metrics"]["total_completed"] == 12
        assert b_detail["metrics"]["duplicate_charge_risk_count"] == 0
        # Verify payment fault session was automatically reset
        pay_status = await services["payment"].state.fault_controller.status()
        assert pay_status.active is False

        # 4. Replay as resilient candidate (does not mutate baseline)
        run_c = await client.post(f"/api/runs/{baseline_id}/replay", json={"mode": "resilient"})
        assert run_c.status_code == 202
        candidate_id = run_c.json()["id"]
        await runner.wait_for_run(candidate_id, timeout_s=15.0)

        c_detail = (await client.get(f"/api/runs/{candidate_id}")).json()
        assert c_detail["status"] == "completed"
        assert c_detail["parent_run_id"] == baseline_id
        assert c_detail["plan_hash"] == b_detail["plan_hash"]
        assert c_detail["fault_reset_confirmed"] is True
        assert c_detail["metrics"]["total_completed"] == 12
        assert c_detail["metrics"]["success_rate_pct"] == 100.0
        assert runner.max_in_flight_observed <= 3

        # 5. Confirm planned_fault sequence matches identically across both runs
        b_events = (await client.get(f"/api/runs/{baseline_id}/events")).json()
        c_events = (await client.get(f"/api/runs/{candidate_id}/events")).json()
        assert [e["planned_fault"] for e in b_events] == [e["planned_fault"] for e in c_events]

        # 6. Compare and export JSON + Markdown
        cmp_resp = await client.get(
            "/api/compare", params={"baseline": baseline_id, "candidate": candidate_id}
        )
        assert cmp_resp.status_code == 200
        cmp = cmp_resp.json()
        assert cmp["schema_version"] == "1.0"
        assert cmp["plan_hash_match"] is True

        md_resp = await client.get(
            "/api/compare/export",
            params={"baseline": baseline_id, "candidate": candidate_id, "format": "md"},
        )
        assert md_resp.status_code == 200
        assert "# Breakweft Comparison Report" in md_resp.text


@pytest.mark.asyncio
async def test_circuit_breaker_prevents_retry_storm_on_sustained_outage(demo_stack) -> None:
    controller_app, _services, _client_factory = demo_stack
    runner = controller_app.state.runner

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=controller_app), base_url="http://controller"
    ) as client:
        sc_resp = await client.post(
            "/api/scenarios",
            json={
                "name": "int-outage-breaker",
                "seed": 77,
                "duration_s": 2,
                "rps": 6,
                "max_concurrency": 1,
                "workload_mix": {"create_order": 1.0, "check_inventory": 0.0, "get_order": 0.0},
                "fault": {
                    "dependency": "payment",
                    "fault_type": "unavailable",
                    "fault_pct": 100,
                    "start_offset_s": 0,
                    "end_offset_s": 2,
                    "delay_ms": 0,
                    "retry_fault_pct": 100,
                },
            },
        )
        scenario_id = sc_resp.json()["id"]

        run_resp = await client.post(
            "/api/runs",
            json={
                "scenario_id": scenario_id,
                "mode": "resilient",
                "resilience_override": {
                    "timeout_ms": 400,
                    "max_retries": 2,
                    "base_backoff_ms": 10,
                    "max_backoff_ms": 20,
                    "circuit_breaker_enabled": True,
                    "circuit_failure_threshold": 3,
                    "circuit_recovery_timeout_s": 10.0,
                    "idempotency_enabled": True,
                },
            },
        )
        run_id = run_resp.json()["id"]
        await runner.wait_for_run(run_id, timeout_s=15.0)
        detail = (await client.get(f"/api/runs/{run_id}")).json()

        # First 3 fail with 3 attempts each (9 attempts),
        # remaining 9 fail fast via open circuit (1 attempt each).
        assert detail["metrics"]["circuit_open_count"] >= 7
        assert detail["metrics"]["total_attempts"] <= 20  # far below unbounded retries


@pytest.mark.asyncio
async def test_cancel_stops_cleanly_resets_faults_and_rejects_concurrent_run(demo_stack) -> None:
    controller_app, services, _client_factory = demo_stack

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=controller_app), base_url="http://controller"
    ) as client:
        sc_resp = await client.post(
            "/api/scenarios",
            json={
                "name": "int-cancel-test",
                "seed": 5,
                "duration_s": 10,
                "rps": 4,
                "max_concurrency": 2,
                "fault": {
                    "dependency": "inventory",
                    "fault_type": "delay",
                    "fault_pct": 100,
                    "start_offset_s": 0,
                    "end_offset_s": 10,
                    "delay_ms": 200,
                },
            },
        )
        scenario_id = sc_resp.json()["id"]

        start = await client.post("/api/runs", json={"scenario_id": scenario_id, "mode": "naive"})
        assert start.status_code == 202
        run_id = start.json()["id"]

        # Starting a second run while one is active must return 409 Conflict
        conflict = await client.post(
            "/api/runs", json={"scenario_id": scenario_id, "mode": "naive"}
        )
        assert conflict.status_code == 409

        await asyncio.sleep(0.4)
        cancelled = await client.post(f"/api/runs/{run_id}/cancel")
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        assert cancelled.json()["fault_reset_confirmed"] is True

        inv_status = await services["inventory"].state.fault_controller.status()
        assert inv_status.active is False


@pytest.mark.asyncio
async def test_idempotency_prevents_duplicate_charge_risk(demo_stack) -> None:
    _controller_app, services, _client_factory = demo_stack
    pay_app = services["payment"]

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=pay_app), base_url="http://payment"
    ) as client:
        # Without idempotency key: second charge is flagged as duplicate_charge_risk
        r1 = await client.post(
            "/payments/charge", json={"order_id": "ord-no-idem", "amount_cents": 1000}
        )
        r2 = await client.post(
            "/payments/charge", json={"order_id": "ord-no-idem", "amount_cents": 1000}
        )
        assert r1.json()["duplicate_charge_risk"] is False
        assert r2.json()["duplicate_charge_risk"] is True

        # With idempotency key: replay returns identical charge_id and no duplicate risk
        headers = {"X-Breakweft-Idempotency-Key": "idem-unique-1"}
        i1 = await client.post(
            "/payments/charge",
            json={"order_id": "ord-with-idem", "amount_cents": 1000},
            headers=headers,
        )
        i2 = await client.post(
            "/payments/charge",
            json={"order_id": "ord-with-idem", "amount_cents": 1000},
            headers=headers,
        )
        assert i1.json()["charge_id"] == i2.json()["charge_id"]
        assert i2.json()["idempotent_replay"] is True
        assert i2.json()["duplicate_charge_risk"] is False
