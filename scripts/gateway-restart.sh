#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .run
[[ -f .run/gateway.pid ]] && { kill "$(cat .run/gateway.pid)" 2>/dev/null || true; rm -f .run/gateway.pid; }
(cd services/gateway && go build -o bin/gateway ./cmd/gateway)
AS_GATEWAY_RATE_PER_SEC=${AS_GATEWAY_RATE_PER_SEC:-200} AS_GATEWAY_BURST=${AS_GATEWAY_BURST:-400} \
  nohup services/gateway/bin/gateway > .run/gateway.log 2>&1 & echo $! > .run/gateway.pid
for i in $(seq 1 40); do curl -sf http://127.0.0.1:8080/healthz >/dev/null && break; sleep 0.1; done
curl -s http://127.0.0.1:8080/readyz; echo
