# Contributing to Breakweft

Thank you for helping improve Breakweft!

## Safety Boundaries (Non-Negotiable)
- Breakweft runs strictly against its bundled, isolated demo microservice system.
- Do **not** add arbitrary user-supplied target URLs, network scanning, firewall modification, privileged containers, host networking, or Docker socket mounting.
- Keep core functionality runnable offline without API keys.
- Never fabricate metrics, benchmark numbers, or production-readiness claims.

## Local Development Setup

### Backend (Python 3.12+)
```bash
cd backend
uv venv --python 3.12
uv pip install -e ".[dev]"
.venv/bin/ruff check src tests
.venv/bin/mypy src/breakweft
.venv/bin/pytest -v
```

### Frontend (Node 22+)
```bash
cd frontend
npm install
npm run typecheck
npm run build
```

## Submitting Changes
1. Keep changes focused and add deterministic unit/integration tests for any new behavior.
2. Run lint, typecheck, and test suites before opening a PR.
3. Include real command output in your PR description when reporting measured results.
