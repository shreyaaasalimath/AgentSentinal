# Security and Threat Model

> AgentSentinel has **not** had an independent security review or penetration test, and holds no certification.
> Control mappings below are self-assessed. Report vulnerabilities privately to the maintainers; do not open public issues.

## 1. Assets
1. Money movement authority at the payment provider (refunds).
2. Budget/exposure state (reservations, committed totals).
3. Connector credentials (payment, accounting, CRM, support, notifications).
4. Agent credentials and signing keys.
5. Approval decisions and their bindings.
6. Evidence ledger integrity.
7. Tenant business data (customers, orders, tickets — synthetic in this repo).

## 2. Principals
Agents (workload identities), delegating humans, finance approvers, security admins, org owners, auditors,
investigators, read-only viewers, the gateway service, the workflow worker, external providers (webhooks).

## 3. Trust boundaries
See ARCHITECTURE.md §1. Untrusted: agent requests, all LLM output, customer-supplied text, tool/provider responses
(until verified), webhooks (until signature-checked).

## 4. Abuse cases and controls

| # | Threat | Control (implemented unless marked) | Test |
|---|---|---|---|
| T1 | Broken access control / cross-tenant read | tenant id taken only from authenticated context; every repository query filters by tenant; composite FKs | `tests/security/test_tenant_isolation.py` |
| T2 | Prompt injection makes agent issue large refund / change destination | deterministic intent bounds (max amount, allowed actions), Rego hard denies, destination-change forbidden | scenario F |
| T3 | Tool schema manipulation (extra fields, type confusion) | Go `DisallowUnknownFields`, Pydantic `extra=forbid`, strict types, size limits | `tests/security/test_schema_validation.py`, Go tests |
| T4 | Unauthorized tool execution | approved tools per agent + intent allowed actions + policy | security suite |
| T5 | Gateway bypass (agent calls provider directly) | credentials never issued to agents; internal API requires gateway HMAC. **Deployment requirement:** egress policy so agent runtimes cannot reach provider/control-plane internal ports (e.g. NetworkPolicy in `infrastructure/kubernetes`, or OpenShell-style sandbox egress). Actions outside the gateway are *not governed* and are reported as such. | `tests/security/test_internal_api_auth.py` |
| T6 | Credential exposure | secrets only in env/secret store; agent secrets hashed (SHA-256 with server pepper, constant-time compare); never logged; redaction filter in logs | unit tests |
| T7 | Approval replay | approval bound to tenant, agent, intent, logical op, payload digest, policy version, state digest, expiry; single use | scenario E, security suite |
| T8 | Payload modification after approval | digest comparison at execution | scenario E |
| T9 | SSRF via connector config | connector base URLs from server config allowlist only; agents cannot supply URLs | security suite |
| T10 | SQL injection | SQLAlchemy bound parameters only; no string-built SQL with user input | bandit + tests |
| T11 | XSS | React escaping; no `dangerouslySetInnerHTML`; CSP headers from Next.js | e2e |
| T12 | CSRF | SameSite=Lax cookie + double-submit CSRF header on mutating console requests | security suite |
| T13 | Webhook forgery / duplicates | HMAC-SHA256 signature with timestamp tolerance; inbox dedupe by event id | security suite |
| T14 | Race conditions on budgets | atomic conditional updates + CHECK constraints | property + concurrency tests |
| T15 | Resource exhaustion | gateway token-bucket rate limits, body size limits, timeouts, bounded queues; DB pool limits | Go tests |
| T16 | Revoked agent continues | revocation checked in DB on every consequential op; JWT max 15 min | scenario H |
| T17 | Agent self-escalation | agent tokens cannot call any management endpoint; identity/limits only mutable by human admins | security suite |
| T18 | LLM-claimed authority | intent authority only from human/system-created intents; LLM output stored as draft | security suite |
| T19 | Ledger tampering | append-only trigger + hash chain verification. **Not protected against a DB superuser**; no external anchoring yet | ledger tests |
| T20 | Dependency vulnerabilities | `pip-audit` (make test-security, CI), `npm audit` for the console (CI); the Go gateway has no third-party modules | CI |

## 5. Fail-closed behaviour
* OPA unavailable → consequential actions DENY (`POLICY_ENGINE_UNAVAILABLE`).
* Control plane unavailable → gateway returns 503 with DENY.
* Provider state unreadable during TOCTOU revalidation → HOLD.
* Ledger write failure → the whole decision transaction rolls back.

## 6. Standards mapping (self-assessed, no certification claimed)
OWASP Top 10 2021 (A01, A03, A04, A07, A08, A10), OWASP API Security Top 10 2023 (API1 BOLA, API4 resource consumption,
API5 function-level authz), OWASP AI Agent Security Cheat Sheet, NIST SP 800-218 SSDF (PW.4, PW.7, PW.8, RV.1).
Details in `docs/architecture/CONTROL_MAPPING.md`.

## 7. Encryption
In transit: TLS is expected at the ingress in real deployments; the local demo uses plain HTTP on localhost only.
At rest: relies on volume/database encryption in deployment; connector secrets are referenced by env/secret-manager
name and are not stored in the database.
