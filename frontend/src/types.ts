export type DependencyId = "inventory" | "payment";
export type FaultType = "none" | "delay" | "error_5xx" | "unavailable";
export type OperationType = "create_order" | "check_inventory" | "get_order";
export type RunMode = "naive" | "resilient";
export type RunStatus = "queued" | "running" | "completed" | "cancelled" | "failed";
export type OutcomeType =
  | "success"
  | "timeout"
  | "error_5xx"
  | "unavailable"
  | "circuit_open"
  | "cancelled";
export type CircuitState = "closed" | "open" | "half_open";

export interface WorkloadMix {
  create_order: number;
  check_inventory: number;
  get_order: number;
}

export interface FaultConfig {
  dependency: DependencyId;
  fault_type: FaultType;
  fault_pct: number;
  start_offset_s: number;
  end_offset_s: number;
  delay_ms: number;
  retry_fault_pct: number;
}

export interface ReliabilityThresholds {
  min_success_rate_pct: number;
  max_p95_ms: number;
  max_retry_amplification: number;
}

export interface ScenarioConfig {
  name: string;
  description: string;
  seed: number;
  duration_s: number;
  rps: number;
  max_concurrency: number;
  workload_mix: WorkloadMix;
  fault: FaultConfig;
  thresholds: ReliabilityThresholds;
}

export interface ScenarioOut extends ScenarioConfig {
  id: string;
  is_sample: boolean;
  created_at: string;
  updated_at: string;
}

export interface ResiliencePolicy {
  timeout_ms: number;
  max_retries: number;
  base_backoff_ms: number;
  max_backoff_ms: number;
  circuit_breaker_enabled: boolean;
  circuit_failure_threshold: number;
  circuit_recovery_timeout_s: number;
  idempotency_enabled: boolean;
}

export interface TimelineBucket {
  second: number;
  total: number;
  success: number;
  failure: number;
  timeout: number;
  circuit_open: number;
  p95_ms: number;
  retries: number;
  in_fault_window: boolean;
}

export interface RunMetrics {
  total_planned: number;
  total_completed: number;
  success_count: number;
  failure_count: number;
  success_rate_pct: number;
  timeout_count: number;
  error_5xx_count: number;
  unavailable_count: number;
  circuit_open_count: number;
  cancelled_count: number;
  total_attempts: number;
  retry_count: number;
  retry_amplification: number;
  idempotent_replays: number;
  duplicate_charge_risk_count: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  mean_ms: number;
  max_ms: number;
  recovery_time_ms: number | null;
  wall_duration_ms: number;
  timeline: TimelineBucket[];
}

export interface RunEventOut {
  id: number;
  run_id: string;
  seq: number;
  operation: OperationType;
  dependency: DependencyId;
  scheduled_offset_ms: number;
  actual_elapsed_ms: number;
  latency_ms: number;
  status_code: number;
  outcome: OutcomeType;
  attempts: number;
  planned_fault: FaultType;
  applied_fault: FaultType;
  circuit_state: CircuitState;
  idempotent_replay: boolean;
  duplicate_charge_risk: boolean;
  retry_backoff_ms: number;
  error_detail: string | null;
  recorded_at?: string;
}

export interface RunSummaryOut {
  id: string;
  scenario_id: string;
  scenario_name: string;
  parent_run_id: string | null;
  mode: RunMode;
  status: RunStatus;
  plan_hash: string;
  fault_reset_confirmed: boolean;
  error_message: string | null;
  metrics: RunMetrics;
  started_at: string | null;
  finished_at: string | null;
  created_at: string;
}

export interface RunDetailOut extends RunSummaryOut {
  config_snapshot: ScenarioConfig;
  resilience_policy: ResiliencePolicy;
  events_count: number;
}

export interface MetricDelta {
  success_rate_pct_delta: number;
  p50_ms_delta: number;
  p95_ms_delta: number;
  p99_ms_delta: number;
  retry_amplification_delta: number;
  retry_count_delta: number;
  timeout_count_delta: number;
  circuit_open_count_delta: number;
  duplicate_charge_risk_delta: number;
  recovery_time_ms_delta: number | null;
}

export interface ThresholdEvaluation {
  passed: boolean;
  violations: string[];
}

export interface ComparisonReport {
  schema_version: string;
  generated_at: string;
  baseline: RunDetailOut;
  candidate: RunDetailOut;
  plan_hash_match: boolean;
  deltas: MetricDelta;
  baseline_thresholds: ThresholdEvaluation;
  candidate_thresholds: ThresholdEvaluation;
  caveats: string[];
}

export interface InsightCitation {
  claim: string;
  hypothesis: boolean;
  event_ids: number[];
}

export interface InsightResponse {
  available: boolean;
  provider: string;
  model: string | null;
  summary: string;
  findings: InsightCitation[];
  recommendations: InsightCitation[];
  caveat: string;
}

export interface ServiceHealth {
  service: string;
  status: "healthy" | "degraded" | "unreachable";
  latency_ms: number | null;
  detail: string | null;
}

export interface SystemHealthResponse {
  status: "healthy" | "degraded";
  version: string;
  active_run_id: string | null;
  gemini_enabled: boolean;
  services: ServiceHealth[];
}
