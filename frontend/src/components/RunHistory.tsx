import { Eye, RotateCcw, GitCompareArrows } from "lucide-react";
import type { RunSummaryOut, RunMode } from "../types";

interface RunHistoryProps {
  runs: RunSummaryOut[];
  onInspect: (runId: string) => void;
  onReplay: (runId: string, mode: RunMode) => Promise<void>;
  onComparePair: (baselineId: string, candidateId: string) => void;
}

function statusClass(status: string): string {
  if (status === "completed") return "teal";
  if (status === "running" || status === "queued") return "blue";
  if (status === "cancelled") return "amber";
  return "red";
}

export function RunHistory({
  runs,
  onInspect,
  onReplay,
  onComparePair,
}: RunHistoryProps) {
  if (runs.length === 0) {
    return (
      <div className="empty-state">
        <h3>No experiment runs recorded yet</h3>
        <p>Start a baseline or candidate experiment from Scenarios to build comparable history.</p>
      </div>
    );
  }

  return (
    <div className="panel">
      <div className="panel-header">
        <h3 className="panel-title">Run History ({runs.length})</h3>
        <span className="field-hint">
          Replays preserve stored configs and never mutate original baseline runs.
        </span>
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Scenario</th>
              <th>Mode</th>
              <th>Status</th>
              <th className="mono">Plan Hash</th>
              <th className="mono">Success</th>
              <th className="mono">p95</th>
              <th className="mono">Retry Amp</th>
              <th>Reset</th>
              <th>Actions</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => (
              <tr key={r.id}>
                <td>
                  <strong>{r.scenario_name}</strong>
                  {r.parent_run_id && (
                    <span className="badge blue" style={{ marginLeft: 6 }}>
                      replay
                    </span>
                  )}
                </td>
                <td>
                  <span className={`badge ${r.mode === "resilient" ? "teal" : "amber"}`}>
                    {r.mode}
                  </span>
                </td>
                <td>
                  <span className={`badge ${statusClass(r.status)}`}>{r.status}</span>
                </td>
                <td className="mono">{r.plan_hash.slice(0, 10)}</td>
                <td className="mono">{r.metrics.success_rate_pct.toFixed(1)}%</td>
                <td className="mono">{r.metrics.p95_ms.toFixed(0)} ms</td>
                <td className="mono">{r.metrics.retry_amplification.toFixed(2)}x</td>
                <td className="mono">{r.fault_reset_confirmed ? "ok" : "—"}</td>
                <td>
                  <div style={{ display: "flex", gap: 6 }}>
                    <button
                      className="btn btn-sm"
                      type="button"
                      onClick={() => onInspect(r.id)}
                    >
                      <Eye size={12} /> View
                    </button>
                    <button
                      className="btn btn-sm btn-primary"
                      type="button"
                      onClick={() => onReplay(r.id, r.mode === "naive" ? "resilient" : "naive")}
                    >
                      <RotateCcw size={12} /> Replay{" "}
                      {r.mode === "naive" ? "Resilient" : "Naive"}
                    </button>
                    {r.parent_run_id && (
                      <button
                        className="btn btn-sm"
                        type="button"
                        onClick={() => onComparePair(r.parent_run_id!, r.id)}
                      >
                        <GitCompareArrows size={12} /> Compare
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
