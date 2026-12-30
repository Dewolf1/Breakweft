"""Resilience primitives: CircuitBreaker, deterministic jitter backoff, and idempotency store."""

from __future__ import annotations

import hashlib
import random
import time
from collections import OrderedDict
from collections.abc import Callable

from breakweft.schemas import CircuitState


class CircuitBreaker:
    """Thread/async-safe single-process state machine for fast failure isolation."""

    def __init__(
        self,
        failure_threshold: int = 5,
        recovery_timeout_s: float = 4.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failure_threshold = max(1, failure_threshold)
        self.recovery_timeout_s = max(0.1, recovery_timeout_s)
        self._clock = clock
        self._state: CircuitState = "closed"
        self._consecutive_failures: int = 0
        self._opened_at: float | None = None
        self._half_open_in_flight: bool = False

    @property
    def state(self) -> CircuitState:
        if (
            self._state == "open"
            and self._opened_at is not None
            and (self._clock() - self._opened_at) >= self.recovery_timeout_s
        ):
            return "half_open"
        return self._state

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def allow_request(self) -> tuple[bool, CircuitState]:
        """Return (allowed, observed_state)."""
        now = self._clock()
        if self._state == "closed":
            return True, "closed"
        if self._state == "open":
            if self._opened_at is not None and (now - self._opened_at) >= self.recovery_timeout_s:
                self._state = "half_open"
                self._half_open_in_flight = True
                return True, "half_open"
            return False, "open"
        # half_open: allow one probe at a time
        if not self._half_open_in_flight:
            self._half_open_in_flight = True
            return True, "half_open"
        return False, "half_open"

    def record_success(self) -> CircuitState:
        self._consecutive_failures = 0
        self._opened_at = None
        self._half_open_in_flight = False
        self._state = "closed"
        return self._state

    def record_failure(self) -> CircuitState:
        self._consecutive_failures += 1
        self._half_open_in_flight = False
        if self._state == "half_open" or self._consecutive_failures >= self.failure_threshold:
            self._state = "open"
            self._opened_at = self._clock()
        return self._state

    def reset(self) -> None:
        self._state = "closed"
        self._consecutive_failures = 0
        self._opened_at = None
        self._half_open_in_flight = False


def compute_backoff_ms(
    seed: int,
    seq: int,
    attempt: int,
    base_backoff_ms: int,
    max_backoff_ms: int,
) -> float:
    """Deterministic full-jitter exponential backoff derived from (seed, seq, attempt)."""
    if base_backoff_ms <= 0 or max_backoff_ms <= 0:
        return 0.0
    ceiling = min(max_backoff_ms, base_backoff_ms * (2 ** max(0, attempt - 1)))
    digest = hashlib.sha256(f"{seed}:{seq}:{attempt}:backoff".encode()).digest()
    rng_seed = int.from_bytes(digest[:8], "big")
    rng = random.Random(rng_seed)
    return round(rng.uniform(0.0, float(ceiling)), 2)


class IdempotencyStore[T]:
    """Bounded LRU store for deduplicating mock payment requests by idempotency key."""

    def __init__(self, max_entries: int = 4096) -> None:
        self.max_entries = max(16, max_entries)
        self._entries: OrderedDict[str, T] = OrderedDict()

    def get(self, key: str) -> T | None:
        value = self._entries.get(key)
        if value is not None:
            self._entries.move_to_end(key)
        return value

    def put(self, key: str, value: T) -> None:
        if key in self._entries:
            self._entries.move_to_end(key)
        self._entries[key] = value
        while len(self._entries) > self.max_entries:
            self._entries.popitem(last=False)

    def clear(self) -> None:
        self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)
