#!/usr/bin/env bash
set -euo pipefail

API_URL="${BREAKWEFT_API_URL:-http://127.0.0.1:8000}"
UI_URL="${BREAKWEFT_UI_URL:-http://127.0.0.1:5173}"

cleanup() {
  docker compose down --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "[1/5] Starting Breakweft Compose stack..."
docker compose up -d --build --wait

echo "[2/5] Checking controller & sandbox health..."
curl -sf "${API_URL}/api/system/status" | python3 -c '
import json, sys
data = json.load(sys.stdin)
assert data["status"] == "healthy", f"Expected healthy, got {data}"
print("  OK:", [s["service"] for s in data["services"]])
'

echo "[3/5] Checking frontend availability..."
curl -sf "${UI_URL}/healthz" | grep -q "ok"
echo "  OK: frontend responding on ${UI_URL}"

echo "[4/5] Running paired naive vs resilient experiment..."
RESULT=$(python3 - <<PYEOF
import json, time, urllib.request

base = "${API_URL}"

def post(path, body):
    req = urllib.request.Request(
        f"{base}{path}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())

def get(path):
    with urllib.request.urlopen(f"{base}{path}", timeout=10) as r:
        return json.loads(r.read().decode())

def wait_done(run_id):
    for _ in range(90):
        d = get(f"/api/runs/{run_id}")
        if d["status"] in ("completed", "cancelled", "failed"):
            return d
        time.sleep(0.5)
    raise SystemExit(f"Timed out waiting for {run_id}")

sc = post("/api/scenarios", {
    "name": "compose-smoke-delay",
    "description": "Smoke test delay spike",
    "seed": 42,
    "duration_s": 5,
    "rps": 4,
    "max_concurrency": 4,
    "workload_mix": {"create_order": 0.8, "check_inventory": 0.1, "get_order": 0.1},
    "fault": {
        "dependency": "payment",
        "fault_type": "delay",
        "fault_pct": 80,
        "start_offset_s": 1,
        "end_offset_s": 4,
        "delay_ms": 900,
        "retry_fault_pct": 0
    },
    "thresholds": {
        "min_success_rate_pct": 80,
        "max_p95_ms": 1500,
        "max_retry_amplification": 2.5
    }
})

naive = wait_done(post("/api/runs", {"scenario_id": sc["id"], "mode": "naive"})["id"])
assert naive["status"] == "completed", naive["status"]
assert naive["fault_reset_confirmed"] is True

resil = wait_done(post(f"/api/runs/{naive['id']}/replay", {"mode": "resilient"})["id"])
assert resil["status"] == "completed", resil["status"]
assert resil["plan_hash"] == naive["plan_hash"], "plan_hash mismatch!"
assert resil["fault_reset_confirmed"] is True

cmp_report = get(f"/api/compare?baseline={naive['id']}&candidate={resil['id']}")
print(json.dumps({
    "plan_hash_match": cmp_report["plan_hash_match"],
    "naive_success_pct": naive["metrics"]["success_rate_pct"],
    "resilient_success_pct": resil["metrics"]["success_rate_pct"],
    "naive_p95_ms": naive["metrics"]["p95_ms"],
    "resilient_p95_ms": resil["metrics"]["p95_ms"],
    "naive_retry_amp": naive["metrics"]["retry_amplification"],
    "resilient_retry_amp": resil["metrics"]["retry_amplification"],
}, indent=2))
PYEOF
)
echo "$RESULT"

echo "[5/5] Confirming fault reset..."
curl -sf -X POST "${API_URL}/api/system/reset" | grep -q '"reset_confirmed":true'
echo "Compose smoke test PASSED."
