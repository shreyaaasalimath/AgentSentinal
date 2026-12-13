# AgentSentinel Architecture

AgentSentinel is a transaction-integrity control plane that sits between autonomous AI agents and the enterprise
systems they change. The first supported vertical is **autonomous customer refunds**.

## 1. Components and trust boundaries

```mermaid
flowchart LR
  subgraph Untrusted["Untrusted zone"]
    AG[AI agent / LLM runtime]
    CUST[Customer messages, tickets, documents]
  end
  subgraph Edge["Enforcement edge"]
    GW[Go execution gateway :8080<br/>authn · schema · rate limit · MCP · fail-closed]
  end
  subgraph CP["AgentSentinel control plane (trusted)"]
    API[FastAPI control plane :8000<br/>identity · intents · transaction engine · approvals · simulator · twin]
    WK[Workflow worker<br/>durable saga · reconciler · outbox dispatcher]
    OPA[(OPA :8181<br/>versioned Rego)]
    PG[(PostgreSQL 16<br/>state · reservations · ledger · outbox)]
  end
  subgraph Ent["Enterprise systems (credentials only here)"]
    PAY[Payment provider]
    ACC[Accounting]
    CRM[CRM]
    SUP[Support desk]
    NOTE[Notifications]
  end
  WEB[Next.js console :3000] -->|user session + CSRF| API
  CUST -. data only .-> AG
  AG -->|short-lived agent JWT| GW
  GW -->|HMAC-signed internal call| API
  API --> OPA
  API --> PG
  WK --> PG
  WK -->|connector creds| PAY & ACC & CRM & SUP & NOTE
  API -->|read-only state for simulation / TOCTOU revalidation| PAY & ACC & CRM & SUP
```

Trust boundaries:
1. **Agent ↔ gateway.** Everything the agent sends is untrusted, including any claimed authority. Identity comes only
   from a verified, short-lived JWT (Ed25519) issued to an agent credential.
2. **Gateway ↔ control plane.** Internal endpoints require an HMAC signature from the gateway's service key, and
   carry the verified agent claims. The control plane re-checks agent and credential status in the database for every
   consequential operation (revocation is immediate).
3. **Control plane ↔ enterprise systems.** Only the worker and the API hold connector credentials. Agents never see
   them. In a real deployment, network policy must prevent agents from reaching enterprise APIs directly (see
   SECURITY.md §Gateway bypass).
4. **Humans ↔ console.** Cookie session (HttpOnly, SameSite=Lax) + double-submit CSRF token, RBAC per tenant.

## 2. The refund transaction vertical

```mermaid
sequenceDiagram
  participant A as Agent
  participant G as Gateway
  participant E as Transaction engine (API)
  participant P as OPA
  participant D as Postgres
  participant W as Worker
  participant S as Payment provider
  A->>G: POST /v1/actions {payment.refund, intent, amount, request_id}
  G->>E: signed internal call + agent claims
  E->>D: inbox dedupe (agent, request_id, digest)
  E->>D: resolve logical op key = refund:{intent}:{payment}
  alt existing logical op
    E-->>A: same op (or CONFLICT if payload digest differs)
  end
  E->>S: read authoritative payment state (TOCTOU snapshot)
  E->>E: simulate effects, risk factors
  E->>P: evaluate policy version N
  E->>D: one tx: insert op, decision, reservations (intent, agent-day, agent-month, tenant-day, payment balance), outbox job, ledger events
  E-->>A: ALLOW (op id) / REQUIRE_APPROVAL / DENY / HOLD / REQUIRE_RECONCILIATION
  W->>D: claim job (SKIP LOCKED lease)
  W->>D: revalidate approval binding + state digest; record attempt STARTED (committed before call)
  W->>S: create refund (Idempotency-Key = as_op_<id>, metadata.as_op_id)
  alt success
    W->>S: GET refund → verify amount/payment/status
    W->>D: VERIFIED → commit reservations → COMMITTED; enqueue accounting/CRM/ticket/notify
  else timeout / 5xx / crash
    W->>D: OUTCOME_UNKNOWN (reservation kept)
    W->>S: reconcile: find refund by metadata.as_op_id
    W->>D: VERIFIED, or safe re-send with same key inside window, or MANUAL_RECONCILIATION_REQUIRED
  end
```

### Operation state machine
`PROPOSED → VALIDATED → SIMULATED → (PENDING_APPROVAL →) AUTHORIZED → RESERVED → EXECUTING →
(OUTCOME_UNKNOWN →) VERIFIED → COMMITTED`, with terminal/side states `FAILED`, `DENIED`, `CANCELLED`,
`EXPIRED`, `COMPENSATING`, `COMPENSATED`, `COMPENSATION_FAILED`, `MANUAL_RECONCILIATION_REQUIRED`.
Allowed transitions are a static table in `packages/core/agentsentinel_core/state_machine.py`; every transition is
written with optimistic concurrency (`version` column) and journalled in `operation_transitions`.

