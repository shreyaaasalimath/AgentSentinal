"""Incident replay: re-decide a recorded operation from its stored evidence, optionally under different policy
parameters, and model how the transaction protocol handles an injected fault.

Replay is evaluation only. It reads recorded evidence and calls the policy engine; it never calls a provider
connector, never enqueues work and never writes operational state. Each replay is recorded in the ledger.
"""
from __future__ import annotations

import uuid
from typing import Any

from agentsentinel_connectors.registry import ACTIONS
from agentsentinel_core import ledger
from agentsentinel_core.models import Tenant
from agentsentinel_core.settings import get_settings
from agentsentinel_policy import PolicyEngineUnavailable, opa
from sqlalchemy.orm import Session

INVARIANT_CODES = {"ACCOUNTING_REQUIRES_VERIFIED_PAYMENT", "TICKET_RESOLVE_REQUIRES_VERIFIED_OUTCOME",
                   "NOTIFICATION_MUST_REFLECT_VERIFIED_OUTCOME", "AGENTS_CANNOT_MODIFY_PAYMENT_DESTINATIONS"}

FAULT_MODELS: dict[str, list[dict[str, str]]] = {
    "none": [],
    "provider_timeout": [
        {"step": "attempt recorded", "state": "EXECUTING", "detail": "Attempt row committed before the provider call."},
        {"step": "provider call times out after commit", "state": "OUTCOME_UNKNOWN",
         "detail": "Timeout on a mutating call is classified UNKNOWN, never FAILED. No blind retry."},
        {"step": "reconciliation lookup by as_op_id", "state": "VERIFIED",
         "detail": "Provider shows a refund carrying this operation's id: outcome adopted, reservation committed once."},
        {"step": "agent retries with the same request", "state": "COMMITTED",
         "detail": "Logical key already has an effect: the original receipt is returned, no second refund."},
    ],
    "accounting_down": [
        {"step": "refund verified", "state": "COMMITTED", "detail": "Money movement is final and verified."},
        {"step": "accounting step fails", "state": "REPAIRING",
         "detail": "Saga marks the step dead, opens DOWNSTREAM_FAILURE recovery; ticket stays unresolved (invariant)."},
        {"step": "operator repairs workflow", "state": "COMPLETED",
         "detail": "Accounting entry re-created with the same idempotency reference; refund is NOT re-executed."},
    ],
    "duplicate_retry": [
        {"step": "identical request re-sent", "state": "unchanged",
         "detail": "Same logical key and payload digest: deduplicated, original decision returned, counter incremented."},
    ],
    "mutated_retry": [
        {"step": "same logical operation with a different amount", "state": "depends",
         "detail": "Before any effect: previous approval invalidated (PAYLOAD_CHANGED), reservation released, new evaluation. "
                   "After an effect: LOGICAL_OPERATION_CONFLICT, nothing executed."},
    ],
}


def replay_operation(db: Session, tenant: Tenant, detail: dict[str, Any], fault: str,
                     policy_params: dict[str, Any] | None) -> dict[str, Any]:
    op = detail["operation"]
    dec = detail.get("decision")
    if dec is None or op["action_type"] not in ACTIONS:
        return {"replayable": False, "reason": "No recorded policy decision for this operation."}
    ev = dec.get("evidence") or {}
    _, decl = ACTIONS[op["action_type"]]
    from agentsentinel_txn.engine import active_policy

    _, current_params, ext_pkg = active_policy(db, tenant)
    params = {**current_params, **(policy_params or {})}
    recorded_invariants = [r for r in ev.get("all_reasons", dec["reason_codes"]) if r in INVARIANT_CODES]
    inp = {
        "action": {"type": op["action_type"], "consequential": decl.consequential, "financial": decl.financial,
                   "reversibility": decl.reversibility, "amount_minor": op["amount_minor"], "currency": op["currency"],
                   "reason": (op.get("params") or {}).get("reason"),
                   "destination_override": bool((op.get("params") or {}).get("destination_account"))},
        "agent": {"id": str(op["agent_id"]), "status": "active", "approved_tools": [op["action_type"]],
                  "per_action_limit_minor": 10**12},
        "intent": ev.get("intent"),
        "resource": ev.get("resource") or {},
        "budgets": ev.get("budgets") or {},
        "risk": {"score": (dec.get("risk") or {}).get("score", 0)},
        "simulation": {"unsupported": False, "stale_evidence": False, "missing_evidence": []},
        "invariant_violations": recorded_invariants,
        "policy": {"params": params, "ext_pkg": ext_pkg or ""},
    }
    s = get_settings()
    try:
        res, us = opa(s.opa_url, s.opa_timeout_s).evaluate(inp)
    except PolicyEngineUnavailable:
        return {"replayable": False, "reason": "Policy engine unavailable; replay fails closed."}
    ledger.append(db, tenant.id, "incident.replayed", {"operation_id": op["id"], "fault": fault,
                                                       "replayed_outcome": res["outcome"],
                                                       "params_overridden": sorted((policy_params or {}).keys())},
                  actor_type="system", actor_id="replay", operation_id=uuid.UUID(op["id"]))
    return {
        "replayable": True, "side_effects": "none (evaluation only; no connector calls, no state changes)",
        "original": {"outcome": dec["outcome"], "reasons": dec["reason_codes"], "mode": dec["mode"],
                     "policy_version_id": dec.get("policy_version_id")},
        "replayed": {"outcome": res["outcome"], "deny": res["deny"], "approval": res["approval"], "hold": res["hold"],
                     "policy_eval_us": us, "params_overridden": policy_params or {}},
        "changed": res["outcome"] != dec["outcome"],
        "fault_model": {"fault": fault, "steps": FAULT_MODELS.get(fault, [])},
        "limitations": ["Agent identity status and tool grants are taken as active/granted at replay time.",
                        "Evidence is what was recorded at decision time; provider state is not re-read."],
    }
