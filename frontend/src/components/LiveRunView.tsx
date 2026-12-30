import {
  ResponsiveContainer,
  BarChart,
  Bar,
  LineChart,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceArea,
} from "recharts";
import { Square, Download, RotateCcw, ShieldCheck, AlertTriangle } from "lucide-react";
import type { RunDetailOut, RunEventOut, RunMetrics } from "../types";
import { api } from "../api";

interface LiveRunViewProps {
  run: RunDetailOut | null;
  liveMetrics: RunMetrics | null;
  events: RunEventOut[];
  streamMode: "sse" | "polling" | "idle";
  onCancel: (runId: string) => Promise<void>;
  onReplay: (runId: string, mode: "naive" | "resilient") => Promise<void>;
}

function statusBadgeClass(status: string): string {
  if (status === "completed") return "teal";
  if (status === "running" || status === "queued") return "blue";
  if (status === "cancelled") return "amber";
  return "red";
}

function outcomeBadgeClass(outcome: string): string {
  if (outcome === "success") return "teal";
  if (outcome === "circuit_open" || outcome === "timeout") return "amber";
  return "red";
}

export function LiveRunView({
  run,
  liveMetrics,
  events,
  streamMode,
  onCancel,
  onReplay,
}: LiveRunViewProps) {
  if (!run) {
    return (
      <div className="empty-state">
        <h3>No run selected</h3>
        <p>Launch a naive or resilient experiment from Scenarios or select a stored run from History.</p>
      </div>
    );
  }

  const m = liveMetrics ?? run.metrics;
  const isActive = run.status === "running" || run.status === "queued";
  const pct = m.total_planned > 0 ? Math.min(100, Math.round((m.total_completed / m.total_planned) * 100)) : 0;
  const srClass = m.success_rate_pct >= 90 ? "healthy" : m.success_rate_pct >= 70 ? "degraded" : "danger";
  const faultStart = Math.floor(run.config_snapshot.fault.start_offset_s);
  const faultEnd = Math.ceil(run.config_snapshot.fault.end_offset_s);
  const lastCircuitState = events.length > 0 ? events[events.length - 1].circuit_state : "closed";
  const timelineChartData = m.timeline.map((b) => ({
    ...b,
    other_failure: Math.max(0, b.failure - b.timeout - b.circuit_open),
  }));

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="panel">
        <div className="panel-header" style={{ marginBottom: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <strong style={{ fontSize: 15 }}>{run.scenario_name}</strong>
            <span className={`badge ${run.mode === "resilient" ? "teal" : "amber"}`}>
              mode: {run.mode}
            </span>
            <span className={`badge ${statusBadgeClass(run.status)}`}>
              {run.status}
            </span>
            <span className="badge" title="Deterministic SHA-256 hash of planned workload and fault sequence">
              plan {run.plan_hash.slice(0, 12)}
            </span>
            {streamMode !== "idle" && (
              <span className={`badge ${streamMode === "sse" ? "teal" : "amber"}`}>
                {streamMode === "sse" ? "SSE live" : "poll fallback"}
              </span>
            )}
            {run.fault_reset_confirmed ? (
              <span className="badge teal" title="Demo service fault sessions and breakers reset cleanly">
                <ShieldCheck size={12} /> reset confirmed
              </span>
            ) : !isActive ? (
              <span className="badge amber">
                <AlertTriangle size={12} /> reset pending
              </span>
            ) : null}
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
            {isActive ? (
              <button
                className="btn btn-danger"
                type="button"
                onClick={() => onCancel(run.id)}
              >
                <Square size={14} /> Stop Run
              </button>
            ) : (
              <>
                <button
                  className="btn btn-sm btn-amber"
                  type="button"
                  onClick={() => onReplay(run.id, "naive")}
                >
                  <RotateCcw size={13} /> Replay Naive
                </button>
                <button
                  className="btn btn-sm btn-primary"
                  type="button"
                  onClick={() => onReplay(run.id, "resilient")}
                >
                  <RotateCcw size={13} /> Replay Resilient
                </button>
              </>
            )}
            <a
              className="btn btn-sm"
              href={api.exportRunUrl(run.id, "json")}
              download
            >
              <Download size={13} /> JSON
            </a>
            <a
              className="btn btn-sm"
              href={api.exportRunUrl(run.id, "md")}
              download
            >
              <Download size={13} /> MD
            </a>
          </div>
        </div>

        <div className="progress-bar" aria-label={`Progress ${pct}%`}>
          <div className="progress-fill" style={{ width: `${pct}%` }} />
        </div>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            fontFamily: "var(--mono)",
            fontSize: 11,
            color: "var(--text-dim)",
            marginTop: 6,
          }}
        >
          <span>
            {m.total_completed} / {m.total_planned} requests ({pct}%)
          </span>
          <span>
            fault: {run.config_snapshot.fault.dependency} → {run.config_snapshot.fault.fault_type}@
            {run.config_snapshot.fault.fault_pct}% ({run.config_snapshot.fault.start_offset_s}s–
            {run.config_snapshot.fault.end_offset_s}s)
          </span>
          <span>circuit: {lastCircuitState}</span>
        </div>

        {run.error_message && (
          <div className="banner error" style={{ marginTop: 10 }}>
            {run.error_message}
          </div>
        )}
      </div>

      <div className="grid-kpi">
        <div className="kpi-card">
          <div className="kpi-label">Success Rate</div>
          <div className={`kpi-value ${srClass}`}>{m.success_rate_pct.toFixed(1)}%</div>
          <div className="kpi-sub">
            {m.success_count} ok / {m.failure_count} fail
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Latency p50 / p95 / p99</div>
          <div className="kpi-value">{m.p95_ms.toFixed(0)} ms</div>
          <div className="kpi-sub">
            p50 {m.p50_ms.toFixed(0)} · p99 {m.p99_ms.toFixed(0)}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Retry Amplification</div>
          <div className={`kpi-value ${m.retry_amplification > 1.5 ? "degraded" : ""}`}>
            {m.retry_amplification.toFixed(2)}x
          </div>
          <div className="kpi-sub">
            {m.retry_count} retries ({m.total_attempts} attempts)
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Timeouts / Circuit Open</div>
          <div className={`kpi-value ${m.timeout_count > 0 ? "degraded" : ""}`}>
            {m.timeout_count} / {m.circuit_open_count}
          </div>
          <div className="kpi-sub">
            5xx: {m.error_5xx_count} · unavail: {m.unavailable_count}
          </div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">Recovery Time</div>
          <div className="kpi-value">
            {m.recovery_time_ms !== null ? `${m.recovery_time_ms.toFixed(0)} ms` : "n/a"}
          </div>
          <div className="kpi-sub">
            idem replays: {m.idempotent_replays} · dup risk: {m.duplicate_charge_risk_count}
          </div>
        </div>
      </div>

      <div className="grid-2">
        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Outcomes Timeline (per second)</h3>
            <span className="field-hint">Shaded zone = fault window</span>
          </div>
          {m.timeline.length === 0 ? (
            <div style={{ color: "var(--text-dim)", padding: 24, textAlign: "center" }}>
              Waiting for observed events…
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={timelineChartData}>
                <CartesianGrid stroke="#243140" strokeDasharray="3 3" />
                <XAxis dataKey="second" stroke="#90a1b5" fontSize={11} unit="s" />
                <YAxis stroke="#90a1b5" fontSize={11} allowDecimals={false} />
                <Tooltip
                  contentStyle={{
                    background: "#111820",
                    border: "1px solid #324457",
                    fontSize: 12,
                  }}
                />
                {run.config_snapshot.fault.fault_type !== "none" && (
                  <ReferenceArea
                    x1={faultStart}
                    x2={faultEnd}
                    fill="#f59e0b"
                    fillOpacity={0.08}
                  />
                )}
                <Bar dataKey="success" stackId="a" fill="#14b8a6" name="Success" />
                <Bar dataKey="timeout" stackId="a" fill="#f59e0b" name="Timeout" />
                <Bar dataKey="circuit_open" stackId="a" fill="#38bdf8" name="Circuit Open" />
                <Bar dataKey="other_failure" stackId="a" fill="#ef4444" name="Other Failure" />
              </BarChart>
            </ResponsiveContainer>
          )}
        </div>

        <div className="panel">
          <div className="panel-header">
            <h3 className="panel-title">Tail Latency p95 (ms)</h3>
            <span className="field-hint">Wall-clock observed per second</span>
          </div>
          {m.timeline.length === 0 ? (
            <div style={{ color: "var(--text-dim)", padding: 24, textAlign: "center" }}>
              Waiting for observed events…
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={m.timeline}>
                <CartesianGrid stroke="#243140" strokeDasharray="3 3" />
                <XAxis dataKey="second" stroke="#90a1b5" fontSize={11} unit="s" />
                <YAxis stroke="#90a1b5" fontSize={11} unit="ms" />
                <Tooltip
                  contentStyle={{
                    background: "#111820",
                    border: "1px solid #324457",
                    fontSize: 12,
                  }}
                />
                {run.config_snapshot.fault.fault_type !== "none" && (
                  <ReferenceArea
                    x1={faultStart}
                    x2={faultEnd}
                    fill="#f59e0b"
                    fillOpacity={0.08}
                  />
                )}
                <Line
                  type="monotone"
                  dataKey="p95_ms"
                  stroke="#38bdf8"
                  strokeWidth={2}
                  dot={{ r: 2.5 }}
                  name="p95 (ms)"
                />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recent Observed Events ({events.length})</h3>
          <span className="field-hint">Planned fault vs actually applied fault</span>
        </div>
        <div className="table-wrap" style={{ maxHeight: 320, overflowY: "auto" }}>
          <table>
            <thead>
              <tr>
                <th className="mono">seq</th>
                <th>op</th>
                <th className="mono">elapsed</th>
                <th className="mono">latency</th>
                <th>outcome</th>
                <th className="mono">http</th>
                <th className="mono">attempts</th>
                <th>planned</th>
                <th>applied</th>
                <th>circuit</th>
                <th>idem</th>
              </tr>
            </thead>
            <tbody>
              {events.length === 0 ? (
                <tr>
                  <td colSpan={11} style={{ textAlign: "center", color: "var(--text-dim)" }}>
                    No events recorded yet.
                  </td>
                </tr>
              ) : (
                events
                  .slice()
                  .reverse()
                  .slice(0, 80)
                  .map((ev) => (
                    <tr key={`${ev.seq}-${ev.id}`}>
                      <td className="mono">{ev.seq}</td>
                      <td>{ev.operation}</td>
                      <td className="mono">{(ev.actual_elapsed_ms / 1000).toFixed(2)}s</td>
                      <td className="mono">{ev.latency_ms.toFixed(1)} ms</td>
                      <td>
                        <span className={`badge ${outcomeBadgeClass(ev.outcome)}`}>
                          {ev.outcome}
                        </span>
                      </td>
                      <td className="mono">{ev.status_code}</td>
                      <td className="mono">{ev.attempts}</td>
                      <td className="mono">{ev.planned_fault}</td>
                      <td className="mono">{ev.applied_fault}</td>
                      <td className="mono">{ev.circuit_state}</td>
                      <td className="mono">
                        {ev.idempotent_replay
                          ? "replay"
                          : ev.duplicate_charge_risk
                            ? "dup-risk"
                            : "—"}
                      </td>
                    </tr>
                  ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
