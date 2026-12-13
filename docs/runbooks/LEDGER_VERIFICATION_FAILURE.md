# Runbook: ledger verification fails

`GET /api/ledger/verify` returns `valid: false` with the first broken sequence number.

1. Treat as a security incident. Snapshot the database and export the ledger (`/api/ledger/export`) immediately.
2. Compare against the most recent exported copy in customer-owned storage; the first differing `seq` shows what
   changed. The append-only trigger blocks UPDATE/DELETE for the application role, so a break implies superuser access
   or a restore from an inconsistent backup.
3. Check database audit logs for TRUNCATE, ALTER TABLE ... DISABLE TRIGGER, or role changes.
4. The ledger is tamper-evident, not tamper-proof: it tells you that and where history changed, not who changed it.
   External anchoring is on the roadmap.
