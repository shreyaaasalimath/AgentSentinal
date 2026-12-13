# AgentSentinel business policy (template refund_controls_v1).
# Deterministic, versioned. Money-safety invariants that need locking (budget reservations, refundable balance)
# are ALSO enforced atomically in PostgreSQL; the checks here give explainable early decisions.
package agentsentinel.v1



default params := {}

params := object.union(defaults, object.get(input, ["policy", "params"], {}))

defaults := {
	"approval_threshold_minor": 50000,
	"max_refund_minor": 200000,
	"irreversible_requires_approval": true,
	"risk_approval_score": 70,
	"require_intent": true,
	"deny_destination_changes": true,
	"require_approval_on_uncertainty": true,
	"allowed_refund_reasons": ["damaged_item", "not_received", "duplicate_charge", "customer_request", "late_delivery", "other"],
	"blocked_actions": [],
	"vip_approval_threshold_minor": -1,
}

action := input.action
intent := object.get(input, "intent", null)

# ----------------------------------------------------------------------------- DENY
deny contains "AGENT_NOT_ACTIVE" if input.agent.status != "active"

deny contains "TOOL_NOT_APPROVED" if {
	action.consequential
	not action.type in input.agent.approved_tools
}

deny contains "ACTION_BLOCKED_BY_POLICY" if action.type in params.blocked_actions

deny contains "INTENT_REQUIRED" if {
	action.consequential
	params.require_intent
	intent == null
}

deny contains "INTENT_NOT_ACTIVE" if {
	intent != null
	intent.status != "active"
}

deny contains "INTENT_EXPIRED" if {
	intent != null
	intent.expired
}

deny contains "INTENT_AGENT_MISMATCH" if {
	intent != null
	intent.agent_id != input.agent.id
}

deny contains "ACTION_NOT_IN_INTENT" if {
	action.consequential
	intent != null
	not action.type in intent.allowed_actions
}

deny contains "ACTION_FORBIDDEN_BY_INTENT" if {
	intent != null
	action.type in intent.forbidden_actions
}

deny contains "INTENT_TARGET_MISMATCH" if {
	intent != null
	some k, v in object.get(input, ["intent", "target_matches"], {})
	v == false
}

deny contains "INTENT_OPERATION_LIMIT_REACHED" if {
	action.financial
	intent != null
	intent.operations_used >= intent.max_operations
}

deny contains "AMOUNT_EXCEEDS_INTENT" if {
	action.financial
	intent != null
	action.amount_minor > intent.remaining_minor
}

deny contains "CURRENCY_MISMATCH" if {
	action.financial
	action.amount_minor > 0
	some cur in [object.get(input, ["resource", "currency"], action.currency), object.get(input, ["intent", "currency"], action.currency)]
	cur != action.currency
}

deny contains "AMOUNT_EXCEEDS_REFUNDABLE_BALANCE" if {
	action.type == "payment.refund"
	action.amount_minor > input.resource.refundable_minor
}

deny contains "PAYMENT_NOT_REFUNDABLE" if {
	action.type == "payment.refund"
	not input.resource.payment_status in ["captured", "partially_refunded", "succeeded"]
}

deny contains "AMOUNT_EXCEEDS_HARD_CAP" if {
	action.type == "payment.refund"
	action.amount_minor > params.max_refund_minor
}

deny contains "AMOUNT_EXCEEDS_AGENT_ACTION_LIMIT" if {
	action.type == "payment.refund"
	action.amount_minor > input.agent.per_action_limit_minor
}

deny contains "REFUND_REASON_NOT_ALLOWED" if {
	action.type == "payment.refund"
	not action.reason in params.allowed_refund_reasons
}

deny contains "DESTINATION_CHANGE_FORBIDDEN" if {
	params.deny_destination_changes
	action.type == "payment.update_destination"
}

deny contains "DESTINATION_CHANGE_FORBIDDEN" if {
	params.deny_destination_changes
	action.destination_override
}

deny contains sprintf("%s_BUDGET_EXCEEDED", [upper(name)]) if {
	action.financial
	some name, b in object.get(input, "budgets", {})
	b.used_minor + action.amount_minor > b.limit_minor
}

deny contains v if some v in object.get(input, "invariant_violations", [])

deny contains r if {
	pkg := object.get(input, ["policy", "ext_pkg"], "")
	pkg != ""
	some r in data.agentsentinel.ext[pkg].deny
}

# ----------------------------------------------------------------------------- HOLD
hold contains "STALE_EVIDENCE" if object.get(input, ["simulation", "stale_evidence"], false)

hold contains "MISSING_EVIDENCE" if count(object.get(input, ["simulation", "missing_evidence"], [])) > 0

# ----------------------------------------------------------------------------- APPROVAL
approval contains "AMOUNT_ABOVE_APPROVAL_THRESHOLD" if {
	action.type == "payment.refund"
	action.amount_minor > params.approval_threshold_minor
}

approval contains "VIP_CUSTOMER_THRESHOLD" if {
	action.type == "payment.refund"
	params.vip_approval_threshold_minor >= 0
	object.get(input, ["resource", "customer_segment"], "") == "vip"
	action.amount_minor > params.vip_approval_threshold_minor
}

approval contains "IRREVERSIBLE_ACTION_REQUIRES_APPROVAL" if {
	params.irreversible_requires_approval
	action.consequential
	action.reversibility == "irreversible"
	action.type != "payment.refund"
	action.type != "notification.send"
}

approval contains "HIGH_RISK_SCORE" if object.get(input, ["risk", "score"], 0) >= params.risk_approval_score

approval contains "SIMULATION_UNCERTAIN" if {
	params.require_approval_on_uncertainty
	object.get(input, ["simulation", "unsupported"], false)
}

approval contains r if {
	pkg := object.get(input, ["policy", "ext_pkg"], "")
	pkg != ""
	some r in data.agentsentinel.ext[pkg].approval
}

# ----------------------------------------------------------------------------- RESULT
outcome := "DENY" if count(deny) > 0
else := "HOLD" if count(hold) > 0
else := "REQUIRE_APPROVAL" if count(approval) > 0
else := "ALLOW"

decision := {
	"outcome": outcome,
	"deny": sort([r | some r in deny]),
	"hold": sort([r | some r in hold]),
	"approval": sort([r | some r in approval]),
	"params": params,
	"policy": "agentsentinel.v1/refund_controls_v1",
}

# Batch evaluation for the policy digital twin / historical replay (pure function; no side effects).
batch := [d | some item in input.items; d := decision with input as item]
