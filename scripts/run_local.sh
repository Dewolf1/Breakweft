#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UVICORN="${ROOT_DIR}/backend/.venv/bin/uvicorn"

if [[ ! -x "${UVICORN}" ]]; then
  echo "Backend venv missing. Run: cd backend && uv venv --python 3.12 && uv pip install -e '.[dev]'"
  exit 1
fi

PIDS=()
cleanup() {
  for pid in "${PIDS[@]:-}"; do
    kill "${pid}" >/dev/null 2>&1 || true
  done
}
trap cleanup EXIT INT TERM

"${UVICORN}" breakweft.demo.inventory:app --host 127.0.0.1 --port 8002 & PIDS+=($!)
"${UVICORN}" breakweft.demo.payment:app --host 127.0.0.1 --port 8003 & PIDS+=($!)
BREAKWEFT_INVENTORY_URL=http://127.0.0.1:8002 \
BREAKWEFT_PAYMENT_URL=http://127.0.0.1:8003 \
"${UVICORN}" breakweft.demo.order_api:app --host 127.0.0.1 --port 8001 & PIDS+=($!)

BREAKWEFT_DB_URL="sqlite:///${ROOT_DIR}/data/breakweft.db" \
BREAKWEFT_ORDER_API_URL=http://127.0.0.1:8001 \
BREAKWEFT_INVENTORY_URL=http://127.0.0.1:8002 \
BREAKWEFT_PAYMENT_URL=http://127.0.0.1:8003 \
BREAKWEFT_SCENARIOS_DIR="${ROOT_DIR}/scenarios" \
"${UVICORN}" breakweft.api.app:app --host 127.0.0.1 --port 8000 & PIDS+=($!)

echo "Breakweft backend services running on 127.0.0.1:8000-8003."
echo "Start UI with: npm --prefix frontend run dev"
wait
