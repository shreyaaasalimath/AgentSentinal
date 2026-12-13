# Changelog

## 0.1.0 (unreleased)
First end-to-end build of the refund vertical.

* Control plane (FastAPI): agent identity passport, business intents, decision pipeline, approvals with payload/policy/
  state binding, recovery and reconciliation, policy lifecycle with separation of duties, policy twin, incident replay,
  hash-chained ledger, RBAC, test-mode billing, privacy requests.
* Transaction engine: logical operations, atomic budget reservations, risk engine, fail-closed OPA evaluation.
* Workflow: PostgreSQL job worker (SKIP LOCKED leases), refund saga with repair, unknown-outcome reconciler.
* Go gateway: REST and MCP (Streamable HTTP), EdDSA JWT via JWKS, strict JSON, per-agent rate limits.
* SDKs: Python, TypeScript, MCP stdio bridge; examples.
* Console: 29 routes on live API data.
* Benchmark lab: 108 scenarios against an unprotected agent, a permission-only gateway and AgentSentinel.
* Deployment: Dockerfiles, Compose, Helm chart, Terraform (AWS prerequisites), GitHub Actions CI.
* Fixed: database session commit now happens before the response is sent (read-after-write race on login).
