# Architecture Decision Log

Each decision states the objective it serves (from the brief: prevent financial damage, maintain consistency,
verify outcomes, enable recovery, simplify deployment, demonstrate value).

## D-001 Python/FastAPI control plane, Go gateway, Next.js console
*Serves: simplify deployment, verify outcomes.* Brief's preferred stack. The transaction engine stays in Python next to
SQLAlchemy so that reservations, state transitions and outbox writes share one DB transaction. Go is used only for
the agent-facing edge (auth, validation, rate limiting, MCP), where a small static binary and low latency matter.

## D-002 PostgreSQL is the source of truth for money state
*Serves: prevent financial damage.* Budgets and refundable balances are rows updated with conditional atomic `UPDATE`
plus `CHECK` constraints. Policy engines cannot hold locks, so they never own money invariants.

## D-003 OPA (Rego) for configurable policy; fail closed
*Serves: prevent damage, demonstrate value (digital twin).* Tenant policy = versioned parameters + optional custom
deny module in a tenant-scoped package. Batch evaluation supports historical replay. If OPA is unavailable,
consequential actions are denied (`POLICY_ENGINE_UNAVAILABLE`); reads are unaffected.

## D-004 PostgreSQL-backed durable workflow runner instead of Temporal (v0)
*Serves: simplify deployment, enable recovery.* Job table with leases (`FOR UPDATE SKIP LOCKED`), step journal,
attempts recorded before external calls, outbox. Fewer moving parts on a laptop and transactional coupling with
reservations. Trade-off: no Temporal UI/history replay; we provide our own timeline. Revisit if workflows exceed
~10 steps or need long timers at scale.

## D-005 No Redis in v0
*Serves: simplify deployment.* Rate limiting is per-gateway-instance token buckets in Go memory; idempotency and
budgets must be durable so they live in Postgres. Redis becomes justified with multiple gateway replicas (shared
rate limits). Documented in KNOWN_LIMITATIONS.

## D-006 Logical operation identity is derived by AgentSentinel, not by the agent
*Serves: prevent damage.* `refund:{intent_id}:{payment_id}`. Agent request ids only dedupe transport retries. A
retry with a new request id or mutated parameters resolves to the same logical operation.

## D-007 Provider idempotency key = `as_op_<operation uuid>`; re-send only inside provider window and only after a negative authoritative lookup
*Serves: prevent damage, verify outcomes.* Stripe v1 expires keys after ≥24h.

## D-008 Agents authenticate with client credentials exchanged for 15-minute Ed25519 JWTs
*Serves: prevent damage.* Gateway verifies locally via JWKS; control plane re-checks revocation in DB per operation.

## D-009 Reservations happen after authorisation, atomically with it
*Serves: prevent damage.* For ALLOW, authorise + reserve in one transaction. For approvals, reservation is attempted at
approval time; if budget is gone by then the approval cannot authorise (HOLD with `BUDGET_EXHAUSTED_AT_RESERVATION`).

## D-010 Ledger hash chain per tenant with digest-preserving redaction
*Serves: verify outcomes.* Redaction removes payloads but keeps the payload digest so verification still passes.
Not immutable against a DB superuser — disclosed.

## D-011 LLMs are optional and untrusted
*Serves: prevent damage.* Model output only ever produces *drafts* (intent proposals, policy drafts, summaries) that a
human or deterministic validator must accept. A deterministic offline provider is the default so the product runs
without paid APIs.

## D-012 Local simulators for every enterprise system; real adapters labelled by verification level
*Serves: simplify deployment, honesty.* Labels: `local_simulator`, `implemented_externally_untested`,
`sandbox_verified`, `production_validated`.

## D-013 Session auth for console via signed cookie + CSRF double-submit
*Serves: security.* Avoids storing tokens in JS-accessible storage.

## D-014 Database transaction commits before the HTTP response is sent
*Serves: correctness.* Current FastAPI runs the exit code of `yield` dependencies after the response by default. That
let a client observe a response (e.g. login) before its writes were committed, producing intermittent 401s for the
next request. All routes now use `Depends(get_db, scope="function")`. Regression test:
`tests/security/test_auth.py::test_session_is_usable_immediately_after_login`.

## D-015 Console fetches data in the browser through a same-origin rewrite
*Serves: security, simplicity.* Next.js rewrites `/api/*` to the control plane, so the session cookie stays
first-party and HttpOnly, CSRF works with the double-submit header, and no server component needs to forward cookies.
Every page renders live API data; there are no static demo datasets in the frontend.

## D-016 Benchmark baselines are built to be reasonable, not strawmen
*Serves: honest evaluation.* Baseline A already uses provider idempotency keys per tool call and retries with the same
key; baseline B adds identity, revocation, allow-lists, a per-call cap and a static approval threshold. Scenario
categories where baselines are expected to match AgentSentinel are kept in the corpus and reported as parity.
See `docs/evaluation/METHODOLOGY.md`.
