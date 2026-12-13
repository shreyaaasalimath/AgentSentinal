# Connectors: simulators today, real systems later

## What runs today
Every demo, test and benchmark uses the local simulators in `packages/connectors/agentsentinel_connectors/sandbox`
(payments, accounting, CRM, support desk, notifications, commerce). They implement the behaviours that matter for
integrity: idempotency keys with a retention window, lookup by metadata, injected faults (timeouts after commit, 5xx,
latency, outages) and a ground-truth endpoint used by tests to check what really happened.

Verification levels shown in the console:

| Level | Meaning |
|---|---|
| `local_simulator` | Exercised end to end in this repository against the bundled simulator. |
| `implemented_externally_untested` | Adapter written against the vendor's public API docs; never run against the vendor. |
| `sandbox_verified` | (none yet) Contract tests passed against the vendor's sandbox/test mode. |
| `production_verified` | (none yet) Running with a design partner under monitoring. |

## Adapters written but not verified
`packages/connectors/agentsentinel_connectors/external.py`: Stripe refunds (test-mode keys only, live keys refused),
Slack `chat.postMessage`, Zendesk tickets, Salesforce sObjects, GitHub issue comments. Sources and access dates are in
the module docstring.

## How to bring Stripe online (test mode)
1. Create a Stripe test-mode restricted key with Refunds write and PaymentIntents read only.
2. Put it in your secret manager or environment, for example `AS_STRIPE_SECRET_KEY=sk_test_...`. Never paste it into
   the console; the console only accepts the secret's *name* (`PUT /api/connectors/config` refuses values that look
   like keys).
3. Write the contract tests for the adapter against Stripe test mode: refund with an idempotency key, replay with the
   same key, reconcile (lookup) of a refund by `metadata[as_op_id]`, behaviour after a simulated timeout. Mirror
   `tests/integration/test_scenarios.py::test_B_*` and `test_L_*`.
4. When they pass, register the adapter in `registry.py` for tenants whose `connector_configs.implementation` is
   `stripe`, and change its declared verification level to `sandbox_verified`. In v0 the stored configuration is
   recorded but not yet read by the runtime registry; this step is the missing wiring.
5. Map your order and payment identifiers in the commerce connector so the simulator can be retired for that tenant.

The same pattern applies to Zendesk (ticket resolution after verified refund), Salesforce (customer note), Slack
(internal notification) and your accounting system. Keep the simulator connectors in CI so integrity tests do not
depend on vendor availability.

## Writing a new connector
Implement `Connector` from `base.py`: `declaration` (actions, reads/writes, preconditions, reversibility,
compensation, idempotency mechanism, evidence max age), `read_state`, `execute`, `reconcile` (find an effect by our
operation id) and `verify`. `reconcile` is what makes unknown outcomes recoverable; a connector without it can only be
used with `REQUIRE_RECONCILIATION` by a human after timeouts.
