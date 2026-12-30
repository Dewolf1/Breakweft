## Summary
Describe what changed and why.

## Verification
- [ ] `cd backend && ruff check src tests && mypy src/breakweft && pytest`
- [ ] `cd frontend && npm run typecheck && npm run build`
- [ ] `docker compose config --quiet` (and smoke test if services changed)

## Safety Checklist
- [ ] No arbitrary external URLs or network attack primitives added
- [ ] No secrets committed
- [ ] No privileged containers, host networking, or Docker socket mounts added
