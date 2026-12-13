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
