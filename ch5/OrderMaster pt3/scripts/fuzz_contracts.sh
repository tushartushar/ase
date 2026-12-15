#!/usr/bin/env bash
# Principle VII: proves api/*.openapi.yaml contract conformance via
# schema-fuzzing, not hand-written TestClient assertions. Starts the app,
# fuzzes every published contract against it, then tears the app down.
set -euo pipefail

PORT="${FUZZ_PORT:-8899}"
BASE_URL="http://127.0.0.1:${PORT}"

cd "$(dirname "$0")/.."

uvicorn app.main:app --port "$PORT" >/tmp/fuzz_contracts_uvicorn.log 2>&1 &
SERVER_PID=$!
trap 'kill "$SERVER_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 20); do
  if curl -s -o /dev/null "$BASE_URL/health"; then
    break
  fi
  sleep 0.5
done

STATUS=0
for CONTRACT in api/*.openapi.yaml; do
  echo "=== Fuzzing $CONTRACT ==="
  CONFIG=()
  # Contracts with explicit OpenAPI links use them instead of inferred ones (see the toml).
  if grep -q "^          links:" "$CONTRACT"; then
    CONFIG=(--config-file scripts/explicit-links.schemathesis.toml)
  fi
  # ${CONFIG[@]+...} expands an empty array safely under set -u on macOS's bash 3.2.
  schemathesis ${CONFIG[@]+"${CONFIG[@]}"} run "$CONTRACT" --url "$BASE_URL" --checks all || STATUS=1
done

exit "$STATUS"
