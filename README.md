# AgentSentinel

**AI transaction integrity infrastructure. Let AI act. Keep the business in control.**

AgentSentinel sits between AI agents and the systems that move money. When an agent wants to refund a customer, it
calls AgentSentinel instead of the payment API. AgentSentinel then:

1. **Decides** whether the action may run, using the business intent a human or trusted system authorized, versioned
   OPA policy, cumulative budgets and a risk score (`ALLOW`, `DENY`, `REQUIRE_APPROVAL`, `HOLD`, `REQUIRE_RECONCILIATION`).
2. **Simulates** the business impact first: money out, records changed, reversibility, dependencies, confidence.
3. **Reserves** budget atomically in PostgreSQL, so concurrent agents cannot jointly exceed a limit.
4. **Executes once in business terms**: one logical operation per business action, a stable provider idempotency key,
   and no blind retries. An unknown outcome (for example a timeout after the provider committed) is reconciled by
   looking the operation up at the provider.
5. **Keeps systems consistent**: refund, journal entry, CRM note, customer notification and ticket resolution run as a
   durable saga. The ticket is never closed and the customer is never told "refunded" before the refund is verified.
6. **Proves what happened** in a per-tenant, hash-chained evidence ledger, and lets you replay incidents without side
   effects.
7. **Tests policy changes on history** with a policy digital twin before they are published.

The first vertical is autonomous customer refunds, demonstrated on a synthetic e-commerce tenant (Acme Commerce, USD)
and a travel tenant (Lumen Travel, EUR). **All data is synthetic and all providers are local simulators. No real money
moves.**

## Quick start

Requirements: Docker, Python 3.12+ with [uv](https://docs.astral.sh/uv/), Go 1.24, Node 22.

```bash
make setup     # Python deps, Postgres + OPA containers, migrations
make dev       # providers :8090, API :8000, worker, gateway :8080 (if built)
bash scripts/gateway-restart.sh   # build and start the Go gateway
make seed      # synthetic tenants, users, agents, policies, history
(cd apps/web && npm ci && npx next build && npx next start -p 3000)
```

Open http://127.0.0.1:3000 and sign in as `owner@acme.example.com`. The demo password is written to
`.secrets/demo_credentials.json` by `make seed` (default `AgentSentinel-demo-2026!`, override with `AS_DEMO_PASSWORD`).
Other seeded roles: `security.admin@`, `finance.approver@`, `developer@`, `incident.investigator@`, `auditor@`,
`viewer@` (same domain).

Everything runs in containers too: `docker compose --profile app up --build`.

## Try it

```bash
make demo                    # narrated scenarios A-M, each checked against provider ground truth
make test                    # unit + Rego + scenario + property tests
make test-security           # tenant isolation, RBAC, CSRF, gateway forgery, schema, SSRF, secret exposure
make evaluate                # benchmark lab: 108 scenarios x 3 systems
python examples/python/refund_agent.py
```

## Where things are

| Path | What |
|---|---|
| `apps/api` | FastAPI control plane: identity, intents, decisions, approvals, recovery, ledger, policy lifecycle, billing (test mode) |
| `apps/web` | Next.js console (29 routes, all on live API data) |
| `services/gateway` | Go execution gateway: REST + MCP (Streamable HTTP), EdDSA token verification, strict JSON, rate limits, fail-closed |
| `services/transaction-engine` | Decision pipeline, logical operations, budgets and reservations, risk |
| `services/simulator` | Business impact simulator, dependency graph, policy digital twin |
| `services/workflow` | Durable executor, refund saga, reconciler, PostgreSQL job worker |
| `packages/policy` | Rego policies, templates, OPA client |
| `packages/connectors` | Connector framework, local simulators, external adapters (unverified, see below) |
| `packages/sdk-python`, `packages/sdk-typescript`, `packages/mcp` | SDKs and an MCP stdio bridge |
| `packages/evaluation` | Benchmark lab (baselines and scenario corpus) |
| `infrastructure` | Dockerfiles, Helm chart, Terraform (AWS prerequisites) |
| `docs` | Research, architecture, evaluation, business, FDE, runbooks, guides |

Start with [ARCHITECTURE.md](ARCHITECTURE.md), [SECURITY.md](SECURITY.md), [DECISIONS.md](DECISIONS.md) and
[KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md). Current status and test results are in [BUILD_STATUS.md](BUILD_STATUS.md).

## What is and is not claimed

* Duplicate external effects are prevented by design and by test against the bundled simulators. Exactly-once
  execution across external APIs is **not** claimed; it depends on each provider's idempotency guarantees.
* The ledger is tamper-evident, not tamper-proof against a database superuser.
* External adapters (Stripe, Slack, Zendesk, Salesforce, GitHub) are written against public API documentation and have
  **not** been run against the real services. Configure them later as described in `docs/guides/CONNECTORS.md`.
* Latency figures appear only in `reports/` with their raw data. The p95 < 50 ms decision target is a target.
* No certification (SOC 2, ISO 27001, PCI) exists. Card data is never stored or handled.

## License

Proprietary. See [LICENSE](LICENSE) and [docs/LICENSING.md](docs/LICENSING.md) for third-party components.
