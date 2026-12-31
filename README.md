# Breakweft

**Deterministic failure testing for backend systems.**

[![CI](https://github.com/Dewolf1/Breakweft/actions/workflows/ci.yml/badge.svg)](https://github.com/Dewolf1/Breakweft/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

[Quick start](#quick-start-docker-compose) · [Demo measurements](#demonstrated-measurements) · [Architecture](docs/architecture.md) · [Contributing](CONTRIBUTING.md)

Breakweft is a local-first resilience lab that runs reproducible, seeded fault-injection experiments against a bundled, isolated demo microservice system (`order-api` → `inventory`, `payment`). Measure what happens when dependencies slow down, return synthetic 5xx errors, or become unavailable — then replay the exact same planned fault sequence in `resilient` mode and export evidence-backed before/after comparisons.

## Screenshots

Captured from the live Docker Compose stack using Playwright (synthetic, non-personal data only):

### Scenario Editor & Launch
![Breakweft Scenario Editor](docs/screenshots/scenario-editor.png)

### Live Experiment Telemetry (SSE)
![Breakweft Live Metrics](docs/screenshots/live-metrics.png)

### Baseline vs Candidate Comparison
![Breakweft Comparison View](docs/screenshots/comparison-view.png)

### Experiment History & Replays
![Breakweft Run History](docs/screenshots/run-history.png)

## Demonstrated Measurements

Repeated runs of `demo-payment-delay` (`seed=42`, `6s`, `5 RPS`, `max_concurrency=6`, `payment` delay `900ms` at `80%` primary / `0%` retry fault, window `1s–4s`) against the isolated Docker Compose stack:

| Run Pair | Plan Hash | Naive p95 | Resilient Replay p95 | Success Rate | Retry Amplification | Fault Reset |
|---|---|---:|---:|---:|---:|---|
| Pair 1 | `f98ef97e8e` | `916 ms` | `671 ms` | `100.0% → 100.0%` | `1.00x → 1.40x` | confirmed |
| Pair 2 | `f98ef97e8e` | `914 ms` | `670 ms` | `100.0% → 100.0%` | `1.00x → 1.40x` | confirmed |
| Pair 3 | `f98ef97e8e` | `915 ms` | `671 ms` | `100.0% → 100.0%` | `1.00x → 1.40x` | confirmed |

Every pair shared the exact canonical SHA-256 `plan_hash` (`f98ef97e8eac`). Resilient mode reduced p95 latency by ~244 ms via its bounded 600 ms timeout and retry, while transparently surfacing the **+0.400x retry amplification tradeoff** in the comparison caveats.

## Why Breakweft?

- **Deterministic & replayable:** Every experiment stores its `seed`, full config snapshot, per-request fault decisions, and canonical SHA-256 `plan_hash`. Replay a stored baseline as a resilient candidate without mutating the original.
- **Honest evidence:** Actual wall-clock latency is recorded separately from planned decisions. Exported JSON (`schema_version: "1.0"`) and Markdown reports surface caveats when retry amplification rises, latency worsens, or success rates drop.
- **Local-first & safe by design:** Runs strictly against bundled demo services on an internal-only Docker network (`breakweft-internal`). No arbitrary URLs, no privileged containers, no host networking, no Docker socket mounting, and no cloud API keys required.

## Quick Start (Docker Compose)

Prerequisites: Docker 24+ and Docker Compose v2+.

```bash
git clone https://github.com/Dewolf1/Breakweft.git
cd Breakweft
cp .env.example .env
docker compose up --build
```

Open:
- **Console UI:** `http://127.0.0.1:5173`
- **Controller API & OpenAPI docs:** `http://127.0.0.1:8000/docs`

Demo services (`order-api`, `inventory`, `payment`) run on an internal-only Docker network and are never published to the host.

## Quick Start (Local Without Docker)

Prerequisites: Python 3.12+ (or `uv`) and Node 22+.

```bash
# 1. Install backend & run checks
cd backend
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/bin/pytest -v
cd ..

# 2. Launch all 4 Python services locally
bash scripts/run_local.sh

# 3. In a second terminal, launch the dashboard
npm --prefix frontend ci
npm --prefix frontend run dev
```

## CLI Usage (Developer & CI)

Sample scenarios live in [`scenarios/`](scenarios/):
- `scenarios/payment-timeout-spike.yaml`
- `scenarios/inventory-5xx-burst.yaml`
- `scenarios/payment-outage-recovery.yaml`

```bash
# Validate scenario bounds offline
backend/.venv/bin/breakweft validate scenarios/payment-timeout-spike.yaml

# Emit a single JSON object for CI
backend/.venv/bin/breakweft validate scenarios/payment-timeout-spike.yaml --json

# Run naive baseline and resilient candidate against local controller
backend/.venv/bin/breakweft run scenarios/payment-timeout-spike.yaml --mode naive -o baseline.json
backend/.venv/bin/breakweft run scenarios/payment-timeout-spike.yaml --mode resilient -o candidate.json

# Compare two stored runs (exits with code 2 on reliability threshold breach)
backend/.venv/bin/breakweft compare <baseline-run-id> <candidate-run-id> --format md -o report.md
```

`validate --json` writes one object to stdout. On success (exit 0),
`{"valid": true, "scenario": {...}}` contains the validated configuration including defaults.
For unreadable files, malformed YAML or invalid scenario bounds (exit 1), the shape is
`{"valid": false, "error": "…"}`. Treat the error string as a human-readable diagnostic.

## Verification Suite

```bash
# Backend lint, format check, typecheck, and unit/integration tests
(cd backend && .venv/bin/ruff check src tests && .venv/bin/ruff format --check src tests && .venv/bin/mypy src/breakweft && .venv/bin/pytest -v)

# Frontend typecheck & production build
npm --prefix frontend run typecheck && npm --prefix frontend run build

# Playwright end-to-end tests (requires running Compose stack)
frontend/node_modules/.bin/playwright install chromium   # one-time user-cache install
(cd frontend && ./node_modules/.bin/playwright test)

# Full Docker Compose smoke test (starts, verifies health + paired run + reset, stops)
bash scripts/smoke_test.sh
```

## Architecture

See [`docs/architecture.md`](docs/architecture.md) for the Mermaid system diagram, explicit `naive` vs `resilient` policy matrix, reproducibility guarantees, and safety model.

## Optional Gemini Insight Layer

The core deterministic lab works completely offline with zero credentials. To optionally generate hypothesis-labeled summaries citing real `event_id`s:

```bash
pip install -e "./backend[gemini]"
export GEMINI_API_KEY="your-key"
export BREAKWEFT_GEMINI_MODEL="gemini-helium"
```

When `GEMINI_API_KEY` is unset, `/api/runs/{id}/insights` cleanly returns `available: false`.

## Known Limitations

- **Single-replica local state:** SQLite, the single-flight runner lock, SSE pub/sub hub, and demo circuit-breaker/idempotency stores are process-local — designed for a local single-user lab, not production clusters.
- **Wall-clock jitter:** Planned fault decisions (`plan_hash`) are identical across replays, but actual latency varies slightly with OS and container scheduling (1–2 ms variance observed above).
- **Frontend bundle size:** Vite reports a >500 kB chunk warning due to Recharts; lazy-splitting views is a future enhancement.
- **Optional AI layer:** Tested offline when `GEMINI_API_KEY` is unset; live Gemini insight generation is unverified without credentials.

## Contributing

Contributions are welcome. Start with a [good first issue](https://github.com/Dewolf1/Breakweft/issues?q=is%3Aissue+is%3Aopen+label%3A%22good+first+issue%22), or browse [enhancements](https://github.com/Dewolf1/Breakweft/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement). Keep experiments confined to the bundled local sandbox, add tests for behavioral changes, and include real verification results in pull requests. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and safety boundaries.

## License

MIT — see [`LICENSE`](LICENSE).