### Money invariants and where they are enforced
| Invariant | Enforcement |
|---|---|
| refund ≤ captured, Σrefunds ≤ refundable | `exposure_counters` row per payment with `CHECK(reserved+committed <= limit)` + conditional atomic update; revalidated against provider state before execution |
| no duplicate financial effect per logical op | `UNIQUE(tenant_id, logical_key)` on operations; provider idempotency key derived from op id; reconciliation before any re-send |
| > $500 requires approval | Rego policy (`approval_threshold_minor`, versioned) |
| daily/monthly agent budgets, tenant daily budget | `budget_counters` rows, atomic reservation in one tx, deterministic lock order |
| agents cannot change payment destinations | Rego hard deny + action not exposed by connectors to agents |
| no self-approval | approvals require a human user session with `finance_approver`; agents have no user identity; optional SoD (approver ≠ intent principal) |
| accounting entries reference verified payments | accounting step only enqueued after `VERIFIED`; direct agent calls checked against op state |
| ticket not resolved while outcome unverified | invariant check on `support.update_ticket` with status=resolved |
| notifications reflect verified outcome | notification body generated by the platform from verified state; agent-supplied text is not used for amounts |
| cross-tenant isolation | every query scoped by `tenant_id` from authenticated context; composite FKs; tests in `tests/security` |
| revoked credentials can't authorise | credential + agent status re-read inside the decision transaction |
| payload change invalidates approval | approval bound to payload digest, policy version, state digest, expiry; checked at execution |

## 3. Modules
| Path | Responsibility |
|---|---|
| `packages/core` | SQLAlchemy models, settings, canonical JSON + hashing, state machine, ledger, crypto |
| `packages/contracts` | Pydantic models for the canonical action envelope, decisions, intents (exported as JSON Schema for Go/TS) |
| `packages/policy` | Rego modules, policy templates, OPA client, policy tests |
| `packages/connectors` | Connector interface, effect-model declarations, local simulators for payment/accounting/CRM/support/notifications, Stripe adapter (externally untested) |
| `services/transaction-engine` | Decision pipeline, idempotency, reservations, approvals binding |
| `services/simulator` | Business impact simulation, dependency graph traversal |
| `services/workflow` | Durable saga runner, reconciler, outbox dispatcher, recovery |
| `apps/api` | FastAPI app: console API, internal gateway API, auth |
| `services/gateway` | Go execution gateway (REST + MCP) |
| `apps/web` | Next.js console |
| `packages/evaluation` | Benchmark lab (baselines A/B vs AgentSentinel), scenario library |

## 4. Data architecture
See `docs/architecture/DATABASE.md` (generated from models) for every table. Key ideas:
* every business table carries `tenant_id`; child tables use composite FKs `(tenant_id, id)` so a row can never point
  at another tenant's parent;
* money is `BIGINT` minor units + ISO currency; no floats anywhere in money paths;
* the evidence ledger is append-only (trigger-enforced) and hash-chained per tenant;
* transactional outbox (`outbox_events`) and inbox (`inbox_messages`) give at-least-once processing with dedupe;
* the dependency graph lives in `graph_nodes`/`graph_edges` and is traversed with recursive CTEs.

## 5. Modes
Per tenant (and overridable per agent): **enforce** (decisions applied), **shadow** (decision recorded, action
executed as a permission-only gateway would — for rollout measurement), **simulate** (decision + simulation only,
nothing executed).

## 6. Console and SDK surfaces
* **Console** (`apps/web`, Next.js 16): 29 routes. Operate (overview, operations, approvals, recovery, intents, exposure),
  Govern (agents, policies, twin, simulator, dependency graph, connectors), Investigate (incidents with replay, evidence
  ledger), Organization (settings incl. emergency stop and privacy requests, team, test-mode billing, developers,
  onboarding). Pages fetch live data from the API through a same-origin rewrite (D-015).
* **Agent surfaces**: REST `/v1/actions`, `/v1/operations/{id}`, `/v1/tools`; MCP Streamable HTTP at `/mcp`; Python and
  TypeScript SDKs (safe retries with a stable `request_id`); MCP stdio bridge for local MCP clients.

## 7. Deployment
* Local: `make setup dev seed` (Postgres and OPA in Docker; Python services and gateway as processes).
* Containers: `docker compose --profile app up --build` (images from `infrastructure/docker/python.Dockerfile`,
  `services/gateway/Dockerfile`, `apps/web/Dockerfile`).
* Kubernetes: `infrastructure/kubernetes/helm/agentsentinel` (API with migration init container, worker, gateway, web,
  OPA, optional simulators; non-root, read-only root FS, NetworkPolicy for OPA, PDB). External PostgreSQL.
* AWS prerequisites: `infrastructure/terraform/aws` (ECR, encrypted Multi-AZ RDS PostgreSQL, Secrets Manager).
* CI: `.github/workflows/ci.yml` (lint, Rego, unit/scenario/property/security tests, Go, web build, images).
