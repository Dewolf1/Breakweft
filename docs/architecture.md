# Breakweft Architecture

Breakweft is a **local-first, deterministic failure-testing lab** for backend developers. It executes reproducible fault-injection experiments against a bundled, isolated demo microservice system so teams can measure failure impact and compare `naive` vs `resilient` behavior with verifiable evidence.

## System Diagram

```mermaid
flowchart LR
    UI["React + Vite Console\n(127.0.0.1:5173)"] -->|"REST + SSE\n(poll fallback)"| CTRL["Controller API\nFastAPI + SQLite\n(127.0.0.1:8000)"]
    CLI["Breakweft CLI\n(Typer)"] -->|"REST"| CTRL

    subgraph Internal ["Isolated Docker Network (breakweft-internal)"]
        CTRL -->|"Fault session control\n+ auto-reset TTL"| INV["Inventory Service\n(synthetic SKUs)"]
        CTRL -->|"Fault session control\n+ auto-reset TTL"| PAY["Payment Simulator\n(mock + idempotency)"]
        CTRL -->|"Bounded async workload\n(mode: naive | resilient)"| ORD["Order API"]
        ORD -->|"HTTP"| INV
        ORD -->|"HTTP"| PAY
    end

    CTRL --> DB[("SQLite\nscenarios, runs, events")]
```

## Components

| Component | Responsibility | Safety Boundary |
|---|---|---|
| **Controller (`breakweft.api.app`)** | Validates scenarios, persists state in SQLite, runs the single bounded async runner, broadcasts SSE events, computes exact metrics, exports reports. | Only talks to configured internal service URLs (`ORDER_API_URL`, `INVENTORY_URL`, `PAYMENT_URL`). Zero user-supplied URLs. |
| **Scheduler (`breakweft.scheduler`)** | Uses `random.Random(seed)` to produce a deterministic `PlannedRequest[]` schedule and canonical `plan_hash` (SHA-256). | Bounded duration (1–120s), rate (1–50 RPS), concurrency (1–32), total requests (≤ 2000). |
| **Runner (`breakweft.runner`)** | Executes one run at a time with explicit lifecycle: `queued → running → completed \| cancelled \| failed`. Guarantees fault reset in a `finally` block. | Single-flight execution, request timeouts, graceful cancellation, automatic cleanup. |
| **Order API (`breakweft.demo.order_api`)** | Calls Inventory and Payment in either `naive` or `resilient` mode. | Synthetic non-personal fixtures only; mock payments only. |
| **Inventory & Payment (`breakweft.demo.*`)** | Explicit, instrumented fault-injection controls (`delay`, `error_5xx`, `unavailable`) gated by an active run session with TTL auto-reset. | Rejects out-of-bound fault parameters; never mutates host OS or network. |
| **Dashboard (`frontend/`)** | Dark, restrained engineering console with live SSE stream (polling fallback), Recharts timelines, baseline/candidate comparison, and report export. | Zero mock metrics; shows honest empty/offline states when backend is unreachable. |
| **CLI (`breakweft.cli`)** | `validate`, `run`, `compare` commands with CI-friendly exit codes on reliability threshold breach. | Communicates only with configured controller URL. |
| **Optional Gemini Layer (`breakweft.insights`)** | Summarizes observed failures and proposes hypotheses citing real `event_id`s. | Disabled unless `GEMINI_API_KEY` is explicitly set; core lab needs zero cloud credentials. |

## Explicit Demo Modes

| Mechanism | `naive` | `resilient` |
|---|---|---|
| Downstream timeout | Long safety cap (5000 ms) | Bounded timeout (default 600 ms) |
| Retry policy | Immediate retry on error (no backoff, capped safely at 2) — optional or disabled per config | Bounded retry (max 2) with seeded exponential backoff + jitter |
| Circuit breaker | Disabled | Enabled (failure threshold 5, recovery timeout 4 s, half-open probe) |
| Idempotency key | Disabled (retried payments flagged as `duplicate_charge_risk`) | Enabled (`X-Breakweft-Idempotency-Key` deduplicated in payment store) |

## Reproducibility & Honest Caveats

- **What is deterministic:** Request sequence, workload operations, SKU/amount fixtures, planned fault decisions (`seq → fault`), retry jitter seeds, and canonical `plan_hash`.
- **What is NOT identical:** Wall-clock latency, OS thread scheduling, loopback/bridge network jitter, and exact concurrency interleaving. Breakweft records actual wall-clock measurements separately from planned decisions and includes caveats in every exported report.

## Security & Safety Guarantees

- No privileged containers, no host networking, no Docker socket mounts, no firewall edits.
- All published Compose ports bind strictly to `127.0.0.1`.
- Fault injection happens exclusively inside Breakweft's demo services via validated session endpoints that automatically expire and reset.
- No secrets committed to Git. `.env.example` documents safe local defaults.
