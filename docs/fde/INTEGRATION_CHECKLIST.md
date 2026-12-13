# Integration checklist

- [ ] Agent runtime can reach only the AgentSentinel gateway for consequential tools (egress policy in place).
- [ ] Provider credentials live only in AgentSentinel's secret store; removed from the agent runtime.
- [ ] Agent registered with owner, environment, approved tools and per-action/daily/monthly limits.
- [ ] Intents created by the support desk / backend via `POST /api/integration/intents` with the integration key,
      not by the agent.
- [ ] Each tool call carries a stable `request_id` per attempt (SDKs do this).
- [ ] Policy published from a template; approval threshold and caps confirmed by finance in writing.
- [ ] Approvers assigned (finance_approver role); approver ≠ requester enforced.
- [ ] Twin run on historical data reviewed and attached to the policy publish note.
- [ ] Alert webhook configured for recovery items and emergency stop.
- [ ] Runbooks shared with on-call (`docs/runbooks`).
- [ ] Ledger export scheduled to customer-owned storage (WORM bucket recommended).
- [ ] Shadow period agreed, then enforce for a defined segment.
