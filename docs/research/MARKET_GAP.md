# Market Gap

Access date: 2026-12-12. Evidence is in `COMPETITOR_ANALYSIS.md`. Everything below is a **hypothesis** unless it
cites a source.

## The gap we are targeting

Current agent-security products (Zenity, Noma, Prisma AIRS, Operant, Straiker, Lakera/Check Point, Mountain
Theory, Microsoft Agent 365) primarily answer *"is this agent allowed to call this tool now?"* and *"is this
input/output malicious?"*. AWS Dogwood extends that to *"given what happened earlier in this session, is this call
allowed?"*.

The question finance and operations teams ask about an agent that issues refunds is different:

> *"Did exactly the right amount of money move, exactly once, for an authorised business reason, and are the
> ledger, CRM and ticket now consistent with what actually happened at the payment provider?"*

Answering that requires capabilities that we did not find described publicly (see matrix):

| Need | Why per-call policy is insufficient |
|---|---|
| Logical operation identity across retries | Provider idempotency keys expire (Stripe v1: keys removed after ≥24h; a reused key after expiry "is treated as new" — https://docs.stripe.com/api/idempotent_requests). An agent that retries with a *new* key creates a new refund. |
| Atomic money reservations | Running totals computed from completed responses under-count in-flight work; AWS's own Dogwood write-up shows three concurrent $2,000 transfers passing a $5,000 cap when summing responses (https://infoq.com/news/2026/08/aws-dogwood-agent-policy). |
| Unknown-outcome handling | A timeout from a payment API is not a failure. Stripe's refund object has `pending`, `requires_action`, `succeeded`, `failed`, `canceled` states (https://edge-docs.stripe.com/api/refunds/object). Treating timeout as failure and retrying causes duplicates; treating it as success causes false notifications. |
| Cross-system repair | Once a refund has moved money, the fix for a failed accounting write is to repair accounting — never to refund again and never to "roll back" the refund. |
| Policy change previews | Finance wants to know how many more approvals a threshold change creates *before* it ships. |

## Initial wedge

Autonomous **customer refund execution** for fintech, e-commerce and AI customer-support platforms:
high volume, bounded amount, clear ground truth (the PSP), real pain when duplicated, and a natural human approval
path (finance approvers).

## Who pays (hypothesis)

* Economic buyer: VP Finance Ops / Controller together with Head of Support Automation.
* Technical buyer: platform / payments engineering.
* Security reviewer: CISO team (AgentSentinel complements, not replaces, their agent-security tool).

## What would falsify this thesis

* Design partners report that their PSP + existing idempotency handling already prevents duplicates in practice.
* Agent platforms (e.g. AWS AgentCore, Microsoft) add reservation-backed budgets and reconciliation natively.
* Refund volume handled by agents stays too small to justify a separate control plane.

These are tracked in `docs/business/RISK_REGISTER.md`.
