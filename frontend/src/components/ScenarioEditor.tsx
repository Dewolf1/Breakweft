import { useState, useEffect } from "react";
import { Play, Save, Trash2, Plus } from "lucide-react";
import type { ScenarioConfig, ScenarioOut, RunMode } from "../types";

interface ScenarioEditorProps {
  scenarios: ScenarioOut[];
  activeRunId: string | null;
  onCreate: (cfg: ScenarioConfig) => Promise<ScenarioOut>;
  onUpdate: (id: string, cfg: ScenarioConfig) => Promise<ScenarioOut>;
  onDelete: (id: string) => Promise<void>;
  onLaunch: (scenarioId: string, mode: RunMode) => Promise<void>;
}

const DEFAULT_CONFIG: ScenarioConfig = {
  name: "custom-payment-delay",
  description: "Bounded latency spike against payment simulator.",
  seed: 42,
  duration_s: 12,
  rps: 5,
  max_concurrency: 6,
  workload_mix: {
    create_order: 0.7,
    check_inventory: 0.2,
    get_order: 0.1,
  },
  fault: {
    dependency: "payment",
    fault_type: "delay",
    fault_pct: 80,
    start_offset_s: 2,
    end_offset_s: 8,
    delay_ms: 1400,
    retry_fault_pct: 20,
  },
  thresholds: {
    min_success_rate_pct: 80,
    max_p95_ms: 1500,
    max_retry_amplification: 2.0,
  },
};

