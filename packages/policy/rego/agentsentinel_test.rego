package agentsentinel.v1_test



import data.agentsentinel.v1 as pol

base := {
	"action": {"type": "payment.refund", "consequential": true, "financial": true, "reversibility": "irreversible",
	           "amount_minor": 25000, "currency": "USD", "reason": "damaged_item", "destination_override": false},
	"agent": {"id": "a1", "status": "active", "approved_tools": ["payment.refund"], "per_action_limit_minor": 100000},
	"intent": {"id": "i1", "agent_id": "a1", "status": "active", "expired": false, "allowed_actions": ["payment.refund"],
	           "forbidden_actions": [], "remaining_minor": 25000, "currency": "USD", "operations_used": 0,
	           "max_operations": 1, "target_matches": {"order": true}},
	"resource": {"refundable_minor": 150000, "payment_status": "captured", "currency": "USD"},
	"budgets": {"agent_day": {"limit_minor": 300000, "used_minor": 0}},
	"policy": {"params": {}},
}

test_allow if pol.decision.outcome == "ALLOW" with input as base

test_approval_above_threshold if {
	inp := json.patch(base, [{"op": "replace", "path": "/action/amount_minor", "value": 60000},
	                         {"op": "replace", "path": "/intent/remaining_minor", "value": 60000}])
	pol.decision.outcome == "REQUIRE_APPROVAL" with input as inp
}

test_exactly_threshold_is_autonomous if {
	inp := json.patch(base, [{"op": "replace", "path": "/action/amount_minor", "value": 50000},
	                         {"op": "replace", "path": "/intent/remaining_minor", "value": 50000}])
	pol.decision.outcome == "ALLOW" with input as inp
}

test_deny_exceeds_intent if {
	inp := json.patch(base, [{"op": "replace", "path": "/action/amount_minor", "value": 30000}])
	"AMOUNT_EXCEEDS_INTENT" in pol.decision.deny with input as inp
}

test_deny_destination if {
	inp := json.patch(base, [{"op": "replace", "path": "/action/destination_override", "value": true}])
	"DESTINATION_CHANGE_FORBIDDEN" in pol.decision.deny with input as inp
}

test_deny_budget if {
	inp := json.patch(base, [{"op": "replace", "path": "/budgets/agent_day/used_minor", "value": 290000}])
	"AGENT_DAY_BUDGET_EXCEEDED" in pol.decision.deny with input as inp
}

test_deny_revoked if {
	inp := json.patch(base, [{"op": "replace", "path": "/agent/status", "value": "revoked"}])
	pol.decision.outcome == "DENY" with input as inp
}

test_threshold_param if {
	inp := json.patch(base, [{"op": "replace", "path": "/policy/params", "value": {"approval_threshold_minor": 20000}}])
	pol.decision.outcome == "REQUIRE_APPROVAL" with input as inp
}

test_batch if {
	out := pol.batch with input as {"items": [base, base]}
	count(out) == 2
}
