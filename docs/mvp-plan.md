# Breakweft MVP Plan

## Milestones

1. **Architecture & Scaffold**
   - Architecture doc, MVP plan, MIT license, `.gitignore`, `.env.example`.
   - Shared Pydantic v2 schemas, strict config/allowlist, Docker Compose topology, health endpoints.
   - Sample YAML scenarios (`payment-timeout-spike`, `inventory-5xx-burst`, `payment-outage-recovery`).

2. **Demo System, Fault Controls & Deterministic Core**
   - `inventory`, `payment`, and `order_api` FastAPI services with explicit `naive` and `resilient` modes.
   - TTL-guarded fault session controls (`/__faults/session`, `/__faults/reset`, `/__faults/status`).
   - Deterministic seeded scheduler with canonical `plan_hash`.
   - Single bounded runner with explicit lifecycle (`queued → running → completed | cancelled | failed`) and guaranteed cleanup/reset.

3. **Metrics, Replay, Comparison, Export & CLI**
   - Exact linear-interpolation quantiles (`p50`, `p95`, `p99`), retry amplification, recovery time, duplicate-charge-risk counters.
   - Replay without modifying original scenario/run; verify `plan_hash` equality on comparisons.
   - Versioned JSON (`schema_version: "1.0"`) and concise Markdown report exporter with honest caveats.
   - Typer CLI (`validate`, `run`, `compare`) with nonzero exit on threshold breach.
   - Optional Gemini insight layer (strictly opt-in, evidence-cited hypotheses).
   - Comprehensive pytest suite covering schemas, scheduler, metrics, resilience, full ASGI integration, reports, and CLI.

4. **React Dashboard & E2E Verification**
   - Dark engineering console (teal healthy, amber/red degraded) built on real API contracts.
   - Scenario editor, live run view (SSE + polling fallback + Stop button + Recharts), baseline vs candidate comparison, run history & replay, offline/empty states.
   - Playwright E2E tests covering scenario creation, run start, live updates, cancellation, and comparison.

5. **CI, Docs & Smoke Verification**
   - GitHub Actions CI workflow (ruff, mypy, pytest, frontend typecheck/build, compose config validation).
   - `scripts/smoke_test.sh` for end-to-end Compose verification.
   - `CONTRIBUTING.md`, issue templates, PR template, updated `README.md`.
   - Final verification run recording exact commands, test results, real measured outputs, known limitations, and good-first-issue enhancements.
