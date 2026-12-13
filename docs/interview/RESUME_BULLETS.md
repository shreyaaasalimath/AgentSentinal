# Resume bullets (every number is from reports/ in this repository)

Use as written; each figure is reproducible with `make evaluate` / `make benchmark`. Results come from synthetic,
fault-injected scenarios on local simulators, so say that if asked.

- Built AgentSentinel, a transaction-integrity layer for AI agents that move money: a Go gateway (REST + MCP), a
  FastAPI/PostgreSQL control plane, OPA policy, and a 29-page Next.js console, for the autonomous-refund use case.
- Designed idempotent execution under unknown outcomes: a stable provider idempotency key per logical operation,
  reconciliation by lookup before any re-send, and escalation to a human when a re-send is not provably safe. Across
  108 fault-injected scenarios, this produced 0 duplicate refunds, against 31 for an unprotected agent and 26 for a
  permission-only gateway.
- Built a benchmark lab that compares baselines against AgentSentinel on the same scripted agent and simulators.
  Harmful refund episodes fell from 52 (unprotected) and 37 (permission-only) to 0. Legitimate refunds completed rose
  from 59/90 to 85/90, and silent cross-system inconsistencies fell from 41 to 0.
- Enforced budget invariants with conditional atomic SQL reservations and CHECK constraints. A property test on real
  PostgreSQL showed that concurrent agents cannot overspend daily or monthly limits.
- Added approvals bound to payload, policy version and state digests, so that any out-of-band change invalidates them.
  Also added a per-tenant hash-chained evidence ledger (tamper-evident), a policy "digital twin" that replays history
  under a draft policy before publishing, and incident replay with no external side effects.
- Wrote 102 automated tests (unit, scenario, security: tenant isolation, RBAC, auth, SSRF, schema strictness) plus a
  Playwright console smoke test, and set up CI with bandit, pip-audit and npm audit.
- Measured, rather than claimed, latency: the decision path runs at p50 59 ms / p95 72 ms single-stream. The work
  profiled hot spots (per-request TLS context creation, unbatched graph writes) and cut p50 from 98 ms. The 50 ms p95
  goal is not met, and the remaining bottlenecks are documented.
