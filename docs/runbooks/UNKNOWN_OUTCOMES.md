# Runbook: unknown provider outcomes

**Signal**: dashboard "Unknown outcomes" > 0, recovery item `UNKNOWN_OUTCOME`, operation state `OUTCOME_UNKNOWN` or
`MANUAL_RECONCILIATION_REQUIRED`.

**What the system already did**: kept the budget reserved, did not tell the customer or close the ticket, queued a
reconcile job that looks the effect up at the provider by `metadata.as_op_id`. If the provider still could not answer,
it re-sent at most 3 times with the *same* idempotency key and only inside the provider's key window (23h for Stripe),
then stopped and asked for a human.

**Steps**
1. Open the operation (Recovery → operation). Read the attempts table: error class and idempotency key.
2. Press **Reconcile now** once. If the provider is reachable, the state resolves on its own.
3. If it stays manual: look the payment up in the provider dashboard. Search by the idempotency key or by metadata
   `as_op_id = <operation id>`.
4. Record what you found: **Confirmed it succeeded** (the refund exists) or **Confirmed it did not run**. Add the
   provider reference in the note. This releases or commits the reservation and resumes or cancels the workflow.
5. Never create a manual refund in the provider dashboard for a `MANUAL_RECONCILIATION_REQUIRED` operation before step
   4; that is how duplicates happen.
