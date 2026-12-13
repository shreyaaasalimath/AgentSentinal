# Talking about AgentSentinel in interviews

Everything below is backed by code, tests or reports in this repository. When a number is quoted, it comes from
`reports/` and should be cited as "measured on a 4-vCPU dev container against local simulators".

## 30-second version
"Companies want AI agents to issue refunds, but agents retry, get prompt-injected and run concurrently, and payment
APIs time out after committing. I built AgentSentinel, a control plane that sits between agents and payment, accounting,
CRM and support systems. It decides each action against a business intent and versioned OPA policy, reserves budget
atomically in Postgres, executes once in business terms using stable idempotency keys and provider lookups instead of
blind retries, and keeps the downstream systems consistent with a saga. In a benchmark of 108 fault scenarios, an
unprotected agent and a permission-only gateway both produced duplicate or excess refunds; AgentSentinel produced none."
(Check the final numbers in `reports/evaluation/REPORT.md` before saying the last sentence.)

## Two-minute architecture walk-through
1. **Go gateway**: verifies a 15-minute Ed25519 agent token against JWKS, rejects malformed JSON strictly, rate-limits
   per agent, speaks REST and MCP, signs the internal call with HMAC. Fails closed (503 + DENY) if the control plane
   is down.
2. **Transaction engine (Python/FastAPI)**: canonical action envelope → identity and revocation check (DB, every
   call) → intent bounds → impact simulation from live provider state → risk → OPA → decision. ALLOW reserves budget
   atomically in the same transaction.
3. **Durable executor and worker**: Postgres job table with `SKIP LOCKED` leases. Provider call with key
   `as_op_<operation id>`. Timeouts and 5xx become `OUTCOME_UNKNOWN`, never "failed". The reconciler looks the effect
   up by metadata; re-sends only with the same key, inside the provider's key window, at most 3 times, then a human.
4. **Saga**: refund → journal entry → CRM note → notification → ticket. Ticket and notification are gated on the
   verified refund. Repair re-runs failed steps without touching the refund.
5. **Evidence**: per-tenant hash-chained ledger, approvals bound to payload/policy/state digests, replay without side
   effects, policy twin over historical data.

## Deep dives you should be ready for

**"How do you guarantee no duplicate refunds?"** I don't claim exactly-once; I say "no duplicate effects per logical
operation under these assumptions". One logical key per business action (`refund:{intent}:{payment}`), unique in
Postgres; one provider idempotency key per operation; unknown outcomes are reconciled by lookup before any re-send;
re-sends reuse the key and stop before the provider's key retention window ends. Test: scenario B (timeout after
commit) and L (worker frozen right after the provider call).

**"Two agents spend the same budget at the same time."** Budget counters are rows with a CHECK constraint
`reserved + committed <= limit`, updated with a conditional `UPDATE ... WHERE reserved + committed + :amt <= limit`.
No read-modify-write in Python. Scenario D runs 16 concurrent refunds; a Hypothesis property test hammers the counter.

**"What stops a prompt-injected agent?"** The agent cannot create its own authority. Intents come from a human or
the support desk via an integration key; the agent can only act inside them. Destination changes are a hard deny.
LLM output in the product is always a proposal. Scenario F.

**"Why Postgres and not Temporal/Kafka?"** Fewer moving parts for a first deployment, transactional coupling between
decision, reservation, ledger and outbox. The executor sits behind an interface so Temporal can replace it (DECISIONS
D-004).

**A bug I found.** The FastAPI database dependency committed *after* the response was sent (the default dependency
scope in current FastAPI). Under load, a client that logged in and immediately called the next endpoint sometimes got
401 because the session row was not committed yet. It surfaced as a crash in the benchmark harness. Fix: scope the
DB dependency to the function so the commit happens before the response, plus a regression test.

**Trade-offs and limits** (say these before you're asked): ledger is tamper-evident, not tamper-proof against a DB
superuser; external connectors are untested against real vendors; single-region; rule-based risk; p95 < 50 ms decision
latency is a target and the measured numbers are in `reports/benchmarks`.

## Likely questions
* *What would you build next?* Sandbox-verify Stripe, external ledger anchoring, SSO, a second vertical (vendor
  payouts), HA testing.
* *Who buys this?* Heads of support operations and finance at companies putting agents on refunds and credits; the
  security team is the gatekeeper. See `docs/research/MARKET_GAP.md`.
* *How is it different from an MCP gateway or agent permission tool?* Those answer "may this agent call this tool?".
  AgentSentinel answers "should this business transaction happen, did it happen exactly once, and are all systems
  consistent afterwards?". The benchmark's permission-only baseline shows the gap concretely.
