# Defensibility (honest assessment)

**Nothing below is an established advantage.** AgentSentinel has no customers, no deployments and no proprietary
data today. This document describes *how* an advantage could accumulate.

## What is easy to copy
* Per-call policy checks, agent registries, prompt-injection filters — commoditised.
* Session running totals — AWS Dogwood already ships them as open source.
* Our code: a competent team could rebuild the core state machine in months.

## What could compound with deployments (foundations implemented in this repo)
| Asset | Foundation in repo | Why it could compound |
|---|---|---|
| Connector capability registry with verified effect models | `packages/connectors/agentsentinel_connectors/registry.py` (versioned declarations; verification status per connector) | Each PSP/ERP/CRM integration that is sandbox- or production-verified is reusable for the next customer. |
| Transaction failure scenario library | `packages/evaluation/scenarios/` (100+ synthetic scenarios) | Real incidents (anonymised, authorised) become regression tests no newcomer has. |
| Industry invariant templates | `packages/policy/templates/` | Fintech/e-commerce refund invariants become configuration, cutting deployment time. |
| Policy regression library | `policy_test_cases` table + digital twin replay | Customers' policy changes are tested against history before publishing. |
| Deployment templates | `infrastructure/`, `docs/fde/` | Faster pilots. |

## Conditions for this to become a moat
1. Design partners allow anonymised failure patterns to be shared (contractual consent; never cross-tenant raw data).
2. Connector models are verified against real sandboxes, then production, and the verification level is shown.
3. We become the system of record for *agent-initiated financial operations* (evidence ledger), which raises
   switching cost for audit continuity.

## Threats
Platform vendors (AWS, Microsoft, Stripe) could add reservations and reconciliation natively. Mitigation: stay
provider-neutral and cross-system (PSP + ledger + CRM + support), which single platforms are less incentivised to do.
