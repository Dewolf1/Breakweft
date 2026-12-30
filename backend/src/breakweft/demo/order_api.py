"""Demo Order API implementing explicit `naive` and `resilient` call paths."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from breakweft.config import validate_internal_url
from breakweft.resilience import CircuitBreaker, compute_backoff_ms
from breakweft.schemas import CircuitState, DependencyId, FaultType, ResiliencePolicy, RunMode


class CreateOrderRequest(BaseModel):
    order_id: str
    sku: str
    quantity: int = Field(default=1, ge=1, le=10)
    amount_cents: int = Field(gt=0, le=1_000_000)


class ResetRequest(BaseModel):
    run_id: str | None = None


def _build_fault_headers(
    run_id: str,
    target: DependencyId,
    fault_type: FaultType,
    delay_ms: int,
    attempt: int,
    idempotency_key: str | None,
) -> dict[str, str]:
    headers = {
        "X-Breakweft-Run-Id": run_id,
        "X-Breakweft-Fault-Target": target,
        "X-Breakweft-Fault-Type": fault_type,
        "X-Breakweft-Fault-Delay-Ms": str(delay_ms),
        "X-Breakweft-Attempt": str(attempt),
    }
    if idempotency_key:
        headers["X-Breakweft-Idempotency-Key"] = idempotency_key
    return headers


def _parse_policy(raw_header: str | None, mode: RunMode) -> ResiliencePolicy:
    if not raw_header:
        return ResiliencePolicy.for_mode(mode)
    try:
        return ResiliencePolicy.model_validate(json.loads(raw_header))
    except Exception:
        return ResiliencePolicy.for_mode(mode)


def _parse_retry_faults(raw_header: str | None) -> dict[int, FaultType]:
    if not raw_header:
        return {}
    try:
        parsed = json.loads(raw_header)
        result: dict[int, FaultType] = {}
        for k, v in parsed.items():
            if v in {"none", "delay", "error_5xx", "unavailable"}:
                result[int(k)] = v
        return result
    except Exception:
        return {}


def create_order_api_app(
    inventory_url: str | None = None,
    payment_url: str | None = None,
    client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> FastAPI:
    inv_url = validate_internal_url(
        inventory_url or os.getenv("BREAKWEFT_INVENTORY_URL", "http://127.0.0.1:8002"),
        "BREAKWEFT_INVENTORY_URL",
    )
    pay_url = validate_internal_url(
        payment_url or os.getenv("BREAKWEFT_PAYMENT_URL", "http://127.0.0.1:8003"),
        "BREAKWEFT_PAYMENT_URL",
    )

    app = FastAPI(title="Breakweft Demo Order API", version="0.1.0")
    breakers: dict[str, CircuitBreaker] = {}
    app.state.breakers = breakers

    def get_breaker(run_id: str, dep: DependencyId, policy: ResiliencePolicy) -> CircuitBreaker:
        key = f"{run_id}:{dep}"
        breaker = breakers.get(key)
        if breaker is None:
            breaker = CircuitBreaker(
                failure_threshold=policy.circuit_failure_threshold,
                recovery_timeout_s=policy.circuit_recovery_timeout_s,
            )
            breakers[key] = breaker
        return breaker

    def make_client() -> httpx.AsyncClient:
        if client_factory is not None:
            return client_factory()
        return httpx.AsyncClient()

    async def call_dependency(
        *,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        dep: DependencyId,
        target_dep: DependencyId,
        json_body: dict[str, Any] | None,
        run_id: str,
        seed: int,
        seq: int,
        primary_fault: FaultType,
        delay_ms: int,
        retry_faults: dict[int, FaultType],
        policy: ResiliencePolicy,
        idempotency_key: str | None,
    ) -> tuple[httpx.Response, dict[str, Any]]:
        meta: dict[str, Any] = {
            "attempts": 0,
            "applied_fault": "none",
            "circuit_state": "closed",
            "idempotent_replay": False,
            "duplicate_charge_risk": False,
            "retry_backoff_ms": 0.0,
        }

        should_target = dep == target_dep
        breaker: CircuitBreaker | None = None
        if policy.circuit_breaker_enabled and should_target:
            breaker = get_breaker(run_id, dep, policy)
            allowed, c_state = breaker.allow_request()
            meta["circuit_state"] = c_state
            if not allowed:
                raise HTTPException(
                    status_code=503,
                    detail=f"Circuit breaker OPEN for {dep}",
                    headers=_meta_headers(meta, outcome="circuit_open"),
                )

        max_attempts = 1 + policy.max_retries
        timeout_s = policy.timeout_ms / 1000.0
        last_exc: Exception | None = None
        last_outcome = "error_5xx"
        last_status = 502

        for attempt in range(1, max_attempts + 1):
            meta["attempts"] = attempt
            attempt_fault: FaultType = "none"
            attempt_delay = 0
            if should_target:
                if attempt == 1:
                    attempt_fault = primary_fault
                    attempt_delay = delay_ms if primary_fault == "delay" else 0
                else:
                    attempt_fault = retry_faults.get(attempt, "none")
                    attempt_delay = delay_ms if attempt_fault == "delay" else 0

            headers = _build_fault_headers(
                run_id=run_id,
                target=dep,
                fault_type=attempt_fault,
                delay_ms=attempt_delay,
                attempt=attempt,
                idempotency_key=idempotency_key if policy.idempotency_enabled else None,
            )

            try:
                resp = await client.request(
                    method,
                    url,
                    json=json_body,
                    headers=headers,
                    timeout=timeout_s,
                )
            except httpx.TimeoutException as exc:
                last_exc = exc
                last_outcome = "timeout"
                last_status = 504
                meta["applied_fault"] = attempt_fault
                if attempt < max_attempts:
                    backoff = compute_backoff_ms(
                        seed, seq, attempt, policy.base_backoff_ms, policy.max_backoff_ms
                    )
                    meta["retry_backoff_ms"] = round(meta["retry_backoff_ms"] + backoff, 2)
                    if backoff > 0:
                        await asyncio.sleep(backoff / 1000.0)
                continue
            except httpx.RequestError as exc:
                last_exc = exc
                last_outcome = "unavailable"
                last_status = 503
                meta["applied_fault"] = attempt_fault
                if attempt < max_attempts:
                    backoff = compute_backoff_ms(
                        seed, seq, attempt, policy.base_backoff_ms, policy.max_backoff_ms
                    )
                    meta["retry_backoff_ms"] = round(meta["retry_backoff_ms"] + backoff, 2)
                    if backoff > 0:
                        await asyncio.sleep(backoff / 1000.0)
                continue

            if resp.status_code >= 500:
                applied_hdr = resp.headers.get("X-Breakweft-Applied-Fault", attempt_fault)
                meta["applied_fault"] = (
                    applied_hdr if applied_hdr in {"delay", "error_5xx", "unavailable"} else "none"
                )
                last_status = resp.status_code
                last_outcome = "unavailable" if resp.status_code == 503 else "error_5xx"
                if attempt < max_attempts:
                    backoff = compute_backoff_ms(
                        seed, seq, attempt, policy.base_backoff_ms, policy.max_backoff_ms
                    )
                    meta["retry_backoff_ms"] = round(meta["retry_backoff_ms"] + backoff, 2)
                    if backoff > 0:
                        await asyncio.sleep(backoff / 1000.0)
                continue

            # Success
            data = resp.json()
            if data.get("applied_fault") in {"delay", "error_5xx", "unavailable"}:
                meta["applied_fault"] = data["applied_fault"]
            elif attempt_fault != "none":
                meta["applied_fault"] = attempt_fault
            if (
                data.get("idempotent_replay")
                or resp.headers.get("X-Breakweft-Idempotent-Replay") == "true"
            ):
                meta["idempotent_replay"] = True
            if data.get("duplicate_charge_risk"):
                meta["duplicate_charge_risk"] = True
            if breaker is not None:
                c_state_after: CircuitState = breaker.record_success()
                meta["circuit_state"] = c_state_after
            return resp, meta

        # Exhausted attempts
        if breaker is not None:
            meta["circuit_state"] = breaker.record_failure()
        detail = str(last_exc) if last_exc else f"Dependency {dep} returned HTTP {last_status}"
        raise HTTPException(
            status_code=last_status,
            detail=detail,
            headers=_meta_headers(meta, outcome=last_outcome),
        )

    def _meta_headers(meta: dict[str, Any], outcome: str = "success") -> dict[str, str]:
        return {
            "X-Breakweft-Attempts": str(meta["attempts"]),
            "X-Breakweft-Applied-Fault": str(meta["applied_fault"]),
            "X-Breakweft-Circuit-State": str(meta["circuit_state"]),
            "X-Breakweft-Idempotent-Replay": "true" if meta["idempotent_replay"] else "false",
            "X-Breakweft-Duplicate-Charge-Risk": (
                "true" if meta["duplicate_charge_risk"] else "false"
            ),
            "X-Breakweft-Retry-Backoff-Ms": str(meta["retry_backoff_ms"]),
            "X-Breakweft-Outcome": outcome,
        }

    def _extract_context(
        request: Request,
    ) -> tuple[
        str,
        RunMode,
        int,
        int,
        DependencyId,
        FaultType,
        int,
        dict[int, FaultType],
        ResiliencePolicy,
        str | None,
    ]:
        run_id = request.headers.get("X-Breakweft-Run-Id", "manual")
        raw_mode = request.headers.get("X-Breakweft-Mode", "naive")
        mode: RunMode = "resilient" if raw_mode == "resilient" else "naive"
        seed = int(request.headers.get("X-Breakweft-Seed", "42"))
        seq = int(request.headers.get("X-Breakweft-Seq", "0"))
        raw_dep = request.headers.get("X-Breakweft-Fault-Target", "payment")
        target_dep: DependencyId = "inventory" if raw_dep == "inventory" else "payment"
        raw_fault = request.headers.get("X-Breakweft-Fault-Type", "none")
        primary_fault: FaultType
        if raw_fault == "delay":
            primary_fault = "delay"
        elif raw_fault == "error_5xx":
            primary_fault = "error_5xx"
        elif raw_fault == "unavailable":
            primary_fault = "unavailable"
        else:
            primary_fault = "none"
        delay_ms = max(0, min(int(request.headers.get("X-Breakweft-Fault-Delay-Ms", "0")), 5000))
        retry_faults = _parse_retry_faults(request.headers.get("X-Breakweft-Retry-Faults"))
        policy = _parse_policy(request.headers.get("X-Breakweft-Policy"), mode)
        idem_key = request.headers.get("X-Breakweft-Idempotency-Key")
        return (
            run_id,
            mode,
            seed,
            seq,
            target_dep,
            primary_fault,
            delay_ms,
            retry_faults,
            policy,
            idem_key,
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy", "service": "order-api"}

    @app.post("/__control/reset")
    async def reset_breakers(payload: ResetRequest | None = None) -> dict[str, object]:
        if payload and payload.run_id:
            prefix = f"{payload.run_id}:"
            to_remove = [k for k in breakers if k.startswith(prefix)]
            for k in to_remove:
                del breakers[k]
            return {"cleared": len(to_remove)}
        count = len(breakers)
        breakers.clear()
        return {"cleared": count}

    @app.post("/orders")
    async def create_order(
        payload: CreateOrderRequest,
        request: Request,
        response: Response,
    ) -> dict[str, object]:
        (
            run_id,
            mode,
            seed,
            seq,
            target_dep,
            primary_fault,
            delay_ms,
            retry_faults,
            policy,
            idem_key,
        ) = _extract_context(request)

        async with make_client() as client:
            inv_resp, inv_meta = await call_dependency(
                client=client,
                method="POST",
                url=f"{inv_url}/inventory/reserve",
                dep="inventory",
                target_dep=target_dep,
                json_body={
                    "sku": payload.sku,
                    "quantity": payload.quantity,
                    "order_id": payload.order_id,
                },
                run_id=run_id,
                seed=seed,
                seq=seq,
                primary_fault=primary_fault,
                delay_ms=delay_ms,
                retry_faults=retry_faults,
                policy=policy,
                idempotency_key=idem_key,
            )
            pay_resp, pay_meta = await call_dependency(
                client=client,
                method="POST",
                url=f"{pay_url}/payments/charge",
                dep="payment",
                target_dep=target_dep,
                json_body={
                    "order_id": payload.order_id,
                    "amount_cents": payload.amount_cents,
                    "currency": "USD",
                },
                run_id=run_id,
                seed=seed,
                seq=seq,
                primary_fault=primary_fault,
                delay_ms=delay_ms,
                retry_faults=retry_faults,
                policy=policy,
                idempotency_key=idem_key,
            )

        combined = {
            "attempts": inv_meta["attempts"] + pay_meta["attempts"] - 1,
            "applied_fault": (
                pay_meta["applied_fault"]
                if pay_meta["applied_fault"] != "none"
                else inv_meta["applied_fault"]
            ),
            "circuit_state": (
                pay_meta["circuit_state"] if target_dep == "payment" else inv_meta["circuit_state"]
            ),
            "idempotent_replay": bool(pay_meta["idempotent_replay"]),
            "duplicate_charge_risk": bool(pay_meta["duplicate_charge_risk"]),
            "retry_backoff_ms": round(
                inv_meta["retry_backoff_ms"] + pay_meta["retry_backoff_ms"], 2
            ),
        }
        for k, v in _meta_headers(combined, outcome="success").items():
            response.headers[k] = v
        return {
            "order_id": payload.order_id,
            "mode": mode,
            "status": "confirmed",
            "inventory": inv_resp.json(),
            "payment": pay_resp.json(),
        }

    @app.get("/inventory/{sku}")
    async def check_inventory(
        sku: str,
        request: Request,
        response: Response,
    ) -> dict[str, object]:
        (
            run_id,
            mode,
            seed,
            seq,
            target_dep,
            primary_fault,
            delay_ms,
            retry_faults,
            policy,
            idem_key,
        ) = _extract_context(request)

        async with make_client() as client:
            inv_resp, inv_meta = await call_dependency(
                client=client,
                method="GET",
                url=f"{inv_url}/inventory/{sku}",
                dep="inventory",
                target_dep=target_dep,
                json_body=None,
                run_id=run_id,
                seed=seed,
                seq=seq,
                primary_fault=primary_fault,
                delay_ms=delay_ms,
                retry_faults=retry_faults,
                policy=policy,
                idempotency_key=idem_key,
            )
        for k, v in _meta_headers(inv_meta, outcome="success").items():
            response.headers[k] = v
        return {"mode": mode, "inventory": inv_resp.json()}

    @app.get("/orders/{order_id}")
    async def get_order(
        order_id: str,
        request: Request,
        response: Response,
    ) -> dict[str, object]:
        sku = request.query_params.get("sku", "SKU-WIDGET-A")
        (
            run_id,
            mode,
            seed,
            seq,
            target_dep,
            primary_fault,
            delay_ms,
            retry_faults,
            policy,
            idem_key,
        ) = _extract_context(request)

        async with make_client() as client:
            inv_resp, inv_meta = await call_dependency(
                client=client,
                method="GET",
                url=f"{inv_url}/inventory/{sku}",
                dep="inventory",
                target_dep=target_dep,
                json_body=None,
                run_id=run_id,
                seed=seed,
                seq=seq,
                primary_fault=primary_fault,
                delay_ms=delay_ms,
                retry_faults=retry_faults,
                policy=policy,
                idempotency_key=idem_key,
            )
        for k, v in _meta_headers(inv_meta, outcome="success").items():
            response.headers[k] = v
        return {
            "order_id": order_id,
            "mode": mode,
            "status": "lookup_ok",
            "sku": sku,
            "inventory_snapshot": inv_resp.json(),
        }

    return app


app = create_order_api_app()
