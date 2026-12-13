"""Example: a minimal support-refund agent loop using the AgentSentinel SDK.

The "agent" here is deterministic so the example runs without an LLM. A real agent would decide amounts from the
ticket text; AgentSentinel still enforces intent, policy, budgets, approvals and exactly-one effect per operation.

Run against the local stack (make dev && make seed):
    python examples/python/refund_agent.py ORD-AC1001
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

from agentsentinel_sdk import AgentSentinel

ROOT = Path(__file__).resolve().parents[2]
creds = json.loads((ROOT / ".secrets/demo_credentials.json").read_text())["tenants"]["acme"]
agent = creds["agents"]["refund-agent"]
API, GATEWAY = "http://127.0.0.1:8000", "http://127.0.0.1:8080"


def main(order_id: str) -> None:
    sentinel = AgentSentinel(GATEWAY, f"{API}/v1/agent-token", agent["client_id"], agent["client_secret"])
    order = sentinel.read("order.get", order_id)
    print(f"order {order['id']}: {order['total']} {order['currency']}, payments {order['payments']}")
    # The support platform (a trusted system, not the agent) delegates bounded authority via a business intent.
    intent = httpx.post(f"{API}/api/integration/intents", headers={"x-as-integration-key": creds["integration_key"]}, json={
        "agent_id": agent["agent_id"], "objective": "refund_damaged_item", "description": f"Damaged item on {order_id}",
        "customer_ref": order["customer_id"], "order_ref": order_id,
        "max_amount": {"value_minor": order["total"], "currency": order["currency"]}}).json()
    d = sentinel.refund(payment_id=order["payments"][0], order_id=order_id, amount_minor=order["total"],
                        currency=order["currency"], reason="damaged_item", intent_id=intent["id"])
    print("decision:", d.outcome, d.reason_codes, "state:", d.operation_state)
    if d.needs_approval:
        print(f"waiting for a finance approver (approval {d.approval_id}) ...")
        d = sentinel.wait(d.operation_id, timeout_s=600)
    if d.completed:
        print("refund verified:", d.receipt["id"], d.receipt["amount"], d.receipt["status"])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ORD-AC1001")
