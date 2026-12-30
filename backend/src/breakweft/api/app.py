"""FastAPI controller application for Breakweft."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import yaml
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from breakweft import __version__
from breakweft.api.sse import SSEHub, format_sse
from breakweft.config import Settings
from breakweft.db.models import RunEventModel, RunModel, ScenarioModel
from breakweft.db.session import make_engine, make_session_factory
from breakweft.insights import generate_run_insights
from breakweft.metrics import build_comparison
from breakweft.reports import comparison_to_json, comparison_to_markdown, run_to_markdown
from breakweft.runner import ExperimentRunner, RunAlreadyActiveError
from breakweft.scheduler import generate_plan
from breakweft.schemas import (
    ComparisonReport,
    InsightResponse,
    ReplayRequest,
    ResiliencePolicy,
    RunCreate,
    RunDetailOut,
    RunEventOut,
    RunMetrics,
    RunSummaryOut,
    ScenarioConfig,
    ScenarioCreate,
    ScenarioOut,
    ServiceHealth,
    SystemHealthResponse,
)


def _scenario_to_out(row: ScenarioModel) -> ScenarioOut:
    cfg = ScenarioConfig.model_validate(json.loads(row.config_json))
    return ScenarioOut(
        id=row.id,
        is_sample=row.is_sample,
        created_at=row.created_at,
        updated_at=row.updated_at,
        **cfg.model_dump(),
    )


def _run_to_summary(row: RunModel) -> RunSummaryOut:
    metrics = RunMetrics.model_validate(json.loads(row.metrics_json))
    return RunSummaryOut(
        id=row.id,
        scenario_id=row.scenario_id,
        scenario_name=row.scenario_name,
        parent_run_id=row.parent_run_id,
        mode=row.mode,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        plan_hash=row.plan_hash,
        fault_reset_confirmed=row.fault_reset_confirmed,
        error_message=row.error_message,
        metrics=metrics,
        started_at=row.started_at,
        finished_at=row.finished_at,
        created_at=row.created_at,
    )


def _run_to_detail(row: RunModel, events_count: int) -> RunDetailOut:
    summary = _run_to_summary(row)
    cfg = ScenarioConfig.model_validate(json.loads(row.config_snapshot_json))
    policy = ResiliencePolicy.model_validate(json.loads(row.resilience_policy_json))
    return RunDetailOut(
        **summary.model_dump(),
        config_snapshot=cfg,
        resilience_policy=policy,
        events_count=events_count,
    )


def _event_to_out(row: RunEventModel) -> RunEventOut:
    return RunEventOut(
        id=row.id,
        run_id=row.run_id,
        seq=row.seq,
        operation=row.operation,  # type: ignore[arg-type]
        dependency=row.dependency,  # type: ignore[arg-type]
        scheduled_offset_ms=row.scheduled_offset_ms,
        actual_elapsed_ms=row.actual_elapsed_ms,
        latency_ms=row.latency_ms,
        status_code=row.status_code,
        outcome=row.outcome,  # type: ignore[arg-type]
        attempts=row.attempts,
        planned_fault=row.planned_fault,  # type: ignore[arg-type]
        applied_fault=row.applied_fault,  # type: ignore[arg-type]
        circuit_state=row.circuit_state,  # type: ignore[arg-type]
        idempotent_replay=row.idempotent_replay,
        duplicate_charge_risk=row.duplicate_charge_risk,
        retry_backoff_ms=row.retry_backoff_ms,
        error_detail=row.error_detail,
        recorded_at=row.recorded_at,
    )


def _seed_sample_scenarios(db: Session, scenarios_dir: Path) -> None:
    if not scenarios_dir.exists():
        return
    existing_names = set(db.scalars(select(ScenarioModel.name)))
    for path in sorted(scenarios_dir.glob("*.yaml")):
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
            cfg = ScenarioConfig.model_validate(raw)
        except Exception:
            continue
        if cfg.name in existing_names:
            continue
        db.add(
            ScenarioModel(
                id=str(uuid.uuid4()),
                name=cfg.name,
                description=cfg.description,
                seed=cfg.seed,
                config_json=cfg.model_dump_json(),
                is_sample=True,
            )
        )
    db.commit()


def create_app(
    settings: Settings | None = None,
    client_factory: Callable[[], httpx.AsyncClient] | None = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    engine = make_engine(cfg.db_url)
    session_factory = make_session_factory(engine)
    sse_hub = SSEHub()
    runner = ExperimentRunner(cfg, session_factory, sse_hub, client_factory=client_factory)

    with session_factory() as db:
        _seed_sample_scenarios(db, cfg.scenarios_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
        yield
        active_id = runner.active_run_id
        if active_id:
            await runner.cancel_run(active_id)
        await runner.reset_all_demo_controls()
        engine.dispose()

    app = FastAPI(
        title="Breakweft Controller API",
        version=__version__,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.session_factory = session_factory
    app.state.runner = runner
    app.state.sse_hub = sse_hub

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    def _get_run_detail_or_404(db: Session, run_id: str) -> RunDetailOut:
        row = db.get(RunModel, run_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"Run {run_id!r} not found")
        count = (
            db.scalar(select(func.count(RunEventModel.id)).where(RunEventModel.run_id == run_id))
            or 0
        )
        return _run_to_detail(row, int(count))

    @app.get("/api/health", response_model=SystemHealthResponse)
    async def health() -> SystemHealthResponse:
        return SystemHealthResponse(
            status="healthy",
            version=__version__,
            active_run_id=runner.active_run_id,
            gemini_enabled=bool(cfg.gemini_api_key),
            services=[
                ServiceHealth(service="controller", status="healthy", latency_ms=0.0),
            ],
        )

    @app.get("/api/system/status", response_model=SystemHealthResponse)
    async def system_status() -> SystemHealthResponse:
        checks = [
            ("order-api", f"{cfg.order_api_url}/health"),
            ("inventory", f"{cfg.inventory_url}/health"),
            ("payment", f"{cfg.payment_url}/health"),
        ]
        services = [ServiceHealth(service="controller", status="healthy", latency_ms=0.0)]
        overall_healthy = True

        async with client_factory() if client_factory else httpx.AsyncClient() as client:
            for name, url in checks:
                t0 = asyncio.get_running_loop().time()
                try:
                    resp = await client.get(url, timeout=2.0)
                    lat = round((asyncio.get_running_loop().time() - t0) * 1000.0, 2)
                    if resp.status_code == 200:
                        services.append(
                            ServiceHealth(service=name, status="healthy", latency_ms=lat)
                        )
                    else:
                        overall_healthy = False
                        services.append(
                            ServiceHealth(
                                service=name,
                                status="degraded",
                                latency_ms=lat,
                                detail=f"HTTP {resp.status_code}",
                            )
                        )
                except Exception as exc:
                    overall_healthy = False
                    services.append(
                        ServiceHealth(service=name, status="unreachable", detail=str(exc)[:120])
                    )

        return SystemHealthResponse(
            status="healthy" if overall_healthy else "degraded",
            version=__version__,
            active_run_id=runner.active_run_id,
            gemini_enabled=bool(cfg.gemini_api_key),
            services=services,
        )

    @app.post("/api/system/reset")
    async def reset_system() -> dict[str, object]:
        ok = await runner.reset_all_demo_controls()
        return {"reset_confirmed": ok}

    # --- Scenarios ---

    @app.get("/api/scenarios", response_model=list[ScenarioOut])
    def list_scenarios() -> list[ScenarioOut]:
        with session_factory() as db:
            rows = list(db.scalars(select(ScenarioModel).order_by(ScenarioModel.updated_at.desc())))
            return [_scenario_to_out(r) for r in rows]

    @app.post("/api/scenarios", response_model=ScenarioOut, status_code=201)
    def create_scenario(payload: ScenarioCreate) -> ScenarioOut:
        row = ScenarioModel(
            id=str(uuid.uuid4()),
            name=payload.name,
            description=payload.description,
            seed=payload.seed,
            config_json=payload.model_dump_json(),
            is_sample=False,
        )
        with session_factory() as db:
            db.add(row)
            db.commit()
            db.refresh(row)
            return _scenario_to_out(row)

    @app.get("/api/scenarios/{scenario_id}", response_model=ScenarioOut)
    def get_scenario(scenario_id: str) -> ScenarioOut:
        with session_factory() as db:
            row = db.get(ScenarioModel, scenario_id)
            if row is None:
                raise HTTPException(status_code=404, detail="Scenario not found")
            return _scenario_to_out(row)

    @app.put("/api/scenarios/{scenario_id}", response_model=ScenarioOut)
    def update_scenario(scenario_id: str, payload: ScenarioCreate) -> ScenarioOut:
        with session_factory() as db:
            row = db.get(ScenarioModel, scenario_id)
            if row is None:
                raise HTTPException(status_code=404, detail="Scenario not found")
            row.name = payload.name
            row.description = payload.description
            row.seed = payload.seed
            row.config_json = payload.model_dump_json()
            db.commit()
            db.refresh(row)
            return _scenario_to_out(row)

    @app.delete("/api/scenarios/{scenario_id}", status_code=204)
    def delete_scenario(scenario_id: str) -> None:
        with session_factory() as db:
            row = db.get(ScenarioModel, scenario_id)
            if row is None:
                raise HTTPException(status_code=404, detail="Scenario not found")
            db.delete(row)
            db.commit()

    # --- Runs ---

    @app.get("/api/runs", response_model=list[RunSummaryOut])
    def list_runs(limit: int = Query(default=50, ge=1, le=200)) -> list[RunSummaryOut]:
        with session_factory() as db:
            rows = list(
                db.scalars(select(RunModel).order_by(RunModel.created_at.desc()).limit(limit))
            )
            return [_run_to_summary(r) for r in rows]

    @app.post("/api/runs", response_model=RunDetailOut, status_code=202)
    async def start_run(payload: RunCreate) -> RunDetailOut:
        with session_factory() as db:
            scenario = db.get(ScenarioModel, payload.scenario_id)
            if scenario is None:
                raise HTTPException(status_code=404, detail="Scenario not found")
            sc_cfg = ScenarioConfig.model_validate(json.loads(scenario.config_json))
            plan, plan_hash = generate_plan(sc_cfg)
            policy = payload.resilience_override or ResiliencePolicy.for_mode(payload.mode)

            if runner.active_run_id is not None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Run {runner.active_run_id} is currently active. "
                        "Stop it before starting a new run."
                    ),
                )

            run_row = RunModel(
                id=str(uuid.uuid4()),
                scenario_id=scenario.id,
                scenario_name=sc_cfg.name,
                parent_run_id=None,
                mode=payload.mode,
                status="queued",
                plan_hash=plan_hash,
                config_snapshot_json=sc_cfg.model_dump_json(),
                resilience_policy_json=policy.model_dump_json(),
                metrics_json=RunMetrics(total_planned=len(plan)).model_dump_json(),
                fault_reset_confirmed=False,
            )
            db.add(run_row)
            db.commit()
            db.refresh(run_row)
            run_id = run_row.id

        try:
            await runner.start_run(run_id)
        except RunAlreadyActiveError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        with session_factory() as db:
            return _get_run_detail_or_404(db, run_id)

    @app.get("/api/runs/{run_id}", response_model=RunDetailOut)
    def get_run(run_id: str) -> RunDetailOut:
        with session_factory() as db:
            return _get_run_detail_or_404(db, run_id)

    @app.get("/api/runs/{run_id}/events", response_model=list[RunEventOut])
    def get_run_events(
        run_id: str,
        after_id: int = Query(default=0, ge=0),
        limit: int = Query(default=500, ge=1, le=2000),
    ) -> list[RunEventOut]:
        with session_factory() as db:
            if db.get(RunModel, run_id) is None:
                raise HTTPException(status_code=404, detail="Run not found")
            rows = list(
                db.scalars(
                    select(RunEventModel)
                    .where(RunEventModel.run_id == run_id, RunEventModel.id > after_id)
                    .order_by(RunEventModel.seq)
                    .limit(limit)
                )
            )
            return [_event_to_out(r) for r in rows]

    @app.get("/api/runs/{run_id}/stream")
    async def stream_run(run_id: str) -> StreamingResponse:
        with session_factory() as db:
            detail = _get_run_detail_or_404(db, run_id)

        async def event_gen() -> AsyncGenerator[str, None]:
            queue = sse_hub.subscribe(run_id)
            try:
                yield format_sse(
                    "snapshot",
                    {
                        "run_id": detail.id,
                        "status": detail.status,
                        "fault_reset_confirmed": detail.fault_reset_confirmed,
                        "metrics": detail.metrics.model_dump(mode="json"),
                    },
                )
                if detail.status in {"completed", "cancelled", "failed"}:
                    yield format_sse(
                        "done",
                        {
                            "run_id": detail.id,
                            "status": detail.status,
                            "fault_reset_confirmed": detail.fault_reset_confirmed,
                            "metrics": detail.metrics.model_dump(mode="json"),
                        },
                    )
                    return

                while True:
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield format_sse(msg["event"], msg["data"])
                        if msg["event"] == "done":
                            return
                    except TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                sse_hub.unsubscribe(run_id, queue)

        return StreamingResponse(
            event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/runs/{run_id}/cancel", response_model=RunDetailOut)
    async def cancel_run(run_id: str) -> RunDetailOut:
        with session_factory() as db:
            row = db.get(RunModel, run_id)
            if row is None:
                raise HTTPException(status_code=404, detail="Run not found")
        await runner.cancel_run(run_id)
        with session_factory() as db:
            return _get_run_detail_or_404(db, run_id)

    @app.post("/api/runs/{run_id}/replay", response_model=RunDetailOut, status_code=202)
    async def replay_run(run_id: str, payload: ReplayRequest | None = None) -> RunDetailOut:
        with session_factory() as db:
            source = db.get(RunModel, run_id)
            if source is None:
                raise HTTPException(status_code=404, detail="Run not found")
            if runner.active_run_id is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"Run {runner.active_run_id} is currently active.",
                )
            sc_cfg = ScenarioConfig.model_validate(json.loads(source.config_snapshot_json))
            mode = payload.mode if payload and payload.mode else source.mode
            policy = (
                payload.resilience_override
                if payload and payload.resilience_override
                else (
                    ResiliencePolicy.for_mode(mode)  # type: ignore[arg-type]
                    if payload and payload.mode and payload.mode != source.mode
                    else ResiliencePolicy.model_validate(json.loads(source.resilience_policy_json))
                )
            )
            plan, plan_hash = generate_plan(sc_cfg)
            replay_row = RunModel(
                id=str(uuid.uuid4()),
                scenario_id=source.scenario_id,
                scenario_name=sc_cfg.name,
                parent_run_id=source.id,
                mode=mode,
                status="queued",
                plan_hash=plan_hash,
                config_snapshot_json=sc_cfg.model_dump_json(),
                resilience_policy_json=policy.model_dump_json(),
                metrics_json=RunMetrics(total_planned=len(plan)).model_dump_json(),
                fault_reset_confirmed=False,
            )
            db.add(replay_row)
            db.commit()
            db.refresh(replay_row)
            new_run_id = replay_row.id

        await runner.start_run(new_run_id)
        with session_factory() as db:
            return _get_run_detail_or_404(db, new_run_id)

    @app.get("/api/runs/{run_id}/export")
    def export_run(
        run_id: str, format: str = Query(default="json", pattern="^(json|md)$")
    ) -> PlainTextResponse:
        with session_factory() as db:
            detail = _get_run_detail_or_404(db, run_id)
        if format == "md":
            return PlainTextResponse(
                run_to_markdown(detail),
                media_type="text/markdown; charset=utf-8",
                headers={
                    "Content-Disposition": f'attachment; filename="breakweft-run-{run_id[:8]}.md"'
                },
            )
        return PlainTextResponse(
            detail.model_dump_json(indent=2),
            media_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="breakweft-run-{run_id[:8]}.json"'
            },
        )

    @app.get("/api/runs/{run_id}/insights", response_model=InsightResponse)
    def get_run_insights(run_id: str) -> InsightResponse:
        with session_factory() as db:
            detail = _get_run_detail_or_404(db, run_id)
            events = [
                _event_to_out(e)
                for e in db.scalars(
                    select(RunEventModel)
                    .where(RunEventModel.run_id == run_id)
                    .order_by(RunEventModel.seq)
                    .limit(500)
                )
            ]
        return generate_run_insights(settings=cfg, run=detail, events=events)

    # --- Comparison ---

    @app.get("/api/compare", response_model=ComparisonReport)
    def compare_runs(baseline: str = Query(...), candidate: str = Query(...)) -> ComparisonReport:
        with session_factory() as db:
            b = _get_run_detail_or_404(db, baseline)
            c = _get_run_detail_or_404(db, candidate)
        return build_comparison(b, c)

    @app.get("/api/compare/export")
    def export_comparison(
        baseline: str = Query(...),
        candidate: str = Query(...),
        format: str = Query(default="json", pattern="^(json|md)$"),
    ) -> PlainTextResponse:
        with session_factory() as db:
            b = _get_run_detail_or_404(db, baseline)
            c = _get_run_detail_or_404(db, candidate)
        report = build_comparison(b, c)
        fname_md = f"breakweft-compare-{baseline[:8]}-vs-{candidate[:8]}.md"
        fname_json = f"breakweft-compare-{baseline[:8]}-vs-{candidate[:8]}.json"
        if format == "md":
            return PlainTextResponse(
                comparison_to_markdown(report),
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{fname_md}"'},
            )
        return PlainTextResponse(
            comparison_to_json(report),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{fname_json}"'},
        )

    return app


app = create_app()
