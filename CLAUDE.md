# CLAUDE.md — working notes for AI assistants and engineers

AgentSentinel is a transaction-integrity layer for AI agents that take consequential actions (first vertical:
autonomous refunds). Read ARCHITECTURE.md first, then DECISIONS.md and KNOWN_LIMITATIONS.md.

## Layout
- `packages/core` settings, models (single SQLAlchemy schema), canonical JSON/digests, money, ledger, crypto, state machine
- `packages/contracts` action envelope + typed params (the agent-facing contract)
- `packages/policy` Rego core policy (`rego/`), templates, OPA client, custom-module sandboxing
- `packages/connectors` connector interface, local connectors, external adapters, **sandbox providers app** (fake PSP/ERP/CRM/helpdesk/notify)
- `packages/ai` optional, untrusted AI proposals (offline deterministic default)
- `services/transaction-engine` propose → simulate → policy → reserve (engine.py), budgets, risk, logical keys
- `services/workflow` executor (attempt-before-call, reconciliation, compensation), refund saga, job worker
- `services/simulator` impact simulation, dependency graph, policy twin
- `apps/api` FastAPI: console API, gateway-internal API, webhooks, seed
- `services/gateway` Go gateway (stdlib only): REST `/v1/*`, MCP `/mcp`, JWKS verification, HMAC to `/internal/v1/*`
- `apps/web` Next.js console; all data via `/api/*` rewrite to the API (`src/lib/api.ts`), shared UI in `src/components`
- `packages/evaluation` benchmark lab (`run.py`, `systems.py`, `scenarios.py`) and load test (`load.py`); `stack.py` is the test harness
- `tests/unit` (no services) · `tests/integration` and `tests/security` (need `make dev`) · `tests/e2e/smoke_console.py` (needs web on :3000)
- `infrastructure/` Dockerfiles, Helm chart, Terraform; `.github/workflows/ci.yml`

## Rules that must not be broken
- Money is integer minor units. `canonical.digest` rejects floats; keep it that way.
- Operation state changes only through `state_machine.transition`.
- Never retry a mutating provider call whose outcome is unknown; reconcile first (`Executor.reconcile`).
- Re-send only with the same provider idempotency key, inside the provider window, after an authoritative negative lookup.
- Approvals bind tenant, agent, intent, logical key, payload digest, policy version and resource-state digest.
- LLM output is never an authorization input. AI functions return `trust: untrusted_proposal`.
- Every tenant-scoped query filters by tenant_id. Cross-tenant ids return 404.
- Do not describe the ledger as immutable: it is tamper-evident (hash chain) and TRUNCATE by a superuser bypasses it.
- DB dependency is `Depends(get_db, scope="function")` so commits land before the response (D-014). Keep it.
- No fabricated metrics. Benchmarks/reports are produced by code in `packages/evaluation` and committed with raw data.

## Running
`make setup && make seed && make dev` then `make test`. Ports: API 8000, gateway 8080, providers 8090, web 3000,
Postgres 55432, OPA 8181. Demo logins: `<role>@acme.example.com` / password in `.secrets/demo_credentials.json`.
`scripts/dev-restart.sh` restarts the Python services (no auto-reload); `scripts/gateway-restart.sh` rebuilds the gateway.
The integration, security and benchmark suites reseed the database: never run two of them at once.
