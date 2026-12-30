import { useState, useEffect } from "react";
import { Download, Sparkles, AlertTriangle, CheckCircle2 } from "lucide-react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  Legend,
} from "recharts";
import type { ComparisonReport, InsightResponse, RunSummaryOut } from "../types";
import { api } from "../api";

interface CompareViewProps {
  runs: RunSummaryOut[];
  baselineId: string;
  candidateId: string;
  onSelectBaseline: (id: string) => void;
  onSelectCandidate: (id: string) => void;
}

function fmtSigned(v: number, suffix = "", digits = 2): string {
  const s = v > 0 ? "+" : "";
  return `${s}${v.toFixed(digits)}${suffix}`;
}

export function CompareView({
  runs,
  baselineId,
  candidateId,
  onSelectBaseline,
  onSelectCandidate,
}: CompareViewProps) {
  const [report, setReport] = useState<ComparisonReport | null>(null);
  const [insight, setInsight] = useState<InsightResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [insightLoading, setInsightLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!baselineId || !candidateId) {
      setReport(null);
      return;
    }
    let active = true;
    setLoading(true);
    setError(null);
    setInsight(null);
    api
      .compare(baselineId, candidateId)
      .then((res) => {
        if (active) setReport(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to compare runs");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [baselineId, candidateId]);

  async function loadInsight() {
    if (!candidateId) return;
    setInsightLoading(true);
    try {
      const res = await api.getInsights(candidateId);
      setInsight(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load insights");
    } finally {
      setInsightLoading(false);
    }
  }

  const chartData = report
    ? [
        {
          metric: "p50 (ms)",
          Baseline: report.baseline.metrics.p50_ms,
          Candidate: report.candidate.metrics.p50_ms,
        },
        {
          metric: "p95 (ms)",
          Baseline: report.baseline.metrics.p95_ms,
          Candidate: report.candidate.metrics.p95_ms,
        },
        {
          metric: "p99 (ms)",
          Baseline: report.baseline.metrics.p99_ms,
          Candidate: report.candidate.metrics.p99_ms,
        },
      ]
    : [];

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <div className="panel">
        <div className="grid-2">
          <div className="field">
            <label htmlFor="cmp-base">Baseline Run (typically naive)</label>
            <select
              id="cmp-base"
              value={baselineId}
              onChange={(e) => onSelectBaseline(e.target.value)}
            >
              <option value="">Select baseline run…</option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.scenario_name} [{r.mode}] {r.status} · {r.plan_hash.slice(0, 8)} ·{" "}
                  {r.metrics.success_rate_pct.toFixed(1)}%
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="cmp-cand">Candidate Run (typically resilient)</label>
            <select
              id="cmp-cand"
              value={candidateId}
              onChange={(e) => onSelectCandidate(e.target.value)}
            >
              <option value="">Select candidate run…</option>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.scenario_name} [{r.mode}] {r.status} · {r.plan_hash.slice(0, 8)} ·{" "}
                  {r.metrics.success_rate_pct.toFixed(1)}%
                </option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {error && <div className="banner error">{error}</div>}
      {loading && <div className="panel">Computing evidence-backed comparison…</div>}

      {!loading && !report && (
        <div className="empty-state">
          <h3>Select two runs to compare</h3>
          <p>
            Run a scenario in <code>naive</code> mode, replay it in <code>resilient</code> mode,
            then inspect side-by-side deltas, retry amplification, and caveats here.
          </p>
        </div>
      )}

      {report && (
        <>
          <div className={`banner ${report.plan_hash_match ? "success" : "warn"}`}>
            {report.plan_hash_match ? <CheckCircle2 size={16} /> : <AlertTriangle size={16} />}
            <div>
              <strong>
                {report.plan_hash_match
                  ? "Exact plan_hash match verified"
                  : "plan_hash mismatch — runs did NOT share identical fault decisions"}
              </strong>
              <div style={{ fontFamily: "var(--mono)", fontSize: 11, marginTop: 2 }}>
                baseline {report.baseline.plan_hash.slice(0, 12)} vs candidate{" "}
                {report.candidate.plan_hash.slice(0, 12)} · schema v{report.schema_version}
              </div>
            </div>
            <div style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
              <a
                className="btn btn-sm"
                href={api.exportCompareUrl(baselineId, candidateId, "json")}
                download
              >
                <Download size={13} /> JSON
              </a>
              <a
                className="btn btn-sm"
                href={api.exportCompareUrl(baselineId, candidateId, "md")}
                download
              >
                <Download size={13} /> Markdown
              </a>
            </div>
          </div>

          <div className="grid-kpi">
            <div className="kpi-card">
              <div className="kpi-label">Success Rate Δ</div>
              <div
                className={`kpi-value ${
                  report.deltas.success_rate_pct_delta > 0
                    ? "healthy"
                    : report.deltas.success_rate_pct_delta < 0
                      ? "danger"
                      : ""
                }`}
              >
                {fmtSigned(report.deltas.success_rate_pct_delta, " pp")}
              </div>
              <div className="kpi-sub">
                {report.baseline.metrics.success_rate_pct.toFixed(1)}% →{" "}
                {report.candidate.metrics.success_rate_pct.toFixed(1)}%
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">p95 Latency Δ</div>
              <div
                className={`kpi-value ${
                  report.deltas.p95_ms_delta < 0
                    ? "healthy"
                    : report.deltas.p95_ms_delta > 0
                      ? "degraded"
                      : ""
                }`}
              >
                {fmtSigned(report.deltas.p95_ms_delta, " ms", 1)}
              </div>
              <div className="kpi-sub">
                {report.baseline.metrics.p95_ms.toFixed(0)} →{" "}
                {report.candidate.metrics.p95_ms.toFixed(0)} ms
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Retry Amp Δ</div>
              <div
                className={`kpi-value ${
                  report.deltas.retry_amplification_delta > 0.05 ? "degraded" : ""
                }`}
              >
                {fmtSigned(report.deltas.retry_amplification_delta, "x", 3)}
              </div>
              <div className="kpi-sub">
                {report.baseline.metrics.retry_amplification.toFixed(2)}x →{" "}
                {report.candidate.metrics.retry_amplification.toFixed(2)}x
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Circuit Rejects</div>
              <div className="kpi-value">
                {report.candidate.metrics.circuit_open_count}
              </div>
              <div className="kpi-sub">
                dup risk: {report.baseline.metrics.duplicate_charge_risk_count} →{" "}
                {report.candidate.metrics.duplicate_charge_risk_count}
              </div>
            </div>
          </div>

          <div className="grid-2">
            <div className="panel">
              <div className="panel-header">
                <h3 className="panel-title">Latency Quantiles Comparison</h3>
              </div>
              <ResponsiveContainer width="100%" height={240}>
                <BarChart data={chartData}>
                  <CartesianGrid stroke="#243140" strokeDasharray="3 3" />
                  <XAxis dataKey="metric" stroke="#90a1b5" fontSize={12} />
                  <YAxis stroke="#90a1b5" fontSize={11} unit="ms" />
                  <Tooltip
                    contentStyle={{
                      background: "#111820",
                      border: "1px solid #324457",
                      fontSize: 12,
                    }}
                  />
                  <Legend />
                  <Bar dataKey="Baseline" fill="#f59e0b" />
                  <Bar dataKey="Candidate" fill="#14b8a6" />
                </BarChart>
              </ResponsiveContainer>
            </div>

            <div className="panel">
              <div className="panel-header">
                <h3 className="panel-title">Caveats & Tradeoffs</h3>
              </div>
              <ul className="caveat-list">
                {report.caveats.map((c, idx) => (
                  <li key={idx}>{c}</li>
                ))}
              </ul>
              <div style={{ marginTop: 14, display: "flex", gap: 8, flexWrap: "wrap" }}>
                <span className={`badge ${report.baseline_thresholds.passed ? "teal" : "red"}`}>
                  Baseline thresholds: {report.baseline_thresholds.passed ? "PASS" : "FAIL"}
                </span>
                <span className={`badge ${report.candidate_thresholds.passed ? "teal" : "red"}`}>
                  Candidate thresholds: {report.candidate_thresholds.passed ? "PASS" : "FAIL"}
                </span>
              </div>
            </div>
          </div>

          <div className="panel">
            <div className="panel-header">
              <h3 className="panel-title">Optional AI Evidence Summary (Gemini)</h3>
              <button
                className="btn btn-sm"
                type="button"
                onClick={loadInsight}
                disabled={insightLoading}
              >
                <Sparkles size={13} /> {insightLoading ? "Analyzing…" : "Analyze Candidate"}
              </button>
            </div>
            {!insight ? (
              <p style={{ color: "var(--text-muted)", margin: 0, fontSize: 12.5 }}>
                Optional only. Runs strictly when <code>GEMINI_API_KEY</code> is configured on the controller.
              </p>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                <div className={`banner ${insight.available ? "info" : "warn"}`}>
                  {insight.summary}
                </div>
                {insight.findings.map((f, i) => (
                  <div key={i} className="service-pill" style={{ padding: "8px 10px" }}>
                    <span>
                      <span className="badge amber" style={{ marginRight: 6 }}>hypothesis</span>
                      {f.claim}
                    </span>
                    <span className="badge">events: {f.event_ids.join(", ") || "none"}</span>
                  </div>
                ))}
                <div className="field-hint">{insight.caveat}</div>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
