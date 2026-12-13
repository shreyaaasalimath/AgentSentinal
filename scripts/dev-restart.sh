#!/usr/bin/env bash
# Restart local Python services (API, worker, providers). Development helper.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .run
for svc in api worker providers; do
  if [[ -f .run/$svc.pid ]]; then kill "$(cat .run/$svc.pid)" 2>/dev/null || true; rm -f .run/$svc.pid; fi
done
# Wait for the old processes to release their ports (graceful shutdown can take a few seconds with keep-alive clients).
for i in $(seq 1 40); do
  (curl -s -o /dev/null --max-time 0.2 http://127.0.0.1:8000/healthz || curl -s -o /dev/null --max-time 0.2 http://127.0.0.1:8090/healthz) || break
  sleep 0.25
done
nohup .venv/bin/uvicorn agentsentinel_connectors.sandbox.app:app --host 127.0.0.1 --port 8090 --log-level warning > .run/providers.log 2>&1 & echo $! > .run/providers.pid
nohup .venv/bin/uvicorn agentsentinel_api.main:app --host 127.0.0.1 --port 8000 --workers ${AS_API_WORKERS:-2} --log-level warning > .run/api.log 2>&1 & echo $! > .run/api.pid
nohup .venv/bin/python -m agentsentinel_workflow > .run/worker.log 2>&1 & echo $! > .run/worker.pid
for i in $(seq 1 40); do curl -sf http://127.0.0.1:8000/readyz >/dev/null && curl -sf http://127.0.0.1:8090/healthz >/dev/null && break; sleep 0.25; done
curl -s http://127.0.0.1:8000/readyz; echo
