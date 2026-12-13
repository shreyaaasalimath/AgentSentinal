# Known limitations (honest list, kept current)

## Guarantees and their boundaries
- **Exactly-once is not claimed.** Duplicate external effects are prevented by (a) one logical operation per business
  action, (b) a stable provider idempotency key, (c) never retrying unknown outcomes blindly, and (d) authoritative
  lookups before any re-send. This depends on the provider honouring idempotency keys and supporting lookup by our
  metadata. Outside the provider's key-retention window (Stripe: ≥24h) we stop and require a human.
- Only actions routed through AgentSentinel are governed. An agent holding direct provider credentials bypasses it.
- The ledger is **tamper-evident, not tamper-proof**: a database superuser can TRUNCATE or rewrite rows and recompute
  the chain. No external anchoring (e.g. WORM storage / transparency log) is implemented yet.
- Compensation of irreversible actions is not possible; the system says so and opens a recovery item instead.
- Cross-system consistency is eventual: a verified refund can exist while accounting is still being repaired; the
  ticket and notification steps are gated on verification so they do not claim otherwise.

## Implementation status
- External adapters (Stripe, Slack, Zendesk, Salesforce, GitHub) are implemented against public API docs but are
  **untested against the real services** (no credentials were available). All demos use local simulators.
- Billing is test-mode only (no payment provider integration executed).
- Policy twin: tenant custom Rego that reads `input.budgets` is evaluated with empty budgets (budgets are applied in
  Python afterwards). Approval outcomes in the twin use a deterministic grant-rate assumption.
- Risk engine is rule-based and statistical (z-score style velocity). It is not a trained fraud model.
- Single-region, single PostgreSQL primary. No HA testing has been done.
- Performance numbers exist only where reports/benchmarks contain measured raw data from this repository.
- The worker uses PostgreSQL leases (SKIP LOCKED). Lease expiry after a crash delays recovery by up to `AS_WORKER_LEASE_S`.
- Email delivery (invitations) is not implemented in local mode; tokens are shown once in the API response.

## Performance
- **The p95 < 50 ms decision-latency target is not met.** Measured on a 4 vCPU container with Postgres, OPA, providers,
  API, worker, gateway and load generator co-located: decision dry-run p50 58.6 ms / p95 71.8 ms at concurrency 1,
  degrading to ~1.4 s p95 at concurrency 32 (reports/benchmarks/REPORT.md). Likely limiters (not yet proven by
  profiling at load): the per-tenant ledger hash-chain lock serialises writes, synchronous DB/HTTP I/O in a 2-worker
  uvicorn, and resource contention from co-location. OPA itself is p50 3 ms.
- The evaluation lab run predates the decision-path optimisations; its latency column reflects the older code.

## Deployment and operations
- Helm chart and Terraform module were written but **not linted or validated** (`helm`/`terraform` unavailable in the
  build environment). Container images build from the Dockerfiles; they have not been deployed to a cluster.
- Connector configuration saved in the console is stored but **not yet read by the runtime**, which always uses the
  local simulators (docs/guides/CONNECTORS.md).
- The JWKS endpoint publishes a single signing key; rotation is a restart with a new key, so tokens issued under the
  old key fail until reissued (docs/runbooks/KEY_ROTATION.md).
- The browser smoke test checks that pages load and render live data; it does not exercise every form action.
