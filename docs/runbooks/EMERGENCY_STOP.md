# Runbook: emergency stop

Use when an agent or a policy is behaving unexpectedly and you need everything consequential to stop now.

1. Settings → Emergency stop → reason → **Stop all agents** (`POST /api/org/emergency-stop`, roles owner or
   security_admin). New consequential actions are denied; queued executions are not started.
2. Effects already sent to a provider are not undone. They continue through verification and reconciliation; watch
   the Recovery page.
3. For a single agent, use Agents → agent → **Suspend** (reversible) or **Revoke** (permanent). Pending operations that
   never reached a provider are cancelled and their reservations released.
4. Investigate in Incidents; use Replay to test a stricter policy against the recorded evidence.
5. Lift the stop with a reason. Both actions are in the ledger.
