"""Single bounded async experiment runner with explicit lifecycle and guaranteed cleanup."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from breakweft.api.sse import SSEHub
from breakweft.config import MAX_FAULT_SESSION_TTL_S, Settings
from breakweft.db.models import RunEventModel, RunModel
from breakweft.metrics import compute_metrics
from breakweft.scheduler import generate_plan
from breakweft.schemas import (
    CircuitState,
    FaultSessionRequest,
    FaultType,
    OutcomeType,
    PlannedRequest,
    ResiliencePolicy,
    RunStatus,
    ScenarioConfig,
)


def utcnow() -> datetime:
    return datetime.now(UTC)


def _safe_circuit(raw: str | None) -> CircuitState:
    if raw in {"closed", "open", "half_open"}:
        return raw  # type: ignore[return-value]
    return "closed"


def _safe_fault(raw: str | None) -> FaultType:
    if raw in {"none", "delay", "error_5xx", "unavailable"}:
        return raw  # type: ignore[return-value]
    return "none"


def _safe_outcome(raw: str | None, status_code: int) -> OutcomeType:
    if raw in {"success", "timeout", "error_5xx", "unavailable", "circuit_open", "cancelled"}:
        return raw  # type: ignore[return-value]
    if 200 <= status_code < 300:
        return "success"
    if status_code == 504:
        return "timeout"
    if status_code == 503:
        return "unavailable"
    return "error_5xx"


@dataclass
class ActiveRunHandle:
    run_id: str
    task: asyncio.Task[None]
    cancel_event: asyncio.Event


class RunAlreadyActiveError(RuntimeError):
    pass


class ExperimentRunner:
    """Executes one experiment at a time against configured internal demo services."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker[Session],
        sse_hub: SSEHub,
        client_factory: Callable[[], httpx.AsyncClient] | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.sse_hub = sse_hub
        self._client_factory = client_factory
        self._lock = asyncio.Lock()
        self._active: ActiveRunHandle | None = None
        self.max_in_flight_observed = 0

    @property
    def active_run_id(self) -> str | None:
        if self._active and not self._active.task.done():
            return self._active.run_id
        return None

    def _make_client(self) -> httpx.AsyncClient:
        if self._client_factory is not None:
            return self._client_factory()
        return httpx.AsyncClient()

    def _dep_url(self, dependency: str) -> str:
        if dependency == "inventory":
            return self.settings.inventory_url
        return self.settings.payment_url

    async def start_run(self, run_id: str) -> None:
        async with self._lock:
            if self._active and not self._active.task.done():
                raise RunAlreadyActiveError(
                    f"Run {self._active.run_id} is already active; stop it before starting another."
                )
            cancel_event = asyncio.Event()
            task = asyncio.create_task(self._execute(run_id, cancel_event), name=f"run-{run_id}")
            self._active = ActiveRunHandle(run_id=run_id, task=task, cancel_event=cancel_event)

    async def cancel_run(self, run_id: str) -> bool:
        async with self._lock:
            if not self._active or self._active.run_id != run_id:
                return False
            self._active.cancel_event.set()
            task = self._active.task
        if not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
            except TimeoutError:
                task.cancel()
        return True

    async def reset_all_demo_controls(self, run_id: str | None = None) -> bool:
        ok = True
        async with self._make_client() as client:
            for url in (
                f"{self.settings.inventory_url}/__faults/reset",
                f"{self.settings.payment_url}/__faults/reset-state",
            ):
                try:
                    resp = await client.post(url, timeout=3.0)
                    if resp.status_code >= 400:
                        ok = False
                except Exception:
                    ok = False
            try:
                payload = {"run_id": run_id} if run_id else {}
                resp = await client.post(
                    f"{self.settings.order_api_url}/__control/reset",
                    json=payload,
                    timeout=3.0,
                )
                if resp.status_code >= 400:
                    ok = False
            except Exception:
                ok = False
        return ok

    async def wait_for_run(self, run_id: str, timeout_s: float = 120.0) -> None:
        handle = self._active
        if handle and handle.run_id == run_id:
            await asyncio.wait_for(asyncio.shield(handle.task), timeout=timeout_s)

    def _update_run_status(
        self,
        run_id: str,
        status: RunStatus,
        *,
        started_at: datetime | None = None,
        finished_at: datetime | None = None,
        error_message: str | None = None,
        metrics_json: str | None = None,
        fault_reset_confirmed: bool | None = None,
    ) -> None:
        with self.session_factory() as db:
            run = db.get(RunModel, run_id)
            if run is None:
                return
            run.status = status
            if started_at is not None:
                run.started_at = started_at
            if finished_at is not None:
                run.finished_at = finished_at
            if error_message is not None:
                run.error_message = error_message
            if metrics_json is not None:
                run.metrics_json = metrics_json
            if fault_reset_confirmed is not None:
                run.fault_reset_confirmed = fault_reset_confirmed
            db.commit()

    async def _execute(self, run_id: str, cancel_event: asyncio.Event) -> None:
        with self.session_factory() as db:
            run = db.get(RunModel, run_id)
            if run is None:
                return
            config = ScenarioConfig.model_validate(json.loads(run.config_snapshot_json))
            policy = ResiliencePolicy.model_validate(json.loads(run.resilience_policy_json))
            mode = run.mode

        plan, _plan_hash = generate_plan(config)
        self.max_in_flight_observed = 0
        started_at = utcnow()
        self._update_run_status(run_id, "running", started_at=started_at)
        self.sse_hub.publish(
            run_id,
            "status",
            {"run_id": run_id, "status": "running", "total_planned": len(plan)},
        )

        observed_events: list[RunEventModel] = []
        run_t0 = time.monotonic()
        final_status: RunStatus = "completed"
        error_msg: str | None = None
        reset_ok = False
        semaphore = asyncio.Semaphore(config.max_concurrency)
        in_flight = 0
        in_flight_lock = asyncio.Lock()

        try:
            async with self._make_client() as client:
                ttl_s = min(MAX_FAULT_SESSION_TTL_S, max(15, config.duration_s + 30))
                dep_url = self._dep_url(config.fault.dependency)
                session_req = FaultSessionRequest(
                    run_id=run_id,
                    ttl_s=ttl_s,
                    fault_type=config.fault.fault_type,
                    delay_ms=config.fault.delay_ms if config.fault.fault_type == "delay" else 0,
                )
                setup_resp = await client.post(
                    f"{dep_url}/__faults/session",
                    json=session_req.model_dump(mode="json"),
                    timeout=5.0,
                )
                setup_resp.raise_for_status()

                # Ensure clean payment state at start of every run
                await client.post(f"{self.settings.payment_url}/__faults/reset-state", timeout=5.0)
                if config.fault.dependency == "payment":
                    # Re-activate fault session on payment after state reset
                    setup_resp = await client.post(
                        f"{dep_url}/__faults/session",
                        json=session_req.model_dump(mode="json"),
                        timeout=5.0,
                    )
                    setup_resp.raise_for_status()

                async def run_one(item: PlannedRequest) -> None:
                    nonlocal in_flight
                    target_time = run_t0 + (item.scheduled_offset_ms / 1000.0)
                    wait_s = target_time - time.monotonic()
                    if wait_s > 0:
                        with contextlib.suppress(TimeoutError):
                            await asyncio.wait_for(cancel_event.wait(), timeout=wait_s)

                    if cancel_event.is_set():
                        return

                    async with semaphore:
                        if cancel_event.is_set():
                            return
                        async with in_flight_lock:
                            in_flight += 1
                            if in_flight > self.max_in_flight_observed:
                                self.max_in_flight_observed = in_flight
                        try:
                            ev = await self._dispatch_request(
                                client=client,
                                run_id=run_id,
                                seed=config.seed,
                                mode=mode,
                                policy=policy,
                                item=item,
                                run_t0=run_t0,
                            )
                        finally:
                            async with in_flight_lock:
                                in_flight -= 1

                    # Persist single event and publish SSE update
                    with self.session_factory() as db:
                        db.add(ev)
                        db.commit()
                        db.refresh(ev)

                    observed_events.append(ev)
                    wall_ms = (time.monotonic() - run_t0) * 1000.0
                    snapshot = compute_metrics(
                        observed_events, config, len(plan), wall_duration_ms=wall_ms
                    )
                    self.sse_hub.publish(
                        run_id,
                        "event",
                        {
                            "event": {
                                "id": ev.id,
                                "seq": ev.seq,
                                "operation": ev.operation,
                                "dependency": ev.dependency,
                                "scheduled_offset_ms": ev.scheduled_offset_ms,
                                "actual_elapsed_ms": ev.actual_elapsed_ms,
                                "latency_ms": ev.latency_ms,
                                "status_code": ev.status_code,
                                "outcome": ev.outcome,
                                "attempts": ev.attempts,
                                "planned_fault": ev.planned_fault,
                                "applied_fault": ev.applied_fault,
                                "circuit_state": ev.circuit_state,
                                "idempotent_replay": ev.idempotent_replay,
                                "duplicate_charge_risk": ev.duplicate_charge_risk,
                                "retry_backoff_ms": ev.retry_backoff_ms,
                                "error_detail": ev.error_detail,
                            },
                            "metrics": snapshot.model_dump(mode="json"),
                        },
                    )

                tasks = [asyncio.create_task(run_one(item)) for item in plan]
                await asyncio.gather(*tasks, return_exceptions=False)

                if cancel_event.is_set():
                    final_status = "cancelled"

        except asyncio.CancelledError:
            final_status = "cancelled"
        except Exception as exc:
            final_status = "failed"
            error_msg = str(exc)
        finally:
            reset_ok = await self.reset_all_demo_controls(run_id=run_id)
            wall_ms = (time.monotonic() - run_t0) * 1000.0
            with self.session_factory() as db:
                stored_events = list(
                    db.scalars(
                        select(RunEventModel)
                        .where(RunEventModel.run_id == run_id)
                        .order_by(RunEventModel.seq)
                    )
                )
            final_metrics = compute_metrics(
                stored_events, config, len(plan), wall_duration_ms=wall_ms
            )
            self._update_run_status(
                run_id,
                final_status,
                finished_at=utcnow(),
                error_message=error_msg,
                metrics_json=final_metrics.model_dump_json(),
                fault_reset_confirmed=reset_ok,
            )
            self.sse_hub.publish(
                run_id,
                "done",
                {
                    "run_id": run_id,
                    "status": final_status,
                    "fault_reset_confirmed": reset_ok,
                    "error_message": error_msg,
                    "metrics": final_metrics.model_dump(mode="json"),
                },
            )
            async with self._lock:
                if self._active and self._active.run_id == run_id:
                    self._active = None

    async def _dispatch_request(
        self,
        *,
        client: httpx.AsyncClient,
        run_id: str,
        seed: int,
        mode: str,
        policy: ResiliencePolicy,
        item: PlannedRequest,
        run_t0: float,
    ) -> RunEventModel:
        headers = {
            "X-Breakweft-Run-Id": run_id,
            "X-Breakweft-Mode": mode,
            "X-Breakweft-Seed": str(seed),
            "X-Breakweft-Seq": str(item.seq),
            "X-Breakweft-Fault-Target": item.dependency,
            "X-Breakweft-Fault-Type": item.planned_fault,
            "X-Breakweft-Fault-Delay-Ms": str(item.delay_ms),
            "X-Breakweft-Retry-Faults": json.dumps(
                {str(k): v for k, v in item.retry_faults.items()}
            ),
            "X-Breakweft-Policy": policy.model_dump_json(),
        }
        if policy.idempotency_enabled:
            headers["X-Breakweft-Idempotency-Key"] = item.idempotency_key

        order_url = self.settings.order_api_url
        req_timeout = max(2.0, (policy.timeout_ms * (1 + policy.max_retries)) / 1000.0 + 3.0)
        req_t0 = time.monotonic()
        actual_elapsed_ms = round((req_t0 - run_t0) * 1000.0, 2)

        try:
            if item.operation == "create_order":
                resp = await client.post(
                    f"{order_url}/orders",
                    json={
                        "order_id": item.order_id,
                        "sku": item.sku,
                        "quantity": item.quantity,
                        "amount_cents": item.amount_cents,
                    },
                    headers=headers,
                    timeout=req_timeout,
                )
            elif item.operation == "check_inventory":
                resp = await client.get(
                    f"{order_url}/inventory/{item.sku}",
                    headers=headers,
                    timeout=req_timeout,
                )
            else:
                resp = await client.get(
                    f"{order_url}/orders/{item.order_id}",
                    params={"sku": item.sku},
                    headers=headers,
                    timeout=req_timeout,
                )

            latency_ms = round((time.monotonic() - req_t0) * 1000.0, 2)
            attempts = max(1, int(resp.headers.get("X-Breakweft-Attempts", "1")))
            applied_fault = _safe_fault(resp.headers.get("X-Breakweft-Applied-Fault"))
            circuit_state = _safe_circuit(resp.headers.get("X-Breakweft-Circuit-State"))
            idem_replay = resp.headers.get("X-Breakweft-Idempotent-Replay") == "true"
            dup_risk = resp.headers.get("X-Breakweft-Duplicate-Charge-Risk") == "true"
            retry_backoff_ms = float(resp.headers.get("X-Breakweft-Retry-Backoff-Ms", "0") or 0)
            outcome = _safe_outcome(resp.headers.get("X-Breakweft-Outcome"), resp.status_code)
            err_detail = None if resp.status_code < 400 else resp.text[:240]

            return RunEventModel(
                run_id=run_id,
                seq=item.seq,
                operation=item.operation,
                dependency=item.dependency,
                scheduled_offset_ms=item.scheduled_offset_ms,
                actual_elapsed_ms=actual_elapsed_ms,
                latency_ms=latency_ms,
                status_code=resp.status_code,
                outcome=outcome,
                attempts=attempts,
                planned_fault=item.planned_fault,
                applied_fault=applied_fault,
                circuit_state=circuit_state,
                idempotent_replay=idem_replay,
                duplicate_charge_risk=dup_risk,
                retry_backoff_ms=round(retry_backoff_ms, 2),
                error_detail=err_detail,
            )
        except httpx.TimeoutException as exc:
            latency_ms = round((time.monotonic() - req_t0) * 1000.0, 2)
            return RunEventModel(
                run_id=run_id,
                seq=item.seq,
                operation=item.operation,
                dependency=item.dependency,
                scheduled_offset_ms=item.scheduled_offset_ms,
                actual_elapsed_ms=actual_elapsed_ms,
                latency_ms=latency_ms,
                status_code=504,
                outcome="timeout",
                attempts=1,
                planned_fault=item.planned_fault,
                applied_fault=item.planned_fault,
                circuit_state="closed",
                idempotent_replay=False,
                duplicate_charge_risk=False,
                retry_backoff_ms=0.0,
                error_detail=f"Controller timeout: {exc}"[:240],
            )
        except Exception as exc:
            latency_ms = round((time.monotonic() - req_t0) * 1000.0, 2)
            return RunEventModel(
                run_id=run_id,
                seq=item.seq,
                operation=item.operation,
                dependency=item.dependency,
                scheduled_offset_ms=item.scheduled_offset_ms,
                actual_elapsed_ms=actual_elapsed_ms,
                latency_ms=latency_ms,
                status_code=503,
                outcome="unavailable",
                attempts=1,
                planned_fault=item.planned_fault,
                applied_fault="none",
                circuit_state="closed",
                idempotent_replay=False,
                duplicate_charge_risk=False,
                retry_backoff_ms=0.0,
                error_detail=str(exc)[:240],
            )
