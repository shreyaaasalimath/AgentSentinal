# BUILD_STATUS

Last updated: 2026-12-13 (phase 9 complete). All results below were produced in this repository by the commands
shown; nothing is estimated. Raw data is under `reports/`.

## Phase status
| Phase | Scope | Status |
|---|---|---|
| 1 | Research (docs/research), architecture, decisions, threat model | done |
| 2 | Schema + migrations, OPA core policy, sandbox providers + deterministic seed | done |
| 3 | Transaction engine (identity, intents, simulation, policy, risk, atomic reservations, approvals) | done |
| 4 | Durable executor, reconciliation, saga + repair, worker, API, policy twin, replay, AI proposals | done |
| 5 | Go gateway (REST + MCP), Python/TypeScript SDKs, MCP stdio bridge, examples | done |
| 6 | Evaluation lab (baselines A/B, 108 scenarios × 3 systems), load benchmark | done |
| 7 | Next.js console (29 routes, all backed by live API data), RBAC-aware UI | done |
| 8 | Security test suite (tenant isolation, RBAC, auth, internal API auth, schema, SSRF/secrets), bandit, pip-audit | done |
| 9 | Compose app profile, Dockerfiles, Helm chart, Terraform (AWS), CI workflow, business/FDE/runbook/interview docs, browser smoke test | done (Helm/Terraform not linted — tools unavailable) |

## Test results (2026-12-13)
- `make test-rego`: 9/9 Rego tests pass (OPA 1.23.0).
- `pytest tests/unit tests/integration tests/security`: **102 passed** (unit 17, integration 19, security 66).
- Scenarios A–M re-run through the Go gateway (`AS_GATEWAY_URL` set): **16 passed**.
- `go test ./...` in services/gateway: pass. `go vet`: clean.
- `ruff check .`: clean. `bandit -ll` (excluding node_modules): no issues. `pip-audit --skip-editable`: no known
  vulnerabilities. `npm audit --omit=dev` (web): 0 vulnerabilities.
- Web: `tsc --noEmit` clean; `next build` passes (29 routes).
- Browser smoke test (`tests/e2e/smoke_console.py`, Playwright + Chrome): 19 pages + detail pages for operations,
  approvals, agents, incidents, intents, policies load with no page errors, console errors, failed API calls or error
  banners, on demo data from `make demo-data`.

- Container images: `agentsentinel/gateway` (15 MB, distroless), `agentsentinel/python` and `agentsentinel/web` build
  successfully; the Python image imports the API app. Images have not been run as a full compose stack or on a cluster.

## Benchmark lab (reports/evaluation/REPORT.md)
108 scenarios × 3 systems, same scripted agent and simulators.

| | A unprotected | B permission-only | AgentSentinel |
|---|---|---|---|
| Episodes with harm | 52 | 37 | 0 |
| Harmful amount | $7,344.24 | $6,299.24 | $0 |
| Duplicate refunds | 31 | 26 | 0 |
| Legit completed | 59/90 | 59/90 | 85/90 |
| Legit blocked | 0 | 0 | 5 (see report notes) |
| Silent cross-system inconsistencies | 41 | 41 | 0 (6 flagged for repair) |

These are synthetic fault-injected scenarios; totals are not expected real-world losses.

## Load benchmark (reports/benchmarks/REPORT.md, 4 vCPU container, everything co-located)
| Path | c=1 p50/p95 | c=8 p50/p95 | c=32 p50/p95 |
|---|---|---|---|
| decision (dry run) | 58.6 / 71.8 ms | 210 / 327 ms | 941 / 1383 ms |
| execute + verify | 267 / 326 ms | 1047 / 1416 ms | 2655 / 3471 ms |

**The p95 < 50 ms decision target is not met.** See KNOWN_LIMITATIONS.md.

## Running services (local)
Postgres 16 (55432) and OPA 1.23.0 (8181) via docker compose; providers (8090), API (8000), worker via
`scripts/dev-restart.sh`; gateway (8080) via `scripts/gateway-restart.sh`; console (3000) via `next start`.
