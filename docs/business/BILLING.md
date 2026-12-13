# Billing (test mode)

* Usage counters (`usage_counters` table) are incremented in the same database transaction as the decision, per tenant
  and calendar month: `decisions`, `governed_operations`, `unknown_outcomes`, `reconciled_unknown`, `verified_financial_minor`.
* `GET /api/billing` returns plan, usage and an estimated invoice. `POST /api/billing/invoices/preview` writes a
  test-mode invoice row. `POST /api/billing/plan` (owner only) changes the plan and is recorded in the ledger.
* Billing provider is `local_test_mode`. No payment method is collected and no card data is ever handled or stored.

## Going live later (not done)
1. Create products and metered prices in Stripe Billing test mode matching `PLANS`.
2. Report usage daily from `usage_counters` with an idempotency key per tenant/day/metric.
3. Use Stripe Checkout or the customer portal for payment methods, so card data never touches AgentSentinel (keeps
   PCI scope at SAQ A).
4. Handle `invoice.paid` / `customer.subscription.updated` webhooks with signature verification and inbox dedupe (the
   provider webhook inbox in `routes_org.py` is the pattern).
