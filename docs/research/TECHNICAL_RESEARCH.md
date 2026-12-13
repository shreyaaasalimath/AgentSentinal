# Technical Research

Access date: 2026-12-12.

## 1. Payment idempotency (Stripe as reference PSP)
Source: https://docs.stripe.com/api/idempotent_requests
* Keys up to 255 chars; v1 stores status code + body of the first request *after endpoint execution begins*; retries
  with the same key return the saved response, **including 500 errors**.
* v1 removes keys after they are at least 24 hours old; reuse after removal is treated as a new request.
* Parameter mismatch on the same key is an error.
* Validation failures and concurrent-conflict requests are not saved and may be retried.

**Design consequences for AgentSentinel**
1. The provider idempotency key is derived from our durable logical operation id (`as_op_<uuid>`), never from the
   agent's request id, so agent retries with new request ids still hit the same provider key.
2. Safe re-submission with the *same* provider key is only allowed inside a configurable provider idempotency window
   (default 23h, i.e. 24h minus a safety margin). Outside that window an unknown outcome goes to manual
   reconciliation.
3. Before any re-submission we query the provider for a refund carrying our operation id in metadata
   (authoritative-state lookup). A found refund is verified, never re-sent.

## 2. Refund lifecycle states
Source: https://edge-docs.stripe.com/api/refunds/object — `pending`, `requires_action`, `succeeded`, `failed`,
`canceled`; `failure_reason` includes `insufficient_funds`, `declined`, `expired_or_canceled_card`, `unknown`.
Our local payment simulator implements `pending → succeeded|failed` and `succeeded` directly, plus fault modes.
A `pending` refund keeps the reservation held and is re-polled; budgets are committed only on `succeeded`.

## 3. Durable orchestration
Sources: https://docs.temporal.io/design-patterns/saga-pattern ; https://temporal.io/blog/idempotency-and-durable-execution.md
Temporal provides durable execution and recommends idempotent activities and compensations. **Decision (see
DECISIONS.md D-004):** we implement a small PostgreSQL-backed durable workflow runner (job table + leases with
`FOR UPDATE SKIP LOCKED`, step journal, transactional outbox) instead of running a Temporal cluster, because:
* the refund saga has 5 steps and needs to be in the *same* database transaction as budget reservations;
* a laptop demo must start in minutes;
* the same "record attempt before call → reconcile on restart" discipline Temporal requires for non-idempotent
  activities must be implemented by us anyway for the payment step.
The workflow interface is isolated in `services/workflow` so a Temporal adapter can replace the runner.

## 4. Policy engines
* OPA latest release found: v1.23.0 (https://github.com/open-policy-agent/opa/releases, cached 2026-12-02). We run
  OPA as a local sidecar and send structured input over REST.
* Cedar is analysable and AWS uses it in AgentCore Policy; Dogwood adds temporal session conditions
  (https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-core-concepts.md).
* **Decision:** OPA/Rego for configurable business policy (the brief prefers it, it supports batch evaluation needed
  by the digital twin, and custom per-tenant rule modules). Money-safety invariants are **not** delegated to the
  policy engine: they are enforced with PostgreSQL row-level atomic updates and `CHECK` constraints, because a
  policy decision cannot hold a lock.

## 5. Concurrency-safe budgets
Pattern: conditional atomic update
`UPDATE budget_counters SET reserved = reserved + :amt WHERE id = :id AND reserved + committed + :amt <= limit`
inside one transaction for all scopes (intent, agent-day, agent-month, tenant-day, resource refundable balance),
locked in a deterministic order to avoid deadlocks; `CHECK (reserved + committed <= limit)` as defence in depth.
This reserves on *request*, addressing the request-vs-response pitfall AWS describes for Dogwood.

## 6. Tamper evidence
Per-tenant SHA-256 hash chain over canonical JSON (RFC 8785-style: sorted keys, no insignificant whitespace,
integers only for money). A database trigger blocks `UPDATE`/`DELETE` on ledger rows except a constrained
redaction that removes the payload but keeps its digest so the chain still verifies. A privileged DB superuser can
still drop the trigger — documented in SECURITY.md; independent anchoring (e.g. WORM storage) is future work.

## 7. Agentic payments
AP2 mandates (https://cloud.google.com/blog/products/ai-machine-learning/announcing-agents-to-payments-ap2-protocol/)
map naturally onto our `BusinessIntent` (Intent Mandate ≈ delegated authority with limits). Integration is roadmap.

## 8. Threat references
* OWASP AI Agent Security Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/AI_Agent_Security_Cheat_Sheet.html
* Microsoft research on intent-aware protection: https://arxiv.org/pdf/2611.16122 — informs our intent-consistency
  checks, but we deliberately keep enforcement deterministic (typed intent fields), using LLMs only for drafts.