export function ScenarioEditor({
  scenarios,
  activeRunId,
  onCreate,
  onUpdate,
  onDelete,
  onLaunch,
}: ScenarioEditorProps) {
  const [selectedId, setSelectedId] = useState<string | null>(scenarios[0]?.id ?? null);
  const [form, setForm] = useState<ScenarioConfig>(() =>
    scenarios[0] ? stripScenarioMeta(scenarios[0]) : DEFAULT_CONFIG,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!selectedId && scenarios.length > 0) {
      setSelectedId(scenarios[0].id);
      setForm(stripScenarioMeta(scenarios[0]));
    }
  }, [scenarios, selectedId]);

  function stripScenarioMeta(s: ScenarioOut): ScenarioConfig {
    return {
      name: s.name,
      description: s.description,
      seed: s.seed,
      duration_s: s.duration_s,
      rps: s.rps,
      max_concurrency: s.max_concurrency,
      workload_mix: { ...s.workload_mix },
      fault: { ...s.fault },
      thresholds: { ...s.thresholds },
    };
  }

  function selectScenario(s: ScenarioOut) {
    setSelectedId(s.id);
    setForm(stripScenarioMeta(s));
    setError(null);
    setNotice(null);
  }

  function startNew() {
    setSelectedId(null);
    setForm({ ...DEFAULT_CONFIG, name: `experiment-${Date.now().toString().slice(-4)}` });
    setError(null);
    setNotice(null);
  }

  async function handleSave() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const saved = selectedId
        ? await onUpdate(selectedId, form)
        : await onCreate(form);
      setSelectedId(saved.id);
      setNotice(`Saved scenario "${saved.name}" (seed ${saved.seed}).`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save scenario");
    } finally {
      setBusy(false);
    }
  }

  async function handleRun(mode: RunMode) {
    if (!selectedId) {
      setError("Save the scenario first before starting a run.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onLaunch(selectedId, mode);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start run");
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete() {
    if (!selectedId) return;
    setBusy(true);
    setError(null);
    try {
      await onDelete(selectedId);
      setSelectedId(null);
      setForm(DEFAULT_CONFIG);
      setNotice("Scenario deleted.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete scenario");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid-2" style={{ alignItems: "start" }}>
      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Stored Scenarios</h3>
          <button className="btn btn-sm" onClick={startNew} type="button">
            <Plus size={14} /> New
          </button>
        </div>

        {scenarios.length === 0 ? (
          <div className="empty-state">
            <h3>No scenarios stored yet</h3>
            <p>Create a bounded experiment configuration on the right to begin.</p>
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            {scenarios.map((s) => (
              <div
                key={s.id}
                role="button"
                tabIndex={0}
                className={`scenario-card ${selectedId === s.id ? "selected" : ""}`}
                onClick={() => selectScenario(s)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") selectScenario(s);
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <strong>{s.name}</strong>
                  <div style={{ display: "flex", gap: 4 }}>
                    {s.is_sample && <span className="badge blue">sample</span>}
                    <span className="badge">seed {s.seed}</span>
                  </div>
                </div>
                <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                  {s.description || "No description"}
                </div>
                <div
                  style={{
                    fontFamily: "var(--mono)",
                    fontSize: 11,
                    color: "var(--text-dim)",
                    marginTop: 6,
                  }}
                >
                  {s.fault.dependency} · {s.fault.fault_type}@{s.fault.fault_pct}% ({s.fault.start_offset_s}s–{s.fault.end_offset_s}s) · {s.rps} RPS × {s.duration_s}s
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="panel">
        <div className="panel-header">
          <h3 className="panel-title">
            {selectedId ? "Edit Scenario" : "Create Scenario"}
          </h3>
          <div style={{ display: "flex", gap: 6 }}>
            <button
              className="btn btn-sm"
              type="button"
              onClick={handleSave}
              disabled={busy}
            >
              <Save size={14} /> Save
            </button>
            {selectedId && (
              <button
                className="btn btn-sm btn-danger"
                type="button"
                onClick={handleDelete}
                disabled={busy}
                aria-label="Delete scenario"
              >
                <Trash2 size={14} />
              </button>
            )}
          </div>
        </div>

        {error && <div className="banner error" style={{ marginBottom: 12 }}>{error}</div>}
        {notice && <div className="banner success" style={{ marginBottom: 12 }}>{notice}</div>}

        <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
          <div className="grid-2">
            <div className="field">
              <label htmlFor="sc-name">Scenario Name</label>
              <input
                id="sc-name"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div className="field">
              <label htmlFor="sc-seed">Deterministic Seed</label>
              <input
                id="sc-seed"
                type="number"
                min={0}
                value={form.seed}
                onChange={(e) => setForm({ ...form, seed: Number(e.target.value) })}
              />
            </div>
          </div>

          <div className="field">
            <label htmlFor="sc-desc">Description</label>
            <input
              id="sc-desc"
              value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })}
            />
          </div>

          <div className="grid-3">
            <div className="field">
              <label htmlFor="sc-duration">Duration (s, 1–120)</label>
              <input
                id="sc-duration"
                type="number"
                min={1}
                max={120}
                value={form.duration_s}
                onChange={(e) => setForm({ ...form, duration_s: Number(e.target.value) })}
              />
            </div>
            <div className="field">
              <label htmlFor="sc-rps">Rate (RPS, 1–50)</label>
              <input
                id="sc-rps"
                type="number"
                min={1}
                max={50}
                value={form.rps}
                onChange={(e) => setForm({ ...form, rps: Number(e.target.value) })}
              />
            </div>
            <div className="field">
              <label htmlFor="sc-conc">Concurrency (1–32)</label>
              <input
                id="sc-conc"
                type="number"
                min={1}
                max={32}
                value={form.max_concurrency}
                onChange={(e) => setForm({ ...form, max_concurrency: Number(e.target.value) })}
              />
            </div>
          </div>

          <div className="panel" style={{ background: "var(--bg-panel)", padding: 12 }}>
            <div className="panel-title" style={{ marginBottom: 10 }}>Fault Injection Window</div>
            <div className="grid-3">
              <div className="field">
                <label htmlFor="fault-dep">Dependency</label>
                <select
                  id="fault-dep"
                  value={form.fault.dependency}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      fault: {
                        ...form.fault,
                        dependency: e.target.value as ScenarioConfig["fault"]["dependency"],
                      },
                    })
                  }
                >
                  <option value="payment">payment</option>
                  <option value="inventory">inventory</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="fault-type">Fault Type</label>
                <select
                  id="fault-type"
                  value={form.fault.fault_type}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      fault: {
                        ...form.fault,
                        fault_type: e.target.value as ScenarioConfig["fault"]["fault_type"],
                      },
                    })
                  }
                >
                  <option value="delay">delay</option>
                  <option value="error_5xx">error_5xx</option>
                  <option value="unavailable">unavailable</option>
                  <option value="none">none</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="fault-pct">Fault % (0–100)</label>
                <input
                  id="fault-pct"
                  type="number"
                  min={0}
                  max={100}
                  value={form.fault.fault_pct}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      fault: { ...form.fault, fault_pct: Number(e.target.value) },
                    })
                  }
                />
              </div>
            </div>

            <div className="grid-3" style={{ marginTop: 10 }}>
              <div className="field">
                <label htmlFor="fault-start">Start (s)</label>
                <input
                  id="fault-start"
                  type="number"
                  min={0}
                  step={0.5}
                  value={form.fault.start_offset_s}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      fault: { ...form.fault, start_offset_s: Number(e.target.value) },
                    })
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="fault-end">End (s)</label>
                <input
                  id="fault-end"
                  type="number"
                  min={0}
                  step={0.5}
                  value={form.fault.end_offset_s}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      fault: { ...form.fault, end_offset_s: Number(e.target.value) },
                    })
                  }
                />
              </div>
              <div className="field">
                <label htmlFor="fault-delay">Delay (ms, 0–5000)</label>
                <input
                  id="fault-delay"
                  type="number"
                  min={0}
                  max={5000}
                  value={form.fault.delay_ms}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      fault: { ...form.fault, delay_ms: Number(e.target.value) },
                    })
                  }
                />
              </div>
            </div>
            <div className="field" style={{ marginTop: 10 }}>
              <label htmlFor="fault-retry">Retry Fault % (0–100)</label>
              <input
                id="fault-retry"
                type="number"
                min={0}
                max={100}
                value={form.fault.retry_fault_pct}
                onChange={(e) =>
                  setForm({
                    ...form,
                    fault: { ...form.fault, retry_fault_pct: Number(e.target.value) },
                  })
                }
              />
              <span className="field-hint">
                Probability that a retry attempt inside the window also receives the fault.
              </span>
            </div>
          </div>

          <div className="grid-3">
            <div className="field">
              <label htmlFor="mix-order">create_order weight</label>
              <input
                id="mix-order"
                type="number"
                min={0}
                max={1}
                step={0.1}
                value={form.workload_mix.create_order}
                onChange={(e) =>
                  setForm({
                    ...form,
                    workload_mix: { ...form.workload_mix, create_order: Number(e.target.value) },
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="mix-inv">check_inventory weight</label>
              <input
                id="mix-inv"
                type="number"
                min={0}
                max={1}
                step={0.1}
                value={form.workload_mix.check_inventory}
                onChange={(e) =>
                  setForm({
                    ...form,
                    workload_mix: { ...form.workload_mix, check_inventory: Number(e.target.value) },
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="mix-get">get_order weight</label>
              <input
                id="mix-get"
                type="number"
                min={0}
                max={1}
                step={0.1}
                value={form.workload_mix.get_order}
                onChange={(e) =>
                  setForm({
                    ...form,
                    workload_mix: { ...form.workload_mix, get_order: Number(e.target.value) },
                  })
                }
              />
            </div>
          </div>

          <div className="grid-3">
            <div className="field">
              <label htmlFor="th-sr">Min Success %</label>
              <input
                id="th-sr"
                type="number"
                min={0}
                max={100}
                value={form.thresholds.min_success_rate_pct}
                onChange={(e) =>
                  setForm({
                    ...form,
                    thresholds: { ...form.thresholds, min_success_rate_pct: Number(e.target.value) },
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="th-p95">Max p95 (ms)</label>
              <input
                id="th-p95"
                type="number"
                min={1}
                value={form.thresholds.max_p95_ms}
                onChange={(e) =>
                  setForm({
                    ...form,
                    thresholds: { ...form.thresholds, max_p95_ms: Number(e.target.value) },
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="th-retry">Max Retry Amp (x)</label>
              <input
                id="th-retry"
                type="number"
                min={1}
                step={0.1}
                value={form.thresholds.max_retry_amplification}
                onChange={(e) =>
                  setForm({
                    ...form,
                    thresholds: {
                      ...form.thresholds,
                      max_retry_amplification: Number(e.target.value),
                    },
                  })
                }
              />
            </div>
          </div>

          <div style={{ display: "flex", gap: 10, paddingTop: 6, flexWrap: "wrap" }}>
            <button
              className="btn btn-amber"
              type="button"
              disabled={busy || !selectedId || Boolean(activeRunId)}
              onClick={() => handleRun("naive")}
            >
              <Play size={14} /> Run Naive Baseline
            </button>
            <button
              className="btn btn-primary"
              type="button"
              disabled={busy || !selectedId || Boolean(activeRunId)}
              onClick={() => handleRun("resilient")}
            >
              <Play size={14} /> Run Resilient Candidate
            </button>
          </div>
          {activeRunId && (
            <div className="field-hint">
              Single-flight runner active (`{activeRunId.slice(0, 8)}`). Stop or wait for completion before launching another run.
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
