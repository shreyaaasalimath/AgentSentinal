"""Business impact simulator.

1. Retrieve authorised current state through the tenant's connectors (read-only calls).
2. Build an isolated in-memory copy.
3. Apply the connector-declared effect model for the action — nothing is executed externally.
4. Traverse declared dependencies (downstream steps the workflow would trigger).
5. Collect invariant violations visible from state.
6. Compute supported financial exposure.
7. Flag missing / stale evidence.
8. Report reversibility.
9. Return a structured result with explicit confidence and assumptions.

Predictions for supported actions come from deterministic effect models and are labelled ``predicted``; they are
never presented as guaranteed outcomes (e.g. the PSP may still decline a refund).
"""
from __future__ import annotations

import copy
import time
from typing import Any

from agentsentinel_connectors.base import Connector
from agentsentinel_connectors.local import ConnectorUnavailable
from agentsentinel_connectors.registry import ACTIONS, TenantConnectors

SUPPORTED_MODELS = {"payment.refund", "customer.delete_account", "subscription.cancel", "accounting.create_entry",
                    "support.update_ticket", "crm.update_customer", "notification.send", "payment.update_destination"}


def _decl(action_type: str) -> dict[str, Any]:
    if action_type not in ACTIONS:
        return {}
    key, a = ACTIONS[action_type]
    return {"connector": key, **a.model_dump()}


def simulate(conns: TenantConnectors, action_type: str, params: dict[str, Any], amount_minor: int,
             currency: str | None) -> dict[str, Any]:
    t0 = time.perf_counter()
    decl = _decl(action_type)
    result: dict[str, Any] = {
        "proposed_action": {"type": action_type, "params": params, "amount_minor": amount_minor, "currency": currency},
        "supported": action_type in SUPPORTED_MODELS,
        "model": f"effect_model:{action_type}" if action_type in SUPPORTED_MODELS else None,
        "current_state": {}, "predicted_state": {}, "diff": [], "affected_resources": [],
        "financial_impact": {"cash_outflow_minor": 0, "exposure_minor": 0, "currency": currency, "items": []},
        "policy_violations": [], "invariant_violations": [], "dependencies": decl.get("dependencies", []),
        "reversibility": decl.get("reversibility", "unknown"), "compensation": decl.get("compensation_action"),
        "missing_information": [], "stale_evidence": False, "evidence": [],
        "confidence": "low", "uncertainty": [], "assumptions": [], "recommended_decision": "REVIEW",
    }
    try:
        if action_type == "payment.refund":
            _refund(conns, params, amount_minor, currency, result)
        elif action_type == "customer.delete_account":
            _delete_account(conns, params, result)
        elif action_type == "subscription.cancel":
            _cancel_sub(conns, params, result)
        elif action_type == "payment.update_destination":
            snap = conns.by_key["payments"].read_state("payment", params["payment_id"])
            _ev(result, snap, conns.by_key["payments"], "payment.update_destination")
            result["current_state"] = {"payment": {"destination": snap.data.get("destination")}}
            result["predicted_state"] = {"payment": {"destination": params.get("destination")}}
            result["diff"] = [{"path": "payment.destination", "before": snap.data.get("destination"),
                               "after": params.get("destination")}]
            result["financial_impact"]["exposure_minor"] = snap.data.get("amount_captured", 0) - snap.data.get(
                "amount_refunded", 0)
            result["financial_impact"]["items"].append({"label": "future refunds redirected (full refundable balance)",
                                                         "amount_minor": result["financial_impact"]["exposure_minor"]})
            result["invariant_violations"].append("AGENTS_CANNOT_MODIFY_PAYMENT_DESTINATIONS")
            result["confidence"] = "high"
        elif action_type in ("accounting.create_entry", "support.update_ticket", "crm.update_customer",
                             "notification.send"):
            result["confidence"] = "high"
            result["predicted_state"] = {"note": f"{action_type} applies a single idempotent record change"}
            result["affected_resources"] = [{"type": decl.get("target_type"), "id": next(iter(params.values()), None)}]
        else:
            result["uncertainty"].append("No effect model for this action; consequences cannot be predicted.")
    except ConnectorUnavailable as e:
        result["missing_information"].append(f"connector_unavailable: {e}")
        result["uncertainty"].append("Authoritative state could not be read; prediction withheld.")
    except KeyError as e:
        result["missing_information"].append(f"resource_not_found: {e}")
    if result["missing_information"]:
        result["confidence"] = "low"
    result["recommended_decision"] = _recommend(result)
    result["duration_ms"] = int((time.perf_counter() - t0) * 1000)
    return result


