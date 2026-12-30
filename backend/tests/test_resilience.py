"""Unit tests for circuit breaker, idempotency store, and seeded backoff jitter."""

from __future__ import annotations

from breakweft.resilience import CircuitBreaker, IdempotencyStore, compute_backoff_ms


def test_circuit_breaker_full_lifecycle() -> None:
    now = [0.0]
    cb = CircuitBreaker(failure_threshold=3, recovery_timeout_s=4.0, clock=lambda: now[0])

    assert cb.state == "closed"
    assert cb.allow_request() == (True, "closed")

    assert cb.record_failure() == "closed"
    assert cb.record_failure() == "closed"
    assert cb.record_failure() == "open"

    # Blocks fast while open
    assert cb.allow_request() == (False, "open")

    # Advances past recovery timeout -> half_open single probe
    now[0] = 4.1
    assert cb.state == "half_open"
    assert cb.allow_request() == (True, "half_open")
    assert cb.allow_request() == (False, "half_open")  # second concurrent probe rejected

    # Probe failure re-opens circuit
    assert cb.record_failure() == "open"
    assert cb.allow_request() == (False, "open")

    # Next recovery probe succeeds -> closed
    now[0] = 8.5
    assert cb.allow_request() == (True, "half_open")
    assert cb.record_success() == "closed"
    assert cb.consecutive_failures == 0


def test_compute_backoff_ms_is_deterministic_and_bounded() -> None:
    a = compute_backoff_ms(seed=42, seq=7, attempt=1, base_backoff_ms=60, max_backoff_ms=400)
    b = compute_backoff_ms(seed=42, seq=7, attempt=1, base_backoff_ms=60, max_backoff_ms=400)
    c = compute_backoff_ms(seed=42, seq=8, attempt=1, base_backoff_ms=60, max_backoff_ms=400)
    assert a == b
    assert 0.0 <= a <= 60.0
    assert 0.0 <= c <= 60.0
    d = compute_backoff_ms(seed=42, seq=7, attempt=5, base_backoff_ms=60, max_backoff_ms=400)
    assert 0.0 <= d <= 400.0
    assert (
        compute_backoff_ms(seed=42, seq=7, attempt=1, base_backoff_ms=0, max_backoff_ms=400) == 0.0
    )


def test_idempotency_store_evicts_lru() -> None:
    store: IdempotencyStore[str] = IdempotencyStore(max_entries=16)
    for i in range(20):
        store.put(f"k-{i}", f"v-{i}")
    assert len(store) == 16
    assert store.get("k-0") is None
    assert store.get("k-19") == "v-19"
