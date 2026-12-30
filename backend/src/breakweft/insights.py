"""Optional Gemini insight layer for evidence-backed failure summaries.

Strictly disabled when GEMINI_API_KEY is unset. Never fabricates metrics;
every finding/recommendation is explicitly marked as a hypothesis citing real event IDs.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from breakweft.config import Settings
from breakweft.schemas import InsightCitation, InsightResponse, RunDetailOut, RunEventOut


def generate_run_insights(
    *,
    settings: Settings,
    run: RunDetailOut,
    events: Sequence[RunEventOut],
) -> InsightResponse:
    if not settings.gemini_api_key:
        return InsightResponse(
            available=False,
            provider="gemini",
            model=settings.gemini_model,
            summary=(
                "Optional Gemini insights are disabled because GEMINI_API_KEY is not configured. "
                "All deterministic metrics, timelines, and reports work fully offline."
            ),
            findings=[],
            recommendations=[],
            caveat=(
                "Configure GEMINI_API_KEY and install breakweft[gemini] "
                "to enable optional insights."
            ),
        )

    try:
        from google import genai  # type: ignore[import-untyped]
    except ImportError:
        return InsightResponse(
            available=False,
            provider="gemini",
            model=settings.gemini_model,
            summary=(
                "GEMINI_API_KEY is set, but the optional google-genai SDK is not installed "
                "(install with `pip install 'breakweft[gemini]'`)."
            ),
            findings=[],
            recommendations=[],
            caveat="Core deterministic lab remains fully functional without the Gemini SDK.",
        )

    # Send only compact evidence samples with exact event IDs (never raw huge dumps)
    failing_samples = [e for e in events if e.outcome != "success"][:20]
    if not failing_samples:
        failing_samples = list(events[:10])
    evidence = [
        {
            "event_id": e.id,
            "seq": e.seq,
            "operation": e.operation,
            "outcome": e.outcome,
            "status_code": e.status_code,
            "latency_ms": e.latency_ms,
            "attempts": e.attempts,
            "planned_fault": e.planned_fault,
            "applied_fault": e.applied_fault,
            "circuit_state": e.circuit_state,
        }
        for e in failing_samples
    ]
    valid_ids = {e.id for e in failing_samples}

    summary_payload = json.dumps(
        {
            "id": run.id,
            "mode": run.mode,
            "status": run.status,
            "metrics": run.metrics.model_dump(exclude={"timeline"}),
        }
    )
    prompt = (
        "You are a backend resilience engineer analyzing a Breakweft failure-testing run. "
        "ONLY reference metrics and event IDs present in the JSON below. "
        "DO NOT invent numbers or claim production readiness. "
        "Label every finding and recommendation as a hypothesis. "
        "Return strict JSON matching: "
        '{"summary": str, "findings": [{"claim": str, "event_ids": [int]}], '
        '"recommendations": [{"claim": str, "event_ids": [int]}]}.\n\n'
        f"Run Summary:\n{summary_payload}\n\n"
        f"Sample Events:\n{json.dumps(evidence)}"
    )

    try:
        client = genai.Client(api_key=settings.gemini_api_key)
        interaction = client.interactions.create(
            model=settings.gemini_model,
            input=prompt,
        )
        raw_text = (interaction.output_text or "").strip()
        if raw_text.startswith("```"):
            raw_text = raw_text.strip("`").removeprefix("json").strip()
        parsed = json.loads(raw_text)
        findings = [
            InsightCitation(
                claim=str(item.get("claim", "")),
                hypothesis=True,
                event_ids=[int(eid) for eid in item.get("event_ids", []) if int(eid) in valid_ids],
            )
            for item in parsed.get("findings", [])
            if item.get("claim")
        ]
        recommendations = [
            InsightCitation(
                claim=str(item.get("claim", "")),
                hypothesis=True,
                event_ids=[int(eid) for eid in item.get("event_ids", []) if int(eid) in valid_ids],
            )
            for item in parsed.get("recommendations", [])
            if item.get("claim")
        ]
        return InsightResponse(
            available=True,
            provider="gemini",
            model=settings.gemini_model,
            summary=str(parsed.get("summary", "")),
            findings=findings,
            recommendations=recommendations,
            caveat=(
                "AI-generated hypotheses based only on the sampled event IDs listed above. "
                "Verify every hypothesis against measured run metrics and replays."
            ),
        )
    except Exception as exc:
        return InsightResponse(
            available=False,
            provider="gemini",
            model=settings.gemini_model,
            summary=f"Optional Gemini insight request failed: {exc}",
            findings=[],
            recommendations=[],
            caveat=(
                "Failure in optional insight layer does not affect deterministic "
                "experiment results."
            ),
        )