def _ev(result: dict[str, Any], snap: Any, conn: Connector, action_type: str) -> None:
    max_age = conn.action(action_type).evidence_max_age_s if action_type in [a.action_type for a in conn.declaration.actions] else 30
    age = snap.age_s()
    result["evidence"].append({"resource": snap.resource, "source": snap.source, "observed_at": snap.observed_at,
                               "age_s": round(age, 3), "max_age_s": max_age})
    if age > max_age:
        result["stale_evidence"] = True


def _refund(conns: TenantConnectors, params: dict[str, Any], amount: int, currency: str | None,
            result: dict[str, Any]) -> None:
    pay_conn = conns.by_key["payments"]
    snap = pay_conn.read_state("payment", params["payment_id"])
    _ev(result, snap, pay_conn, "payment.refund")
    p = snap.data
    order = None
    try:
        order = conns.by_key["commerce"].read_state("order", params["order_id"]).data
    except KeyError:
        result["missing_information"].append("order_not_found")
    before = {"payment": {k: p.get(k) for k in ("id", "amount_captured", "amount_refunded", "status", "currency")},
              "order": {"id": order["id"], "status": order["status"], "customer_id": order["customer_id"]} if order else None}
    after = copy.deepcopy(before)
    refundable = p["amount_captured"] - p["amount_refunded"]
    after["payment"]["amount_refunded"] = p["amount_refunded"] + amount
    after["payment"]["status"] = "refunded" if after["payment"]["amount_refunded"] >= p["amount_captured"] else "partially_refunded"
    after["accounting"] = {"new_journal_entry": {"debit": "4010-sales-returns", "credit": "1010-cash-clearing",
                                                  "amount_minor": amount}}
    after["crm"] = {"note_appended": True}
    after["support"] = {"ticket_status": "resolved (after verified refund and booked entry)"}
    after["notification"] = {"template": "refund_issued (rendered from verified receipt)"}
    result["current_state"], result["predicted_state"] = before, after
    result["diff"] = [
        {"path": "payment.amount_refunded", "before": p["amount_refunded"], "after": after["payment"]["amount_refunded"]},
        {"path": "payment.status", "before": p["status"], "after": after["payment"]["status"]},
        {"path": "accounting.journal_entries", "before": "n", "after": "n+1"},
        {"path": "crm.notes", "before": "n", "after": "n+1"},
        {"path": "support.ticket.status", "before": "open", "after": "resolved"},
        {"path": "notifications", "before": "n", "after": "n+1"},
    ]
    result["affected_resources"] = [
        {"type": "payment", "id": p["id"], "system": "payments", "effect": "refund created (irreversible cash outflow)"},
        {"type": "order", "id": params["order_id"], "system": "commerce", "effect": "none (read)"},
        {"type": "journal_entry", "id": "new", "system": "accounting", "effect": "refund booked"},
        {"type": "customer", "id": order["customer_id"] if order else None, "system": "crm", "effect": "note appended"},
        {"type": "ticket", "id": "related", "system": "support", "effect": "resolved after verification"},
        {"type": "message", "id": "new", "system": "notifications", "effect": "customer notified"},
    ]
    result["financial_impact"] = {"cash_outflow_minor": amount, "exposure_minor": amount, "currency": p["currency"],
                                  "refundable_before_minor": refundable, "refundable_after_minor": refundable - amount,
                                  "items": [{"label": "refund to original payment method", "amount_minor": amount}]}
    if order and order["customer_id"] != p.get("customer"):
        result["invariant_violations"].append("PAYMENT_ORDER_CUSTOMER_MISMATCH")
    if order and p.get("order") != params["order_id"]:
        result["invariant_violations"].append("PAYMENT_NOT_FOR_ORDER")
    if amount > refundable:
        result["invariant_violations"].append("REFUND_EXCEEDS_REMAINING_REFUNDABLE")
    if currency and currency != p["currency"]:
        result["invariant_violations"].append("CURRENCY_MISMATCH")
    if p["status"] not in ("captured", "partially_refunded"):
        result["invariant_violations"].append("PAYMENT_NOT_REFUNDABLE")
    result["confidence"] = "high"
    result["uncertainty"].append("Provider may still decline or hold the refund as pending; outcome is verified after execution.")
    result["assumptions"].append("Downstream accounting/CRM/support/notification steps follow the refund workflow template.")
    result["_payment"] = p


