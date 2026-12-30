"""Shared typed Pydantic v2 schemas for Breakweft scenarios, runs, metrics, and reports."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from breakweft.config import (
    MAX_CONCURRENCY,
    MAX_DELAY_MS,
    MAX_DURATION_S,
    MAX_RETRIES,
    MAX_RPS,
    MAX_TIMEOUT_MS,
    MIN_TIMEOUT_MS,
)

DependencyId = Literal["inventory", "payment"]
FaultType = Literal["none", "delay", "error_5xx", "unavailable"]
OperationType = Literal["create_order", "check_inventory", "get_order"]
RunMode = Literal["naive", "resilient"]
RunStatus = Literal["queued", "running", "completed", "cancelled", "failed"]
OutcomeType = Literal[
    "success",
    "timeout",
    "error_5xx",
    "unavailable",
    "circuit_open",
    "cancelled",
]
CircuitState = Literal["closed", "open", "half_open"]


class WorkloadMix(BaseModel):
    model_config = ConfigDict(extra="forbid")

    create_order: float = Field(default=0.7, ge=0.0, le=1.0)
    check_inventory: float = Field(default=0.2, ge=0.0, le=1.0)
    get_order: float = Field(default=0.1, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def validate_positive_sum(self) -> WorkloadMix:
        total = self.create_order + self.check_inventory + self.get_order
        if total <= 0.0:
            raise ValueError("workload_mix weights must sum to a positive value")
        return self

    def normalized(self) -> dict[OperationType, float]:
        total = self.create_order + self.check_inventory + self.get_order
        return {
            "create_order": self.create_order / total,
            "check_inventory": self.check_inventory / total,
            "get_order": self.get_order / total,
        }


class FaultConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dependency: DependencyId = "payment"
    fault_type: FaultType = "delay"
    fault_pct: int = Field(default=80, ge=0, le=100)
    start_offset_s: float = Field(default=3.0, ge=0.0, le=MAX_DURATION_S)
    end_offset_s: float = Field(default=10.0, ge=0.0, le=MAX_DURATION_S)
    delay_ms: int = Field(default=1500, ge=0, le=MAX_DELAY_MS)
    retry_fault_pct: int = Field(
        default=20,
        ge=0,
        le=100,
        description="Probability (0-100) that a retry attempt inside the window also faults.",
    )

    @model_validator(mode="after")
    def validate_window(self) -> FaultConfig:
        if self.end_offset_s < self.start_offset_s:
            raise ValueError("fault.end_offset_s must be >= fault.start_offset_s")
        if self.fault_type == "delay" and self.fault_pct > 0 and self.delay_ms == 0:
            raise ValueError("fault.delay_ms must be > 0 when fault_type is 'delay'")
        return self


class ReliabilityThresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_success_rate_pct: float = Field(default=80.0, ge=0.0, le=100.0)
    max_p95_ms: float = Field(default=1500.0, gt=0.0, le=30000.0)
    max_retry_amplification: float = Field(default=2.0, ge=1.0, le=10.0)


class ScenarioConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=80, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9 _\-]{1,79}$")
    description: str = Field(default="", max_length=500)
    seed: int = Field(default=42, ge=0, le=2_147_483_647)
    duration_s: int = Field(default=15, ge=1, le=MAX_DURATION_S)
    rps: int = Field(default=6, ge=1, le=MAX_RPS)
    max_concurrency: int = Field(default=8, ge=1, le=MAX_CONCURRENCY)
    workload_mix: WorkloadMix = Field(default_factory=WorkloadMix)
    fault: FaultConfig = Field(default_factory=FaultConfig)
    thresholds: ReliabilityThresholds = Field(default_factory=ReliabilityThresholds)

    @model_validator(mode="after")
    def validate_fault_within_duration(self) -> ScenarioConfig:
        if self.fault.start_offset_s > self.duration_s:
            raise ValueError("fault.start_offset_s cannot exceed duration_s")
        if self.fault.end_offset_s > self.duration_s:
            raise ValueError("fault.end_offset_s cannot exceed duration_s")
        return self


class ResiliencePolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_ms: int = Field(default=600, ge=MIN_TIMEOUT_MS, le=MAX_TIMEOUT_MS)
    max_retries: int = Field(default=2, ge=0, le=MAX_RETRIES)
    base_backoff_ms: int = Field(default=60, ge=0, le=1000)
    max_backoff_ms: int = Field(default=400, ge=0, le=2000)
    circuit_breaker_enabled: bool = True
    circuit_failure_threshold: int = Field(default=5, ge=2, le=20)
    circuit_recovery_timeout_s: float = Field(default=4.0, ge=0.5, le=30.0)
    idempotency_enabled: bool = True

    @classmethod
    def for_mode(cls, mode: RunMode) -> ResiliencePolicy:
        if mode == "naive":
            return cls(
                timeout_ms=MAX_TIMEOUT_MS,
                max_retries=1,
                base_backoff_ms=0,
                max_backoff_ms=0,
                circuit_breaker_enabled=False,
                circuit_failure_threshold=20,
                circuit_recovery_timeout_s=30.0,
                idempotency_enabled=False,
            )
        return cls(
            timeout_ms=600,
            max_retries=2,
            base_backoff_ms=60,
            max_backoff_ms=400,
            circuit_breaker_enabled=True,
            circuit_failure_threshold=5,
            circuit_recovery_timeout_s=4.0,
            idempotency_enabled=True,
        )


class PlannedRequest(BaseModel):
    seq: int
    scheduled_offset_ms: int
    operation: OperationType
    sku: str
    quantity: int
    amount_cents: int
    order_id: str
    idempotency_key: str
    dependency: DependencyId
    in_fault_window: bool
    planned_fault: FaultType
    delay_ms: int
    retry_faults: dict[int, FaultType] = Field(default_factory=dict)


class ScenarioCreate(ScenarioConfig):
    pass


class ScenarioOut(ScenarioConfig):
    id: str
    is_sample: bool = False
    created_at: datetime
    updated_at: datetime


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario_id: str
    mode: RunMode = "naive"
    resilience_override: ResiliencePolicy | None = None


class ReplayRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: RunMode | None = None
    resilience_override: ResiliencePolicy | None = None


class TimelineBucket(BaseModel):
    second: int
    total: int
    success: int
    failure: int
    timeout: int
    circuit_open: int
    p95_ms: float
    retries: int
    in_fault_window: bool


class RunMetrics(BaseModel):
    total_planned: int = 0
    total_completed: int = 0
    success_count: int = 0
    failure_count: int = 0
    success_rate_pct: float = 0.0
    timeout_count: int = 0
    error_5xx_count: int = 0
    unavailable_count: int = 0
    circuit_open_count: int = 0
    cancelled_count: int = 0
    total_attempts: int = 0
    retry_count: int = 0
    retry_amplification: float = 1.0
    idempotent_replays: int = 0
    duplicate_charge_risk_count: int = 0
    p50_ms: float = 0.0
    p95_ms: float = 0.0
    p99_ms: float = 0.0
    mean_ms: float = 0.0
    max_ms: float = 0.0
    recovery_time_ms: float | None = None
    wall_duration_ms: float = 0.0
    timeline: list[TimelineBucket] = Field(default_factory=list)


class RunEventOut(BaseModel):
    id: int
    run_id: str
    seq: int
    operation: OperationType
    dependency: DependencyId
    scheduled_offset_ms: int
    actual_elapsed_ms: float
    latency_ms: float
    status_code: int
    outcome: OutcomeType
    attempts: int
    planned_fault: FaultType
    applied_fault: FaultType
    circuit_state: CircuitState
    idempotent_replay: bool
    duplicate_charge_risk: bool
    retry_backoff_ms: float
    error_detail: str | None = None
    recorded_at: datetime


class RunSummaryOut(BaseModel):
    id: str
    scenario_id: str
    scenario_name: str
    parent_run_id: str | None = None
    mode: RunMode
    status: RunStatus
    plan_hash: str
    fault_reset_confirmed: bool
    error_message: str | None = None
    metrics: RunMetrics
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime


class RunDetailOut(RunSummaryOut):
    config_snapshot: ScenarioConfig
    resilience_policy: ResiliencePolicy
    events_count: int


class FaultSessionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=128)
    ttl_s: int = Field(default=60, ge=5, le=180)
    fault_type: FaultType = "none"
    delay_ms: int = Field(default=0, ge=0, le=MAX_DELAY_MS)


class FaultSessionStatus(BaseModel):
    service: DependencyId
    active: bool
    run_id: str | None = None
    fault_type: FaultType = "none"
    delay_ms: int = 0
    expires_at_epoch: float | None = None
    applied_count: int = 0


class MetricDelta(BaseModel):
    success_rate_pct_delta: float
    p50_ms_delta: float
    p95_ms_delta: float
    p99_ms_delta: float
    retry_amplification_delta: float
    retry_count_delta: int
    timeout_count_delta: int
    circuit_open_count_delta: int
    duplicate_charge_risk_delta: int
    recovery_time_ms_delta: float | None = None


class ThresholdEvaluation(BaseModel):
    passed: bool
    violations: list[str] = Field(default_factory=list)


class ComparisonReport(BaseModel):
    schema_version: str = "1.0"
    generated_at: datetime
    baseline: RunDetailOut
    candidate: RunDetailOut
    plan_hash_match: bool
    deltas: MetricDelta
    baseline_thresholds: ThresholdEvaluation
    candidate_thresholds: ThresholdEvaluation
    caveats: list[str]


class InsightCitation(BaseModel):
    claim: str
    hypothesis: bool = True
    event_ids: list[int] = Field(default_factory=list)


class InsightResponse(BaseModel):
    available: bool
    provider: str = "gemini"
    model: str | None = None
    summary: str
    findings: list[InsightCitation] = Field(default_factory=list)
    recommendations: list[InsightCitation] = Field(default_factory=list)
    caveat: str


class ServiceHealth(BaseModel):
    service: str
    status: Literal["healthy", "degraded", "unreachable"]
    latency_ms: float | None = None
    detail: str | None = None


class SystemHealthResponse(BaseModel):
    status: Literal["healthy", "degraded"]
    version: str
    active_run_id: str | None = None
    gemini_enabled: bool
    services: list[ServiceHealth]
