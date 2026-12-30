"""Deterministic seeded workload and fault-decision scheduler."""

from __future__ import annotations

import hashlib
import json
import random

from breakweft.config import MAX_RETRIES, MAX_TOTAL_REQUESTS
from breakweft.schemas import FaultType, OperationType, PlannedRequest, ScenarioConfig

SYNTHETIC_SKUS: tuple[tuple[str, int], ...] = (
    ("SKU-WIDGET-A", 2400),
    ("SKU-SENSOR-B", 4900),
    ("SKU-VALVE-C", 8500),
    ("SKU-RELAY-D", 3200),
    ("SKU-MODULE-E", 12900),
    ("SKU-CABLE-F", 1500),
)


def _pick_operation(rng: random.Random, weights: dict[OperationType, float]) -> OperationType:
    roll = rng.random()
    cumulative = 0.0
    ops: tuple[OperationType, ...] = ("create_order", "check_inventory", "get_order")
    for op in ops:
        cumulative += weights[op]
        if roll <= cumulative:
            return op
    return "create_order"


def _operation_dependency(op: OperationType, configured_dep: str) -> str:
    if op == "check_inventory":
        return "inventory"
    if op == "get_order":
        return "inventory"
    return configured_dep


def generate_plan(config: ScenarioConfig) -> tuple[list[PlannedRequest], str]:
    """Generate a reproducible ordered request plan and its canonical SHA-256 hash.

    Given the same ScenarioConfig (including seed), this function ALWAYS yields
    the exact same request list, idempotency keys, fault decisions, and plan hash.
    """
    rng = random.Random(config.seed)
    total_requests = min(config.duration_s * config.rps, MAX_TOTAL_REQUESTS)
    interval_ms = 1000.0 / config.rps
    weights = config.workload_mix.normalized()

    fault = config.fault
    start_ms = fault.start_offset_s * 1000.0
    end_ms = fault.end_offset_s * 1000.0

    plan: list[PlannedRequest] = []
    for seq in range(total_requests):
        scheduled_offset_ms = round(seq * interval_ms)
        op = _pick_operation(rng, weights)
        sku, unit_price = rng.choice(SYNTHETIC_SKUS)
        quantity = rng.randint(1, 3)
        amount_cents = unit_price * quantity
        order_id = f"ord-{config.seed}-{seq:04d}"
        idempotency_key = f"idem-{config.seed}-{seq:04d}"

        # Primary fault roll (always consumed to keep PRNG stream aligned)
        primary_roll = rng.randint(1, 100)
        retry_rolls = [rng.randint(1, 100) for _ in range(MAX_RETRIES)]

        in_window = fault.fault_type != "none" and start_ms <= scheduled_offset_ms <= end_ms
        # Only operations that touch the targeted dependency receive its fault.
        touches_dependency = op == "create_order" or fault.dependency == "inventory"

        planned_fault: FaultType = "none"
        delay_ms = 0
        retry_faults: dict[int, FaultType] = {}

        if in_window and touches_dependency:
            if primary_roll <= fault.fault_pct:
                planned_fault = fault.fault_type
                delay_ms = fault.delay_ms if fault.fault_type == "delay" else 0
            for idx, r_roll in enumerate(retry_rolls, start=2):
                retry_faults[idx] = fault.fault_type if r_roll <= fault.retry_fault_pct else "none"
        else:
            for idx in range(2, MAX_RETRIES + 2):
                retry_faults[idx] = "none"

        plan.append(
            PlannedRequest(
                seq=seq,
                scheduled_offset_ms=scheduled_offset_ms,
                operation=op,
                sku=sku,
                quantity=quantity,
                amount_cents=amount_cents,
                order_id=order_id,
                idempotency_key=idempotency_key,
                dependency=fault.dependency,
                in_fault_window=in_window,
                planned_fault=planned_fault,
                delay_ms=delay_ms,
                retry_faults=retry_faults,
            )
        )

    plan_hash = compute_plan_hash(plan)
    return plan, plan_hash


def compute_plan_hash(plan: list[PlannedRequest]) -> str:
    canonical = json.dumps(
        [item.model_dump(mode="json") for item in plan],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()