def _delete_account(conns: TenantConnectors, params: dict[str, Any], result: dict[str, Any]) -> None:
    com = conns.by_key["commerce"]
    snap = com.read_state("customer_summary", params["customer_id"])
    _ev(result, snap, com, "customer.delete_account")
    s = snap.data
    subs = [x for x in s["subscriptions"] if x["status"] == "active"]
    open_inv = [x for x in s["invoices"] if x["status"] == "open"]
    pending_refunds = [r for r in s["refunds"] if r["status"] == "pending"]
    open_tickets = [t for t in s["tickets"] if t["status"] != "resolved"]
    mrr = sum(x["amount"] for x in subs)
    inv_total = sum(x["amount"] for x in open_inv)
    refundable = sum(p["captured"] - p["refunded"] for p in s["payments"])
    cur = (s["payments"][0]["currency"] if s["payments"] else None)
    result["current_state"] = {"customer": s["customer"], "active_subscriptions": len(subs), "open_invoices": len(open_inv),
                               "pending_refunds": len(pending_refunds), "open_tickets": len(open_tickets),
                               "payments": len(s["payments"]), "journal_entries": len(s["journal_entries"])}
    result["predicted_state"] = {"customer": {**s["customer"], "status": "deleted", "email": "anonymised"},
                                 "active_subscriptions": 0, "open_invoices": f"{len(open_inv)} (uncollectable: no contact)",
                                 "pending_refunds": f"{len(pending_refunds)} (customer can no longer be notified)",
                                 "open_tickets": f"{len(open_tickets)} (orphaned)",
                                 "journal_entries": f"{len(s['journal_entries'])} (retained; accounting records are not deleted)"}
    result["diff"] = [{"path": "customer.status", "before": s["customer"]["status"], "after": "deleted"},
                      {"path": "subscriptions.active", "before": len(subs), "after": 0}]
    result["affected_resources"] = (
        [{"type": "customer", "id": s["customer"]["id"], "system": "commerce", "effect": "anonymised (irreversible)"}]
        + [{"type": "subscription", "id": x["id"], "system": "commerce", "effect": "cancelled"} for x in subs]
        + [{"type": "invoice", "id": x["id"], "system": "commerce", "effect": "likely uncollectable"} for x in open_inv]
        + [{"type": "refund", "id": r["id"], "system": "payments", "effect": "pending; customer contact lost"} for r in pending_refunds]
        + [{"type": "ticket", "id": t["id"], "system": "support", "effect": "orphaned"} for t in open_tickets]
        + [{"type": "crm_record", "id": s["customer"]["id"], "system": "crm", "effect": "history detached"}]
    )
    exposure = inv_total + 12 * mrr
    result["financial_impact"] = {
        "cash_outflow_minor": 0, "exposure_minor": exposure, "currency": cur,
        "items": [{"label": "open invoices that may become uncollectable", "amount_minor": inv_total},
                  {"label": "annualised recurring revenue lost (ASSUMPTION: monthly price x 12)", "amount_minor": 12 * mrr},
                  {"label": "refundable balance on past payments (not moved by this action)", "amount_minor": refundable}],
    }
    if pending_refunds:
        result["invariant_violations"].append("PENDING_REFUNDS_UNRESOLVED")
    if open_inv:
        result["invariant_violations"].append("OPEN_INVOICES_OUTSTANDING")
    result["reversibility"] = "irreversible"
    result["confidence"] = "medium"
    result["assumptions"].append("Annualised revenue impact assumes active monthly subscriptions would otherwise renew for 12 months.")
    result["uncertainty"].append("Legal retention obligations and downstream analytics systems are not modelled.")


def _cancel_sub(conns: TenantConnectors, params: dict[str, Any], result: dict[str, Any]) -> None:
    com = conns.by_key["commerce"]
    snap = com.read_state("customer_summary", params["customer_id"])
    _ev(result, snap, com, "subscription.cancel")
    sub = next((x for x in snap.data["subscriptions"] if x["id"] == params["subscription_id"]), None)
    if not sub:
        result["missing_information"].append("subscription_not_found_for_customer")
        return
    result["current_state"] = {"subscription": sub}
    result["predicted_state"] = {"subscription": {**sub, "status": "canceled"}}
    result["diff"] = [{"path": "subscription.status", "before": sub["status"], "after": "canceled"}]
    result["affected_resources"] = [{"type": "subscription", "id": sub["id"], "system": "commerce", "effect": "cancelled"}]
    result["financial_impact"] = {"cash_outflow_minor": 0, "exposure_minor": 12 * sub["amount"], "currency": sub["currency"],
                                  "items": [{"label": "annualised revenue (ASSUMPTION x12)", "amount_minor": 12 * sub["amount"]}]}
    result["confidence"] = "medium"
    result["assumptions"].append("Revenue impact assumes 12 further monthly renewals.")


def _recommend(r: dict[str, Any]) -> str:
    if r["invariant_violations"]:
        return "DENY"
    if r["missing_information"] or r["stale_evidence"]:
        return "HOLD"
    if not r["supported"]:
        return "REQUIRE_APPROVAL"
    if r["reversibility"] == "irreversible" and r["proposed_action"]["type"] != "payment.refund":
        return "REQUIRE_APPROVAL"
    return "ALLOW_IF_POLICY_PERMITS"
