import type {
  ComparisonReport,
  InsightResponse,
  RunDetailOut,
  RunEventOut,
  RunMode,
  RunSummaryOut,
  ScenarioConfig,
  ScenarioOut,
  SystemHealthResponse,
} from "./types";

const API_BASE = "";

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${url}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (typeof body.detail === "string") {
        detail = body.detail;
      } else if (Array.isArray(body.detail)) {
        detail = body.detail
          .map((d: { loc?: string[]; msg?: string }) =>
            `${(d.loc || []).slice(1).join(".")}: ${d.msg}`,
          )
          .join(" | ");
      }
    } catch {
      // keep HTTP status fallback
    }
    throw new Error(detail);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const api = {
  systemStatus: () => reqJson<SystemHealthResponse>("/api/system/status"),
  resetSystem: () =>
    reqJson<{ reset_confirmed: boolean }>("/api/system/reset", { method: "POST" }),

  listScenarios: () => reqJson<ScenarioOut[]>("/api/scenarios"),
  createScenario: (cfg: ScenarioConfig) =>
    reqJson<ScenarioOut>("/api/scenarios", {
      method: "POST",
      body: JSON.stringify(cfg),
    }),
  updateScenario: (id: string, cfg: ScenarioConfig) =>
    reqJson<ScenarioOut>(`/api/scenarios/${id}`, {
      method: "PUT",
      body: JSON.stringify(cfg),
    }),
  deleteScenario: (id: string) =>
    reqJson<void>(`/api/scenarios/${id}`, { method: "DELETE" }),

  listRuns: () => reqJson<RunSummaryOut[]>("/api/runs?limit=100"),
  getRun: (runId: string) => reqJson<RunDetailOut>(`/api/runs/${runId}`),
  getRunEvents: (runId: string, afterId = 0) =>
    reqJson<RunEventOut[]>(`/api/runs/${runId}/events?after_id=${afterId}&limit=1000`),
  startRun: (scenarioId: string, mode: RunMode) =>
    reqJson<RunDetailOut>("/api/runs", {
      method: "POST",
      body: JSON.stringify({ scenario_id: scenarioId, mode }),
    }),
  cancelRun: (runId: string) =>
    reqJson<RunDetailOut>(`/api/runs/${runId}/cancel`, { method: "POST" }),
  replayRun: (runId: string, mode: RunMode) =>
    reqJson<RunDetailOut>(`/api/runs/${runId}/replay`, {
      method: "POST",
      body: JSON.stringify({ mode }),
    }),
  compare: (baseline: string, candidate: string) =>
    reqJson<ComparisonReport>(
      `/api/compare?baseline=${encodeURIComponent(baseline)}&candidate=${encodeURIComponent(candidate)}`,
    ),
  getInsights: (runId: string) => reqJson<InsightResponse>(`/api/runs/${runId}/insights`),

  exportCompareUrl: (baseline: string, candidate: string, format: "json" | "md") =>
    `${API_BASE}/api/compare/export?baseline=${encodeURIComponent(baseline)}&candidate=${encodeURIComponent(candidate)}&format=${format}`,
  exportRunUrl: (runId: string, format: "json" | "md") =>
    `${API_BASE}/api/runs/${encodeURIComponent(runId)}/export?format=${format}`,
};
