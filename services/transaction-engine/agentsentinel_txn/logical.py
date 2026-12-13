"""Logical operation identity and canonical payloads.

The logical key is derived from *business identifiers*, never from the agent's request id, so retries with new
request ids, new client idempotency keys or mutated parameters still resolve to the same logical operation.
"""
from __future__ import annotations

from typing import Any

from agentsentinel_core.canonical import digest


def canonical_payload(*, tenant_id: str, agent_id: str, intent_id: str | None, action_type: str,
                      target: dict[str, str], params: dict[str, Any], amount: dict[str, Any] | None) -> dict[str, Any]:
    return {"tenant_id": tenant_id, "agent_id": agent_id, "intent_id": intent_id, "action_type": action_type,
            "target": target, "params": {k: v for k, v in params.items() if v is not None}, "amount": amount}


def logical_key(action_type: str, intent_id: str | None, params: dict[str, Any], payload_digest: str) -> str:
    i = intent_id or "no-intent"
    short = payload_digest.split(":")[-1][:16]
    match action_type:
        case "payment.refund":
            return f"refund:{i}:{params['payment_id']}"
        case "accounting.create_entry":
            return f"accounting:{params['refund_operation_id']}"
        case "notification.send":
            return f"notify:{params.get('related_operation_id') or i}:{params['template']}"
        case "customer.delete_account":
            return f"delete_account:{params['customer_id']}"
        case "subscription.cancel":
            return f"cancel_subscription:{params['subscription_id']}"
        case "support.update_ticket":
            return f"ticket:{i}:{params['ticket_id']}:{params.get('status') or 'comment'}:{short}"
        case "crm.update_customer":
            return f"crm:{i}:{params['customer_id']}:{short}"
        case _:
            return f"{action_type}:{i}:{short}"


def approval_binding(*, tenant_id: str, agent_id: str, intent_id: str | None, logical_key: str, payload_digest: str,
                     policy_version_id: str | None, state_digest: str | None, expires_at: str) -> str:
    return digest({"tenant_id": tenant_id, "agent_id": agent_id, "intent_id": intent_id, "logical_key": logical_key,
                   "payload_digest": payload_digest, "policy_version_id": policy_version_id,
                   "state_digest": state_digest, "expires_at": expires_at})


def payment_state_digest(p: dict[str, Any]) -> str:
    return digest({"id": p.get("id"), "captured": p.get("amount_captured"), "refunded": p.get("amount_refunded"),
                   "status": p.get("status"), "currency": p.get("currency"), "version": p.get("version"),
                   "destination": p.get("destination")})
