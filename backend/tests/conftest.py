"""Shared pytest fixtures routing real HTTP requests through Breakweft's ASGI demo services."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlparse

import httpx
import pytest
from fastapi import FastAPI

from breakweft.api.app import create_app
from breakweft.config import Settings
from breakweft.demo.inventory import create_inventory_app
from breakweft.demo.order_api import create_order_api_app
from breakweft.demo.payment import create_payment_app


class MultiServiceASGITransport(httpx.AsyncBaseTransport):
    """Routes HTTP requests by host/port directly to the real FastAPI demo services."""

    def __init__(self, apps_by_authority: dict[str, FastAPI]) -> None:
        self._transports = {
            authority: httpx.ASGITransport(app=app) for authority, app in apps_by_authority.items()
        }

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        parsed = urlparse(str(request.url))
        authority = f"{parsed.hostname}:{parsed.port}"
        transport = self._transports.get(authority)
        if transport is None:
            raise httpx.ConnectError(f"No in-process ASGI service bound for {authority}")
        return await transport.handle_async_request(request)

    async def aclose(self) -> None:
        for transport in self._transports.values():
            await transport.aclose()


@pytest.fixture
def demo_stack(
    tmp_path: Path,
) -> tuple[FastAPI, dict[str, FastAPI], Callable[[], httpx.AsyncClient]]:
    inv_app = create_inventory_app()
    pay_app = create_payment_app()

    dep_transport = MultiServiceASGITransport(
        {
            "127.0.0.1:8002": inv_app,
            "127.0.0.1:8003": pay_app,
        }
    )

    def dep_client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=dep_transport)

    order_app = create_order_api_app(
        inventory_url="http://127.0.0.1:8002",
        payment_url="http://127.0.0.1:8003",
        client_factory=dep_client_factory,
    )

    all_transport = MultiServiceASGITransport(
        {
            "127.0.0.1:8001": order_app,
            "127.0.0.1:8002": inv_app,
            "127.0.0.1:8003": pay_app,
        }
    )

    def controller_client_factory() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=all_transport)

    settings = Settings(
        host="127.0.0.1",
        port=8000,
        db_url=f"sqlite:///{tmp_path / 'test.db'}",
        order_api_url="http://127.0.0.1:8001",
        inventory_url="http://127.0.0.1:8002",
        payment_url="http://127.0.0.1:8003",
        cors_origins=("http://127.0.0.1:5173",),
        scenarios_dir=tmp_path / "no-scenarios",
        gemini_api_key=None,
        gemini_model="gemini-helium",
    )

    controller_app = create_app(settings=settings, client_factory=controller_client_factory)
    services = {"inventory": inv_app, "payment": pay_app, "order-api": order_app}
    return controller_app, services, controller_client_factory
