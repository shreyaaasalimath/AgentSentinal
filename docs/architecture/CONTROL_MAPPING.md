# Control mapping (self-assessed)

This maps AgentSentinel controls to public frameworks so a security reviewer can find the evidence quickly.
It is a self-assessment by the builders. **No certification, audit or third-party attestation has been performed.**

| Framework item | What it asks | AgentSentinel control | Evidence in this repo |
|---|---|---|---|
| OWASP Top 10 2021 A01 Broken Access Control | Enforce authorization server-side | Tenant id from the authenticated session or agent token only; every query filters by tenant; RBAC permission checks per route (`apps/api/agentsentinel_api/deps.py`) | `tests/security/test_tenant_isolation.py`, `tests/security/test_rbac.py`, scenario I |
| A03 Injection | Parameterized queries, input validation | SQLAlchemy bound parameters; Pydantic `extra=forbid` envelopes; Go strict JSON decoder (duplicate keys, unknown fields, trailing data, 64 KB cap) | `tests/security/test_schema_validation.py`, `services/gateway/internal/gw/gw_test.go`, bandit |
| A04 Insecure Design | Threat modelling, secure patterns | Threat model in `SECURITY.md`; fail-closed policy evaluation; approval binding; reservation-before-execution | `SECURITY.md`, scenarios A–M |
| A07 Identification and Authentication Failures | Strong session and credential handling | Argon2 password hashes; opaque session tokens stored hashed; agent client secrets peppered and hashed; 15-minute EdDSA agent tokens; revocation checked per request | scenario H, `tests/security/test_auth.py` |
| A08 Software and Data Integrity Failures | Integrity of data and updates | Hash-chained, append-only ledger (DB trigger) with verification endpoint; approvals bound to payload/policy/state digests | `tests/unit/test_core.py`, ledger verify, scenario E/E2 |
| A10 SSRF | Do not fetch attacker-supplied URLs | Connector base URLs come from server configuration; agents and tenants cannot supply provider URLs; custom Rego compiled with network builtins disallowed | `tests/security/test_ssrf_and_secrets.py` |
| OWASP API Security 2023 API1 BOLA | Object-level authorization | Every object fetched by (tenant_id, id); 404 rather than 403 across tenants to avoid existence leaks | `tests/security/test_tenant_isolation.py` |
| API4 Unrestricted Resource Consumption | Rate and size limits | Gateway per-agent token bucket; request size caps; pagination limits; DB pool limits | Go tests |
| API5 Broken Function Level Authorization | Role checks on management functions | Agent tokens cannot call console/management routes; console routes require role permissions; separation of duties on policy publish and approvals | `tests/security/test_rbac.py`, scenario J |
| OWASP AI Agent Security Cheat Sheet: least privilege tools | Agents get only needed tools | Per-agent approved tools ∩ intent allowed actions ∩ policy | scenario M, `tests/security/test_rbac.py` |
| AI Agent: human in the loop for high-impact actions | Approval for irreversible / high value | Policy routes > threshold and irreversible actions to approval; approver ≠ requester | scenarios E, E2, M |
| AI Agent: treat model output as untrusted | Do not let the model grant authority | LLM output is only ever a proposal (`trust: untrusted_proposal`); intents are created by human or system principals; injection signals raise risk | scenario F, `packages/ai` |
| AI Agent: audit and monitoring | Record agent actions | Ledger events for every decision, approval, execution attempt, receipt and policy change; Prometheus metrics | `/api/ledger`, `/metrics` |
| NIST SP 800-218 SSDF PW.4 | Reuse well-secured software | Mature dependencies only (FastAPI, SQLAlchemy, OPA, Go stdlib); licenses reviewed in `docs/research/OPEN_SOURCE_AUDIT.md` | `docs/LICENSING.md` |
| SSDF PW.7 | Review and analyse code | ruff, bandit, go vet in CI | `.github/workflows/ci.yml` |
| SSDF PW.8 | Test executable code | unit, property, scenario, security and Go tests in CI | `make verify` |
| SSDF RV.1 | Identify vulnerabilities continuously | pip-audit and npm audit in CI | `.github/workflows/ci.yml` |

Gaps a reviewer should know about are listed in `KNOWN_LIMITATIONS.md` (ledger is tamper-evident, not tamper-proof
against a database superuser; no external pen test; no SOC 2 or similar).
