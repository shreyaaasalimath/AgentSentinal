# Forward-deployed engineering: pilot playbook

Goal of a pilot: one production agent doing refunds (or credits) through AgentSentinel in **shadow mode** for two
weeks, then **enforce** for a bounded segment, with an agreed evidence pack at the end.

## Week 0: discovery (half a day with the customer)
* Map the refund path today: who decides, which systems change (PSP, ERP/GL, CRM, helpdesk, email), in what order.
* Collect real limits: approval threshold, daily/monthly caps, VIP rules, refund reasons allowed, destination policy.
* Identify identifiers: order id, payment id, customer id, ticket id; where each is authoritative.
* Agree success metrics before any data flows: decisions per day, false-positive rate on legitimate refunds,
  approval workload, unknown outcomes reconciled, zero duplicate refunds.
* Security review pack: `SECURITY.md`, `docs/architecture/CONTROL_MAPPING.md`, `KNOWN_LIMITATIONS.md`.

## Week 1: connect in shadow mode
1. Deploy (Helm chart or Compose in their VPC). Postgres is theirs or managed.
2. Configure connectors with read-only credentials first (`docs/guides/CONNECTORS.md`). Write access is added only for
   the systems in scope after contract tests pass in their sandbox.
3. Register the agent, issue credentials, route its refund tool through the gateway (SDK or MCP bridge).
4. Set tenant mode to `shadow`. Every decision is recorded; nothing is blocked.
5. Load 60–90 days of historical refunds as a twin dataset and run the twin on their current written policy.

## Week 2: tune
* Review shadow decisions daily with the finance owner: which `DENY`/`REQUIRE_APPROVAL` were right, which were noise.
* Adjust parameters, re-run the twin, publish with separation of duties.
* Run fault drills in their sandbox: provider timeout, accounting outage, worker restart. Show the recovery queue.

## Week 3+: enforce for a segment
* Switch the agent to `enforce` via `mode_override` for one region/segment; keep the rest in shadow.
* Daily: unknown outcomes, recovery queue, approvals SLA. Weekly: ledger verification and evidence export.

## Exit report (template)
Volume governed, decisions by outcome, approvals and median time to decision, unknown outcomes and how each was
resolved, incidents (with replay links), twin results for the final policy, open limitations. Prevented exposure is
reported as "requested amount denied by policy", never as savings.
