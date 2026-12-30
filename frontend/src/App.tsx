import { useCallback, useEffect, useRef, useState } from "react";
import {
  Activity,
  FlaskConical,
  GitCompareArrows,
  History,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { api } from "./api";
import type {
  RunDetailOut,
  RunEventOut,
  RunMetrics,
  RunMode,
  RunSummaryOut,
  ScenarioConfig,
  ScenarioOut,
  SystemHealthResponse,
} from "./types";
import { ScenarioEditor } from "./components/ScenarioEditor";
import { LiveRunView } from "./components/LiveRunView";
import { CompareView } from "./components/CompareView";
import { RunHistory } from "./components/RunHistory";

type Tab = "scenarios" | "live" | "compare" | "history";

export default function App() {
  const [tab, setTab] = useState<Tab>("scenarios");
  const [health, setHealth] = useState<SystemHealthResponse | null>(null);
  const [offline, setOffline] = useState(false);
  const [scenarios, setScenarios] = useState<ScenarioOut[]>([]);
  const [runs, setRuns] = useState<RunSummaryOut[]>([]);
  const [selectedRun, setSelectedRun] = useState<RunDetailOut | null>(null);
  const [liveMetrics, setLiveMetrics] = useState<RunMetrics | null>(null);
  const [events, setEvents] = useState<RunEventOut[]>([]);
  const [streamMode, setStreamMode] = useState<"sse" | "polling" | "idle">("idle");
  const [baselineId, setBaselineId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [globalError, setGlobalError] = useState<string | null>(null);
  const pollTimer = useRef<number | null>(null);
  const eventSourceRef = useRef<EventSource | null>(null);

  const refreshAll = useCallback(async () => {
    try {
      const [h, sc, rs] = await Promise.all([
        api.systemStatus(),
        api.listScenarios(),
        api.listRuns(),
      ]);
      setHealth(h);
      setScenarios(sc);
      setRuns(rs);
      setOffline(false);
      setGlobalError(null);
      if (rs.length >= 2 && !baselineId && !candidateId) {
        const cand = rs[0];
        const base = rs.find((r) => r.id === cand.parent_run_id) || rs[1];
        setBaselineId(base.id);
        setCandidateId(cand.id);
      }
    } catch (err) {
      setOffline(true);
      setGlobalError(
        err instanceof Error
          ? `Controller unreachable (${err.message}). Start the local Breakweft stack to run experiments.`
          : "Controller unreachable.",
      );
    }
  }, [baselineId, candidateId]);

  useEffect(() => {
    refreshAll();
    const id = window.setInterval(refreshAll, 6000);
    return () => window.clearInterval(id);
  }, [refreshAll]);

  const stopStream = useCallback(() => {
    if (eventSourceRef.current) {
      eventSourceRef.current.close();
      eventSourceRef.current = null;
    }
    if (pollTimer.current !== null) {
      window.clearInterval(pollTimer.current);
      pollTimer.current = null;
    }
    setStreamMode("idle");
  }, []);

  const loadRunAndStream = useCallback(
    async (runId: string) => {
      stopStream();
      const [detail, existingEvents] = await Promise.all([
        api.getRun(runId),
        api.getRunEvents(runId),
      ]);
      setSelectedRun(detail);
      setLiveMetrics(detail.metrics);
      setEvents(existingEvents);

      if (detail.status === "completed" || detail.status === "cancelled" || detail.status === "failed") {
        setStreamMode("idle");
        return;
      }

      const startPollingFallback = () => {
        if (pollTimer.current !== null) return;
        setStreamMode("polling");
        pollTimer.current = window.setInterval(async () => {
          try {
            const [d, evs] = await Promise.all([
              api.getRun(runId),
              api.getRunEvents(runId),
            ]);
            setSelectedRun(d);
            setLiveMetrics(d.metrics);
            setEvents(evs);
            if (d.status === "completed" || d.status === "cancelled" || d.status === "failed") {
              stopStream();
              refreshAll();
            }
          } catch {
            // keep polling quietly until next tick
          }
        }, 800);
      };

      if (typeof EventSource === "undefined") {
        startPollingFallback();
        return;
      }

      const es = new EventSource(`/api/runs/${runId}/stream`);
      eventSourceRef.current = es;
      setStreamMode("sse");

      es.addEventListener("snapshot", (msg) => {
        try {
          const data = JSON.parse((msg as MessageEvent).data);
          if (data.metrics) setLiveMetrics(data.metrics);
        } catch {
          // ignore malformed event
        }
      });

      es.addEventListener("event", (msg) => {
        try {
          const data = JSON.parse((msg as MessageEvent).data);
          if (data.event) {
            setEvents((prev) => {
              if (prev.some((e) => e.seq === data.event.seq)) return prev;
              return [...prev, data.event as RunEventOut];
            });
          }
          if (data.metrics) setLiveMetrics(data.metrics);
        } catch {
          // ignore malformed event
        }
      });

      es.addEventListener("done", async (msg) => {
        try {
          const data = JSON.parse((msg as MessageEvent).data);
          if (data.metrics) setLiveMetrics(data.metrics);
        } catch {
          // ignore
        }
        stopStream();
        try {
          const [finalDetail, finalEvents] = await Promise.all([
            api.getRun(runId),
            api.getRunEvents(runId),
          ]);
          setSelectedRun(finalDetail);
          setLiveMetrics(finalDetail.metrics);
          setEvents(finalEvents);
        } catch {
          // ignore
        }
        refreshAll();
      });

      es.onerror = () => {
        es.close();
        eventSourceRef.current = null;
        startPollingFallback();
      };
    },
    [refreshAll, stopStream],
  );

  useEffect(() => () => stopStream(), [stopStream]);

  async function handleCreateScenario(cfg: ScenarioConfig) {
    const saved = await api.createScenario(cfg);
    await refreshAll();
    return saved;
  }

  async function handleUpdateScenario(id: string, cfg: ScenarioConfig) {
    const saved = await api.updateScenario(id, cfg);
    await refreshAll();
    return saved;
  }

  async function handleDeleteScenario(id: string) {
    await api.deleteScenario(id);
    await refreshAll();
  }

  async function handleLaunch(scenarioId: string, mode: RunMode) {
    const created = await api.startRun(scenarioId, mode);
    if (mode === "naive") setBaselineId(created.id);
    if (mode === "resilient") setCandidateId(created.id);
    setTab("live");
    await loadRunAndStream(created.id);
    refreshAll();
  }

  async function handleReplay(runId: string, mode: RunMode) {
    const replayed = await api.replayRun(runId, mode);
    setBaselineId(runId);
    setCandidateId(replayed.id);
    setTab("live");
    await loadRunAndStream(replayed.id);
    refreshAll();
  }

  async function handleCancel(runId: string) {
    stopStream();
    const cancelled = await api.cancelRun(runId);
    setSelectedRun(cancelled);
    setLiveMetrics(cancelled.metrics);
    try {
      const finalEvents = await api.getRunEvents(runId);
      setEvents(finalEvents);
    } catch {
      // keep currently observed events
    }
    refreshAll();
  }

  async function handleResetAll() {
    try {
      await api.resetSystem();
      await refreshAll();
    } catch (err) {
      setGlobalError(err instanceof Error ? err.message : "Reset failed");
    }
  }

  const pageTitles: Record<Tab, string> = {
    scenarios: "Scenario Editor & Launch",
    live: "Live Experiment Telemetry",
    compare: "Baseline vs Candidate Comparison",
    history: "Experiment History & Replays",
  };

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark">
            <ShieldCheck size={17} />
          </div>
          <div>
            <h1>Breakweft</h1>
            <span>failure lab v0.1.0</span>
          </div>
        </div>

        <nav className="nav" aria-label="Main navigation">
          <button
            type="button"
            className={`nav-btn ${tab === "scenarios" ? "active" : ""}`}
            onClick={() => setTab("scenarios")}
          >
            <FlaskConical size={16} /> Scenarios
          </button>
          <button
            type="button"
            className={`nav-btn ${tab === "live" ? "active" : ""}`}
            onClick={() => setTab("live")}
          >
            <Activity size={16} /> Live Run
          </button>
          <button
            type="button"
            className={`nav-btn ${tab === "compare" ? "active" : ""}`}
            onClick={() => setTab("compare")}
          >
            <GitCompareArrows size={16} /> Compare
          </button>
          <button
            type="button"
            className={`nav-btn ${tab === "history" ? "active" : ""}`}
            onClick={() => setTab("history")}
          >
            <History size={16} /> History
          </button>
        </nav>

        <div className="sidebar-footer">
          <div className="panel-title" style={{ fontSize: 10 }}>
            Sandbox Services
          </div>
          {health?.services ? (
            health.services.map((svc) => (
              <div key={svc.service} className="service-pill">
                <span>
                  <span className={`dot ${svc.status}`} />
                  {svc.service}
                </span>
                <span style={{ color: "var(--text-dim)" }}>
                  {svc.latency_ms !== null ? `${svc.latency_ms.toFixed(0)}ms` : svc.status}
                </span>
              </div>
            ))
          ) : (
            <div className="service-pill">
              <span>
                <span className="dot unreachable" />
                controller
              </span>
              <span style={{ color: "var(--text-dim)" }}>offline</span>
            </div>
          )}
          <button className="btn btn-sm" type="button" onClick={handleResetAll} disabled={offline}>
            <RefreshCw size={12} /> Reset Faults
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-title">
            <h2>{pageTitles[tab]}</h2>
            {health?.status === "healthy" ? (
              <span className="badge teal">sandbox healthy</span>
            ) : offline ? (
              <span className="badge red">offline</span>
            ) : (
              <span className="badge amber">degraded</span>
            )}
          </div>
          <div className="topbar-actions">
            {health?.active_run_id && (
              <button
                className="btn btn-sm btn-danger"
                type="button"
                onClick={() => handleCancel(health.active_run_id!)}
              >
                Stop Active Run
              </button>
            )}
            <button className="btn btn-sm" type="button" onClick={refreshAll}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        </header>

        <main className="content">
          {globalError && (
            <div className="banner error">
              <ShieldAlert size={16} />
              <span>{globalError}</span>
            </div>
          )}

          {tab === "scenarios" && (
            <ScenarioEditor
              scenarios={scenarios}
              activeRunId={health?.active_run_id ?? null}
              onCreate={handleCreateScenario}
              onUpdate={handleUpdateScenario}
              onDelete={handleDeleteScenario}
              onLaunch={handleLaunch}
            />
          )}

          {tab === "live" && (
            <LiveRunView
              run={selectedRun}
              liveMetrics={liveMetrics}
              events={events}
              streamMode={streamMode}
              onCancel={handleCancel}
              onReplay={handleReplay}
            />
          )}

          {tab === "compare" && (
            <CompareView
              runs={runs}
              baselineId={baselineId}
              candidateId={candidateId}
              onSelectBaseline={setBaselineId}
              onSelectCandidate={setCandidateId}
            />
          )}

          {tab === "history" && (
            <RunHistory
              runs={runs}
              onInspect={(id) => {
                setTab("live");
                loadRunAndStream(id);
              }}
              onReplay={handleReplay}
              onComparePair={(b, c) => {
                setBaselineId(b);
                setCandidateId(c);
                setTab("compare");
              }}
            />
          )}
        </main>
      </div>
    </div>
  );
}
