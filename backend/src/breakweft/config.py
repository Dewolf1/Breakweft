"""Server-side configuration and strict internal allowlist boundaries."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

ALLOWED_FAULT_DEPENDENCIES: frozenset[str] = frozenset({"inventory", "payment"})
ALLOWED_INTERNAL_HOSTS: frozenset[str] = frozenset(
    {
        "127.0.0.1",
        "localhost",
        "order-api",
        "inventory",
        "payment",
        "controller",
    }
)

# Hard server-side safety bounds
MAX_DURATION_S = 120
MAX_RPS = 50
MAX_CONCURRENCY = 32
MAX_TOTAL_REQUESTS = 2000
MAX_DELAY_MS = 5000
MAX_TIMEOUT_MS = 5000
MIN_TIMEOUT_MS = 50
MAX_RETRIES = 3
MAX_FAULT_SESSION_TTL_S = 180


def validate_internal_url(url: str, name: str) -> str:
    """Ensure a configured service URL targets only an allowed internal host."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"{name} must use http or https scheme, got {parsed.scheme!r}")
    if not parsed.hostname or parsed.hostname not in ALLOWED_INTERNAL_HOSTS:
        raise ValueError(
            f"{name} host {parsed.hostname!r} is not in the internal allowlist "
            f"{sorted(ALLOWED_INTERNAL_HOSTS)}"
        )
    return url.rstrip("/")


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    db_url: str
    order_api_url: str
    inventory_url: str
    payment_url: str
    cors_origins: tuple[str, ...]
    scenarios_dir: Path
    gemini_api_key: str | None
    gemini_model: str

    @classmethod
    def from_env(cls) -> Settings:
        raw_origins = os.getenv(
            "BREAKWEFT_CORS_ORIGINS",
            "http://127.0.0.1:5173,http://localhost:5173",
        )
        origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip())

        default_scenarios = Path("/app/scenarios")
        if not default_scenarios.exists():
            default_scenarios = Path(__file__).resolve().parents[3] / "scenarios"

        return cls(
            host=os.getenv("BREAKWEFT_HOST", "127.0.0.1"),
            port=int(os.getenv("BREAKWEFT_PORT", "8000")),
            db_url=os.getenv("BREAKWEFT_DB_URL", "sqlite:///./data/breakweft.db"),
            order_api_url=validate_internal_url(
                os.getenv("BREAKWEFT_ORDER_API_URL", "http://127.0.0.1:8001"),
                "BREAKWEFT_ORDER_API_URL",
            ),
            inventory_url=validate_internal_url(
                os.getenv("BREAKWEFT_INVENTORY_URL", "http://127.0.0.1:8002"),
                "BREAKWEFT_INVENTORY_URL",
            ),
            payment_url=validate_internal_url(
                os.getenv("BREAKWEFT_PAYMENT_URL", "http://127.0.0.1:8003"),
                "BREAKWEFT_PAYMENT_URL",
            ),
            cors_origins=origins,
            scenarios_dir=Path(os.getenv("BREAKWEFT_SCENARIOS_DIR", str(default_scenarios))),
            gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
            gemini_model=os.getenv("BREAKWEFT_GEMINI_MODEL", "gemini-helium"),
        )
