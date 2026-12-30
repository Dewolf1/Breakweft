"""Demo Inventory Service with synthetic non-personal SKUs and bounded fault controls."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from breakweft.faults import FaultController, build_fault_router

SYNTHETIC_CATALOG: dict[str, dict[str, object]] = {
    "SKU-WIDGET-A": {"name": "Relay Widget A", "stock": 500, "unit_price_cents": 2400},
    "SKU-SENSOR-B": {"name": "Thermal Sensor B", "stock": 350, "unit_price_cents": 4900},
    "SKU-VALVE-C": {"name": "Flow Valve C", "stock": 200, "unit_price_cents": 8500},
    "SKU-RELAY-D": {"name": "Solid Relay D", "stock": 400, "unit_price_cents": 3200},
    "SKU-MODULE-E": {"name": "Control Module E", "stock": 120, "unit_price_cents": 12900},
    "SKU-CABLE-F": {"name": "Shielded Cable F", "stock": 900, "unit_price_cents": 1500},
}


class ReserveRequest(BaseModel):
    sku: str
    quantity: int = 1
    order_id: str


def create_inventory_app() -> FastAPI:
    app = FastAPI(title="Breakweft Demo Inventory Service", version="0.1.0")
    fault_controller = FaultController(service="inventory")
    app.state.fault_controller = fault_controller
    app.include_router(build_fault_router(fault_controller))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "healthy", "service": "inventory"}

    @app.get("/inventory/{sku}")
    async def get_inventory(sku: str, request: Request) -> dict[str, object]:
        applied = await fault_controller.maybe_inject(request)
        item = SYNTHETIC_CATALOG.get(sku)
        if not item:
            raise HTTPException(status_code=404, detail=f"Unknown synthetic SKU: {sku}")
        return {
            "sku": sku,
            **item,
            "applied_fault": applied,
        }

    @app.post("/inventory/reserve")
    async def reserve_inventory(payload: ReserveRequest, request: Request) -> dict[str, object]:
        applied = await fault_controller.maybe_inject(request)
        item = SYNTHETIC_CATALOG.get(payload.sku)
        if not item:
            raise HTTPException(status_code=404, detail=f"Unknown synthetic SKU: {payload.sku}")
        if payload.quantity <= 0 or payload.quantity > 10:
            raise HTTPException(status_code=400, detail="Quantity must be between 1 and 10")
        return {
            "reserved": True,
            "sku": payload.sku,
            "quantity": payload.quantity,
            "order_id": payload.order_id,
            "applied_fault": applied,
        }

    return app


app = create_inventory_app()
