"""Developer & CI command-line interface for Breakweft."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Literal

import httpx
import typer
import yaml
from pydantic import ValidationError

from breakweft.reports import comparison_to_json, comparison_to_markdown
from breakweft.schemas import ComparisonReport, ScenarioConfig

app = typer.Typer(
    name="breakweft",
    help="Deterministic failure-testing lab CLI for local experiments and CI checks.",
    no_args_is_help=True,
)


def _load_scenario_yaml(path: Path, *, json_output: bool = False) -> ScenarioConfig:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return ScenarioConfig.model_validate(raw)
    except FileNotFoundError:
        error = f"Scenario file not found: {path}"
    except (OSError, UnicodeError) as exc:
        error = f"Cannot read scenario file: {exc}"
    except (yaml.YAMLError, ValidationError) as exc:
        error = f"Invalid scenario definition:\n{exc}"

    if json_output:
        typer.echo(json.dumps({"valid": False, "error": error}))
    else:
        typer.secho(f"Error: {error}", fg=typer.colors.RED, err=True)
    raise typer.Exit(code=1)


@app.command()
def validate(
    scenario_file: Path = typer.Argument(..., help="Path to a Breakweft scenario YAML file."),
    json_output: bool = typer.Option(False, "--json", help="Print validation results as JSON."),
) -> None:
    """Validate a scenario YAML file against server-side bounds."""
    cfg = _load_scenario_yaml(scenario_file, json_output=json_output)
    if json_output:
        typer.echo(json.dumps({"valid": True, "scenario": cfg.model_dump(mode="json")}))
        return

    typer.secho(
        f"Valid scenario: {cfg.name} (seed={cfg.seed}, duration={cfg.duration_s}s, "
        f"rps={cfg.rps}, fault={cfg.fault.dependency}:{cfg.fault.fault_type}"
        f"@{cfg.fault.fault_pct}%)",
        fg=typer.colors.GREEN,
    )


@app.command()
def run(
    scenario_file: Path = typer.Argument(..., help="Path to a Breakweft scenario YAML file."),
    mode: Literal["naive", "resilient"] = typer.Option(
        "resilient", "--mode", "-m", help="Demo execution mode: naive or resilient."
    ),
    controller_url: str = typer.Option(
        "http://127.0.0.1:8000", "--api-url", help="Breakweft controller URL."
    ),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Optional path to write JSON run output."
    ),
    timeout_s: int = typer.Option(180, "--timeout", help="Maximum wait time in seconds."),
) -> None:
    """Submit a scenario run to the local Breakweft controller and check thresholds."""
    cfg = _load_scenario_yaml(scenario_file)
    base = controller_url.rstrip("/")

    with httpx.Client(timeout=15.0) as client:
        sc_resp = client.post(f"{base}/api/scenarios", json=cfg.model_dump(mode="json"))
        sc_resp.raise_for_status()
        scenario_id = sc_resp.json()["id"]

        run_resp = client.post(
            f"{base}/api/runs",
            json={"scenario_id": scenario_id, "mode": mode},
        )
        run_resp.raise_for_status()
        run_id = run_resp.json()["id"]
        typer.echo(f"Started run {run_id} (mode={mode}, seed={cfg.seed})")

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            detail_resp = client.get(f"{base}/api/runs/{run_id}")
            detail_resp.raise_for_status()
            detail = detail_resp.json()
            status = detail["status"]
            if status in {"completed", "cancelled", "failed"}:
                break
            time.sleep(0.5)
        else:
            typer.secho(f"Timed out waiting for run {run_id}", fg=typer.colors.RED, err=True)
            raise typer.Exit(code=1)

    metrics = detail["metrics"]
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(detail, indent=2), encoding="utf-8")

    typer.echo(
        f"Run {run_id} finished: status={detail['status']} "
        f"success_rate={metrics['success_rate_pct']:.2f}% "
        f"p95={metrics['p95_ms']:.1f}ms "
        f"retry_amp={metrics['retry_amplification']:.3f}x "
        f"plan_hash={detail['plan_hash'][:12]}"
    )

    if detail["status"] != "completed":
        typer.secho(
            f"Run did not complete cleanly: {detail['status']}", fg=typer.colors.RED, err=True
        )
        raise typer.Exit(code=1)

    violations: list[str] = []
    if metrics["success_rate_pct"] < cfg.thresholds.min_success_rate_pct:
        violations.append(
            f"success_rate {metrics['success_rate_pct']:.2f}% "
            f"< {cfg.thresholds.min_success_rate_pct:.2f}%"
        )
    if metrics["p95_ms"] > cfg.thresholds.max_p95_ms:
        violations.append(f"p95 {metrics['p95_ms']:.1f}ms > {cfg.thresholds.max_p95_ms:.1f}ms")
    if metrics["retry_amplification"] > cfg.thresholds.max_retry_amplification:
        violations.append(
            f"retry_amplification {metrics['retry_amplification']:.3f}x > "
            f"{cfg.thresholds.max_retry_amplification:.3f}x"
        )

    if violations:
        typer.secho(
            "Reliability threshold breach:\n  - " + "\n  - ".join(violations),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)


@app.command()
def compare(
    baseline_run_id: str = typer.Argument(..., help="Baseline run ID (typically naive)."),
    candidate_run_id: str = typer.Argument(..., help="Candidate run ID (typically resilient)."),
    controller_url: str = typer.Option(
        "http://127.0.0.1:8000", "--api-url", help="Breakweft controller URL."
    ),
    fmt: Literal["md", "json"] = typer.Option("md", "--format", "-f", help="Report format."),
    output: Path | None = typer.Option(None, "--output", "-o", help="Optional output file path."),
    fail_on_breach: bool = typer.Option(
        True,
        "--fail-on-breach/--no-fail-on-breach",
        help="Exit with code 2 if candidate breaches reliability thresholds.",
    ),
) -> None:
    """Compare two stored runs and print or export an evidence-backed report."""
    base = controller_url.rstrip("/")
    with httpx.Client(timeout=15.0) as client:
        resp = client.get(
            f"{base}/api/compare",
            params={"baseline": baseline_run_id, "candidate": candidate_run_id},
        )
        resp.raise_for_status()
        report = ComparisonReport.model_validate(resp.json())

    rendered = comparison_to_json(report) if fmt == "json" else comparison_to_markdown(report)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
        typer.echo(f"Wrote comparison report to {output}")
    else:
        typer.echo(rendered)

    if fail_on_breach and not report.candidate_thresholds.passed:
        typer.secho(
            "Candidate breached reliability thresholds:\n  - "
            + "\n  - ".join(report.candidate_thresholds.violations),
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(code=2)
