"""Explicit, bounded fault-injection control state for bundled demo services.

Faults can only be applied when an active run session has been registered via
`POST /__faults/session`, and every session carries a strict TTL so faults
automatically expire and reset even if the controller crashes.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request

from breakweft.config import MAX_DELAY_MS
from breakweft.schemas import DependencyId, FaultSessionRequest, FaultSessionStatus, FaultType

ALLOWED_FAULTS: frozenset[str] = frozenset({"none", "delay", "error_5xx", "unavailable"})


@dataclass
class FaultSessionState:
    active: bool = False
    run_id: str | None = None
    fault_type: FaultType = "none"
    delay_ms: int = 0
    expires_at_epoch: float | None = None
    applied_count: int = 0


class FaultController:
    def __init__(self, service: DependencyId) -> None:
        self.service = service
        self._state = FaultSessionState()
        self._lock = asyncio.Lock()

    def _expire_if_needed(self) -> None:
        if (
            self._state.active
            and self._state.expires_at_epoch is not None
            and time.monotonic() >= self._state.expires_at_epoch
        ):
            self._state = FaultSessionState()

    async def start_session(self, req: FaultSessionRequest) -> FaultSessionStatus:
        async with self._lock:
            self._state = FaultSessionState(
                active=True,
                run_id=req.run_id,
                fault_type=req.fault_type,
                delay_ms=min(req.delay_ms, MAX_DELAY_MS),
                expires_at_epoch=time.monotonic() + req.ttl_s,
                applied_count=0,
            )
            return self._snapshot()

    async def reset(self) -> FaultSessionStatus:
        async with self._lock:
            self._state = FaultSessionState()
            return self._snapshot()

    async def status(self) -> FaultSessionStatus:
        async with self._lock:
            self._expire_if_needed()
            return self._snapshot()

    def _snapshot(self) -> FaultSessionStatus:
        return FaultSessionStatus(
            service=self.service,
            active=self._state.active,
            run_id=self._state.run_id,
            fault_type=self._state.fault_type,
            delay_ms=self._state.delay_ms,
            expires_at_epoch=self._state.expires_at_epoch,
            applied_count=self._state.applied_count,
        )

    async def maybe_inject(self, request: Request) -> FaultType:
        """Apply a bounded fault when authorized by an active session and request header."""
        header_run_id = request.headers.get("X-Breakweft-Run-Id")
        header_target = request.headers.get("X-Breakweft-Fault-Target")
        header_fault = request.headers.get("X-Breakweft-Fault-Type", "none")
        raw_delay = request.headers.get("X-Breakweft-Fault-Delay-Ms", "0")

        if not header_run_id or header_target != self.service or header_fault == "none":
            return "none"

        if header_fault not in ALLOWED_FAULTS:
            return "none"

        try:
            requested_delay = max(0, min(int(raw_delay), MAX_DELAY_MS))
        except ValueError:
            requested_delay = 0

        async with self._lock:
            self._expire_if_needed()
            if not self._state.active or self._state.run_id != header_run_id:
                return "none"
            self._state.applied_count += 1

        fault: FaultType = header_fault  # type: ignore[assignment]
        if fault == "delay":
            await asyncio.sleep(requested_delay / 1000.0)
            return "delay"
        if fault == "error_5xx":
            raise HTTPException(
                status_code=500,
                detail=f"Synthetic 5xx fault injected by Breakweft in {self.service}",
                headers={"X-Breakweft-Applied-Fault": "error_5xx"},
            )
        if fault == "unavailable":
            raise HTTPException(
                status_code=503,
                detail=f"Simulated unavailability injected by Breakweft in {self.service}",
                headers={"X-Breakweft-Applied-Fault": "unavailable"},
            )
        return "none"


def build_fault_router(controller: FaultController) -> APIRouter:
    router = APIRouter(prefix="/__faults", tags=["fault-controls"])

    @router.post("/session", response_model=FaultSessionStatus)
    async def start_session(req: FaultSessionRequest) -> FaultSessionStatus:
        return await controller.start_session(req)

    @router.post("/reset", response_model=FaultSessionStatus)
    async def reset_session() -> FaultSessionStatus:
        return await controller.reset()

    @router.get("/status", response_model=FaultSessionStatus)
    async def get_status() -> FaultSessionStatus:
        return await controller.status()

    return router
