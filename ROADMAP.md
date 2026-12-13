# Roadmap

## Now (v0, this repository)
Refund vertical end-to-end on local simulators: intents, gateway, policy, simulation, atomic reservations, approvals,
durable execution with unknown-outcome reconciliation, saga + repair, ledger, policy twin, replay, console.

## Next
- Hit the p95 < 50 ms decision target: async I/O, ledger append off the request path (batched per tenant),
  profiling under load on separated hosts.
- Wire stored connector configuration into the runtime; JWKS with multiple active keys for zero-downtime rotation.
- Lint/validate Helm and Terraform in CI; deploy to a test cluster.
- Let agents re-plan after a DENY with a reason code (closes the injection_inflation false blocks).
- Sandbox-verify the Stripe adapter with test keys; Zendesk/Slack sandbox verification.
- External ledger anchoring (object-lock storage or a transparency log) for tamper-resistance beyond the DB.
- SSO (OIDC/SAML) and SCIM for the console.
- Per-tenant OPA bundles signed and served from object storage; policy decision logs streamed to SIEM.
- More verticals: vendor payouts (AP automation), subscription changes, travel re-booking.
- HA deployment guide (Postgres HA, multiple workers/gateways), chaos tests in CI.

## Later
- Learned risk models trained per tenant with explicit opt-in; cross-tenant signals only with consent.
- Formal verification of the operation state machine (TLA+ model of reservation + reconciliation).
