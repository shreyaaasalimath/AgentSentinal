# Roadmap

## Now (v0, this repository)
Refund vertical end-to-end on local simulators: intents, gateway, policy, simulation, atomic reservations, approvals,
durable execution with unknown-outcome reconciliation, saga + repair, ledger, policy twin, replay, console.

## Next
- Sandbox-verify the Stripe adapter with test keys; Zendesk/Slack sandbox verification.
- External ledger anchoring (object-lock storage or a transparency log) for tamper-resistance beyond the DB.
- SSO (OIDC/SAML) and SCIM for the console.
- Per-tenant OPA bundles signed and served from object storage; policy decision logs streamed to SIEM.
- More verticals: vendor payouts (AP automation), subscription changes, travel re-booking.
- HA deployment guide (Postgres HA, multiple workers/gateways), chaos tests in CI.

## Later
- Learned risk models trained per tenant with explicit opt-in; cross-tenant signals only with consent.
- Formal verification of the operation state machine (TLA+ model of reservation + reconciliation).
