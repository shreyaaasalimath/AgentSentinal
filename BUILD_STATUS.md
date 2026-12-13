# BUILD_STATUS

Last updated: 2026-12-13 (phase 4 checkpoint). All results below were produced in this repository by the commands
shown; nothing is estimated.

## Phase status
| Phase | Scope | Status |
|---|---|---|
| 1 | Research (docs/research), architecture, decisions, threat model | done |
| 2 | Schema + migrations, OPA core policy, sandbox providers + deterministic seed | done |
| 3 | Transaction engine (identity, intents, simulation, policy, risk, atomic reservations, approvals) | done |
| 4 | Durable executor, reconciliation, saga + repair, worker, API (74 endpoints), policy twin, replay, AI proposals | done |
| 5 | Go gateway (REST + MCP), SDKs, examples | not started |
| 6 | Evaluation lab (baselines A/B), load benchmarks | not started |
| 7 | Next.js console | not started |
| 8 | Security test suite, chaos tests | partial (scenario-level security checks only) |
| 9 | Deployment (Compose app profile, Helm, Terraform, CI), business/FDE docs, final report | not started |

## Test results (2026-12-13)
- `make test-rego`: 9/9 Rego tests pass (OPA 1.23.0).
- `pytest tests` (unit + integration against the live local stack): **36 passed** in 90 s.
  - unit: canonical JSON, money, state machine safety properties, logical keys, outcome classification, policy
    sandboxing, AI untrusted outputs, policy twin determinism (17 tests incl. Hypothesis properties).
  - integration: scenarios A–M (16 tests), reservation invariant property test on real PostgreSQL (3 tests).
- `ruff check .`: clean (reviewed per-file ignores documented in pyproject.toml).

## Scenario coverage (tests/integration/test_scenarios.py)
A happy-path refund + saga · B timeout after provider commit, agent retries, reconciled, single refund ·
C mutated retry blocked / request-id reuse rejected · D 16 concurrent refunds by 2 agents capped by the daily budget;
12 identical concurrent requests → one refund · E approval invalidated by out-of-band state change / payload change ·
F prompt-injection ticket cannot redirect or inflate · G accounting outage → workflow REPAIRING, ticket not resolved,
human reconcile + repair, no second refund · H suspended agent + still-valid JWT denied, pending approval dead ·
I cross-tenant reads/writes/identity spoofing denied · J policy twin reproducible, publish, rollback ·
K shadow and simulate modes · L worker killed right after the provider call → lease expiry → reconciliation, one refund ·
M irreversible account deletion needs an independent approver (self-approval refused).

## Running services (local)
Postgres 16 (55432) and OPA 1.23.0 (8181) via docker compose; providers (8090), API (8000), worker via
`scripts/dev-restart.sh`.
