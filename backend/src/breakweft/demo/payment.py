"""Demo Payment Simulator (mock charges only) with idempotency tracking and fault controls."""

from __future__ import annotations

import uuid
from collections import OrderedDict

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from breakweft.faults import FaultController, build_fault_router
from breakweft.resilience import IdempotencyStore


class ChargeRequest(BaseModel):
    order_id: str
    amount_cents: int = Field(gt=0, le=1_000_000)
    currency: str = "USD"


def create_payment_app() -> FastAPI:
    app = FastAPI(title="Breakweft Demo Payment Simulator", version="0.1.0")
    fault_controller = FaultController(service="payment")
    idempotency_store: IdempotencyStore[dict[str, object]] = IdempotencyStore(max_entries=4096)
    # Track order_ids charged without an idempotency key to detect duplicate-charge risk.
    charged_orders: OrderedDict[str, int] = OrderedDict()

    app.state.fault_controller = fault_controller
    app.state.idempotency_store = idempotency_store
    app.state.charged_orders = charged_orders
    app.include_router(build_fault_router(fault_controller))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy", "service": "payment"}

    @app.post("/__faults/reset-state")
    async def reset_payment_state() -> dict[str, str]:
        idempotency_store.clear()
        charged_orders.clear()
        await fault_controller.reset()
        return {"status": "reset", "service": "payment"}

    @app.post("/payments/charge")
    async def charge(
        payload: ChargeRequest, request: Request, response: Response
    ) -> dict[str, object]:
        idem_key = request.headers.get("X-Breakweft-Idempotency-Key")
        if idem_key:
            cached = idempotency_store.get(idem_key)
            if cached is not None:
                response.headers["X-Breakweft-Idempotent-Replay"] = "true"
                return {**cached, "idempotent_replay": True, "duplicate_charge_risk": False}

        applied = await fault_controller.maybe_inject(request)
        if payload.currency != "USD":
            raise HTTPException(status_code=400, detail="Only mock USD charges are supported")

        prev_count = charged_orders.get(payload.order_id, 0)
        charged_orders[payload.order_id] = prev_count + 1
        charged_orders.move_to_end(payload.order_id)
        while len(charged_orders) > 4096:
            charged_orders.popitem(last=False)

        duplicate_risk = prev_count >= 1 and not idem_key
        result: dict[str, object] = {
            "charge_id": f"mock_ch_{uuid.uuid4().hex[:12]}",
            "order_id": payload.order_id,
            "amount_cents": payload.amount_cents,
            "currency": payload.currency,
            "mock": True,
            "status": "approved",
            "applied_fault": applied,
            "idempotent_replay": False,
            "duplicate_charge_risk": duplicate_risk,
        }
        if idem_key:
            idempotency_store.put(idem_key, result)
        return result

    return app


app = create_payment_app()
