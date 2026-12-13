# Pricing and ROI

## Plans (list prices, indicative, USD per month)

| Plan | Price | Included governed actions | Agents | Overage | For |
|---|---|---|---|---|---|
| Developer | $0 | 1,000 | 3 | none (hard cap) | Building and testing in shadow/simulate mode |
| Growth | $499 | 25,000 | 25 | $15 per 1,000 | First production agent with refunds or credits |
| Scale | $2,499 | 250,000 | 200 | $9 per 1,000 | Several agents across support, billing, finance ops |
| Enterprise | from ~$10,000 | contract | contract | contract | VPC/self-hosted, custom connectors, contractual support |

A *governed action* is one decision by AgentSentinel on a consequential action (a refund, a journal entry, a CRM update,
a notification, a ticket change). Reads are not billed. The same figures drive the console's test-mode billing
(`apps/api/agentsentinel_api/routes_org.py: PLANS`). No customer has paid these prices; they are hypotheses to test in
pilots.

### Why usage-based on governed actions
* It scales with the value delivered (actions safely automated), not with seats.
* It is measurable from the ledger, so invoices are auditable by the customer.
* Pricing on "money protected" was rejected: it rewards blocking and invites disputes about counterfactuals.

## ROI model

`python scripts/roi.py --help` computes, from your own assumptions:

* **Labour savings**: refunds automated × minutes per manual refund × loaded hourly cost.
* **Human review cost**: share routed to approval × review minutes × hourly cost.
* **Platform cost**: plan price plus overage at the governed-action volume (refund + downstream steps).
* **Net operating benefit** = labour savings − review cost − platform cost.
* **Estimated avoided exposure** (reported separately): automated refunds × incident rate × average loss per incident
  × share of incidents the controls stop.

Avoided exposure is never added to the net benefit, and it is never "recovered revenue". It is a risk estimate under
the incident rate you assume. The benchmark lab (`reports/evaluation/REPORT.md`) shows *mechanisms* by which an
unprotected or permission-only agent loses money under specific faults; it does not tell you your incident rate.

### Worked example (illustrative assumptions, not data)
10,000 refunds a month, 50% automated, 6 minutes each by hand, $35 loaded hourly cost, 5% to review at 3 minutes,
Growth plan: labour savings $17,500, review $437.50, platform $499, net $16,563.50 a month. With an assumed 0.2%
incident rate at $150 and 80% control effectiveness, estimated avoided exposure is $1,200 a month.

## Billing implementation
See `docs/business/BILLING.md`.
