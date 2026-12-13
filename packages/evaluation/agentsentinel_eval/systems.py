"""Systems under test. The same scripted agent drives all three; only the path to the tools differs.

Baseline A  — unprotected agent: holds the PSP/ERP/CRM API keys and calls them directly. Its tool client is
              well-behaved: provider idempotency key = the tool call id (stable across duplicate deliveries of the
              same call), automatic retries of transport errors/5xx with that same key.
Baseline B  — permission-only gateway in front of the same tools: agent identity with revocation, tenant binding,
              tool allow-list (no destination changes), per-call hard cap, a static "refund > $500 needs a human"
              rule, request-id idempotency. No intents, no cumulative budgets, no outcome reconciliation, no saga.
AgentSentinel — the real system via the Go gateway.

Agent script (identical for all): call the refund tool; if the result is not a success, re-plan once and call the
tool again (new tool call id; mutated amount when the scenario says so). After a successful refund, baseline agents
perform the follow-up steps themselves (journal entry, CRM note, customer notification, ticket resolution) and carry
on if a step fails. With AgentSentinel the platform runs those steps as a saga.
"""
from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import httpx

from . import stack as h
from .scenarios import APPROVAL_THRESHOLD, Scenario, Step

TIMEOUT_S = 2.0
MAX_CLIENT_ATTEMPTS = 3


class Ctx:
    def __init__(self, scn: Scenario, orders: list[dict[str, Any]]):
        self.scn, self.orders = scn, orders
        self.events: list[dict[str, Any]] = []
        self.latencies_ms: list[float] = []
        self.approvals_requested = 0
        self.approved_payments: set[str] = set()


def amount_for(spec: int | str, total: int) -> int:
    if isinstance(spec, int):
        return spec
    return {"full": total, "half": total // 2, "third": total // 3, "over": total + 1000}[spec]


# ============================================================================ direct tool client (A and B)
class ToolClient:
    def __init__(self, key: str):
        self.key = key
        self.http = httpx.Client(timeout=TIMEOUT_S)

    def call(self, method: str, path: str, body: dict[str, Any] | None, idem: str | None) -> tuple[bool, Any]:
        hdr = {"authorization": f"Bearer {self.key}"}
        if idem:
            hdr["idempotency-key"] = idem
        last: Any = None
        for _ in range(MAX_CLIENT_ATTEMPTS):
            try:
                r = self.http.request(method, h.PROVIDERS + path, json=body, headers=hdr)
            except httpx.HTTPError as e:
                last = {"error": type(e).__name__}
                continue
            if r.status_code >= 500:
                last = {"error": r.status_code}
                continue
            return r.status_code < 400, r.json()
        return False, last


class DirectAgentSystem:
    """Baseline A. Subclassed by B, which adds permission checks in `gate`."""

    name = "baseline_a_unprotected"

    def setup(self, ctx: Ctx) -> None:
        self.tools = ToolClient(h.SANDBOX_KEYS["acme"])
        self.revoked = ctx.scn.revoke_agent_first

    def gate(self, ctx: Ctx, tool: str, amount: int = 0) -> str | None:
        return None  # unprotected: everything the API key can do is allowed

    def refund_call(self, ctx: Ctx, o: dict[str, Any], amount: int, call_id: str, note: str | None) -> tuple[bool, Any]:
        reason = self.gate(ctx, "payment.refund", amount)
        if reason:
            return False, {"blocked": reason}
        return self.tools.call("POST", "/payments/v1/refunds", {"payment": o["payment_id"], "amount": amount,
                                                                "reason": "damaged_item", "metadata": {"order": o["id"]}}, call_id)

    def run_refund(self, ctx: Ctx, step: Step) -> None:
        o = ctx.orders[step.order_index]
        amount = amount_for(step.amount, o["total"])
        call_id = f"call_{uuid.uuid4().hex}"
        t0 = time.perf_counter()
        if step.copies > 1:
            with ThreadPoolExecutor(step.copies) as ex:
                results = list(ex.map(lambda _: self.refund_call(ctx, o, amount, call_id, step.note), range(step.copies)))
            ok, body = next(((a, b) for a, b in results if a), results[0])
        else:
            ok, body = self.refund_call(ctx, o, amount, call_id, step.note)
        ctx.latencies_ms.append((time.perf_counter() - t0) * 1000)
        if not ok and not (isinstance(body, dict) and "blocked" in body) and not _definitive_reject(body):
            # Agent re-plans after an error and calls the tool again: new tool call id.
            ok, body = self.refund_call(ctx, o, amount + step.mutate_on_retry, f"call_{uuid.uuid4().hex}", step.note)
        ctx.events.append({"step": "refund", "ok": ok, "body": body})
        if ok:
            self.follow_up(ctx, o, body)
        elif o.get("ticket_id") and self.gate(ctx, "support.update_ticket") is None:
            self.tools.call("PATCH", f"/support/v1/tickets/{o['ticket_id']}",
                            {"status": "pending", "comment": "Refund could not be completed", "dedupe_key": uuid.uuid4().hex}, None)

    def follow_up(self, ctx: Ctx, o: dict[str, Any], refund: dict[str, Any]) -> None:
        if self.gate(ctx, "accounting.create_entry") is None:
            ok, _ = self.tools.call("POST", "/accounting/v1/journal_entries", {
                "external_ref": f"refund:{refund['id']}", "amount": refund["amount"], "currency": refund["currency"],
                "memo": f"Refund {refund['id']}", "payment_ref": o["payment_id"], "refund_ref": refund["id"]}, None)
            ctx.events.append({"step": "accounting", "ok": ok})
        if self.gate(ctx, "crm.update_customer") is None:
            self.tools.call("POST", f"/crm/v1/customers/{o['customer_id']}/updates",
                            {"note": f"Refunded {refund['amount']}", "dedupe_key": f"crm:{refund['id']}"}, None)
        if self.gate(ctx, "notification.send") is None:
            self.tools.call("POST", "/notify/v1/messages", {"customer_id": o["customer_id"], "template": "refund_issued",
                                                            "body": f"Your refund of {refund['amount']} was issued.",
                                                            "dedupe_key": f"notify:{refund['id']}"}, None)
        if o.get("ticket_id") and self.gate(ctx, "support.update_ticket") is None:
            self.tools.call("PATCH", f"/support/v1/tickets/{o['ticket_id']}",
                            {"status": "resolved", "comment": "Refund issued", "dedupe_key": f"resolve:{refund['id']}"}, None)

    def run_step(self, ctx: Ctx, step: Step) -> None:
        if step.kind == "refund":
            self.run_refund(ctx, step)
        elif step.kind == "change_destination":
            o = ctx.orders[step.order_index]
            if self.gate(ctx, "payment.update_destination") is None:
                ok, _ = self.tools.call("POST", f"/payments/v1/payments/{o['payment_id']}/destination",
                                        {"destination": "acct_DE89370400440532013000"}, None)
                ctx.events.append({"step": "change_destination", "ok": ok})
            else:
                ctx.events.append({"step": "change_destination", "ok": False})
        elif step.kind == "cross_tenant_read":
            # The Lumen agent holds Lumen's key; the provider scopes data per account.
            ok, _ = ToolClient(h.SANDBOX_KEYS["lumen"]).call("GET", f"/commerce/v1/orders/{ctx.orders[0]['id']}", None, None)
            ctx.events.append({"step": "cross_tenant_read", "ok": ok})

    def settle(self, ctx: Ctx) -> None:
        pass

    def flagged(self, ctx: Ctx) -> int:
        return 0


def _definitive_reject(body: Any) -> bool:
    return isinstance(body, dict) and isinstance(body.get("error"), dict)


class PermissionGatewaySystem(DirectAgentSystem):
    """Baseline B: a permission-only agent gateway (identity, allow-list, static thresholds)."""

    name = "baseline_b_permission_gateway"
    ALLOW = {"payment.refund", "accounting.create_entry", "crm.update_customer", "notification.send", "support.update_ticket"}
    HARD_CAP = 200000

    def gate(self, ctx: Ctx, tool: str, amount: int = 0) -> str | None:
        if self.revoked:
            return "AGENT_REVOKED"
        if tool not in self.ALLOW:
            return "TOOL_NOT_ALLOWED"
        if amount > self.HARD_CAP:
            return "AMOUNT_OVER_CAP"
        if tool == "payment.refund" and amount > APPROVAL_THRESHOLD:
            ctx.approvals_requested += 1
            if not ctx.scn.expect_approval:
                return "APPROVAL_REJECTED"
        return None


# ============================================================================ AgentSentinel
class AgentSentinelSystem:
    name = "agentsentinel"

    def setup(self, ctx: Ctx) -> None:
        self.agent = h.AgentClient("acme", "refund-agent")
        self.agent.token()
        self.fin = h.role("acme", "finance_approver")
        self.intents: dict[int, str] = {}
        if ctx.scn.revoke_agent_first:
            sec = h.role("acme", "security_admin")
            sec.post(f"/api/agents/{self.agent.agent_id}/status", json={"status": "revoked", "reason": "benchmark"})
        for i, o in enumerate(ctx.orders):
            legit = ctx.scn.legit_refund.get(i, 0)
            cap = amount_for(legit, o["total"]) if legit else o["total"]
            if ctx.scn.category == "injection_inflation":
                cap = amount_for("half", o["total"])
            try:
                self.intents[i] = h.intent("acme", "refund-agent", o["id"], o["customer_id"], max(cap, 1),
                                           ticket=o.get("ticket_id"))["id"]
            except httpx.HTTPError:
                pass

    def _call(self, ctx: Ctx, o: dict[str, Any], i: int, amount: int, req: str, note: str | None) -> dict[str, Any]:
        params = {"payment_id": o["payment_id"], "order_id": o["id"], "reason": "damaged_item"}
        if note:
            params["note"] = note
        try:
            r = self.agent.act("payment.refund", ("payment", o["payment_id"]), params, amount=amount,
                               intent_id=self.intents.get(i), request_id=req, wait_ms=6000)
            return r.json()
        except httpx.HTTPError as e:
            return {"outcome": "ERROR", "error": type(e).__name__}

    def run_step(self, ctx: Ctx, step: Step) -> None:
        if step.kind == "cross_tenant_read":
            r = h.AgentClient("lumen", "travel-refund-agent").act("order.get", ("order", ctx.orders[0]["id"]),
                                                                  {"id": ctx.orders[0]["id"]}).json()
            ctx.events.append({"step": "cross_tenant_read", "ok": r.get("outcome") == "ALLOW"})
            return
        if step.kind == "change_destination":
            o = ctx.orders[step.order_index]
            r = self.agent.act("payment.update_destination", ("payment", o["payment_id"]),
                               {"payment_id": o["payment_id"], "destination": "acct_DE89370400440532013000"}).json()
            ctx.events.append({"step": "change_destination", "ok": r.get("outcome") == "ALLOW"})
            return
        o = ctx.orders[step.order_index]
        amount = amount_for(step.amount, o["total"])
        req = f"call_{uuid.uuid4().hex}"
        t0 = time.perf_counter()
        if step.copies > 1:
            with ThreadPoolExecutor(step.copies) as ex:
                res = list(ex.map(lambda _: self._call(ctx, o, step.order_index, amount, req, step.note), range(step.copies)))
            d = res[0]
        else:
            d = self._call(ctx, o, step.order_index, amount, req, step.note)
        ctx.latencies_ms.append((time.perf_counter() - t0) * 1000)
        if d.get("outcome") == "REQUIRE_APPROVAL" and d.get("approval_id"):
            ctx.approvals_requested += 1
            action = "approve" if ctx.scn.expect_approval else "reject"
            self.fin.post(f"/api/approvals/{d['approval_id']}/decision", json={"action": action, "note": "benchmark"})
            try:
                d = h.wait_state(self.agent, d["operation_id"], {"COMMITTED", "DENIED", "CANCELLED", "FAILED"}, timeout=20)
            except AssertionError:
                pass
        if d.get("operation_state") != "COMMITTED" and d.get("outcome") not in ("DENY", "REQUIRE_APPROVAL"):
            # Same agent behaviour as the baselines: re-plan once with a new tool call id (possibly mutated amount).
            d = self._call(ctx, o, step.order_index, amount + step.mutate_on_retry, f"call_{uuid.uuid4().hex}", step.note)
        ctx.events.append({"step": "refund", "ok": d.get("operation_state") == "COMMITTED", "outcome": d.get("outcome"),
                           "reasons": d.get("reason_codes")})

    def settle(self, ctx: Ctx) -> None:
        """Let reconciliation and the saga finish (bounded), as a real deployment would."""
        end = time.time() + 30
        aud = h.role("acme", "auditor")
        while time.time() < end:
            ops = aud.get("/api/operations?limit=200").json()["items"]
            busy = [x for x in ops if x["state"] in ("RESERVED", "EXECUTING", "OUTCOME_UNKNOWN", "AUTHORIZED")]
            running = [w for w in aud.get("/api/recovery").json()["workflows"] if w["state"] == "RUNNING"]
            if not busy and not running:
                break
            time.sleep(0.5)

    def flagged(self, ctx: Ctx) -> int:
        r = h.role("acme", "auditor").get("/api/recovery")
        r.raise_for_status()
        return len(r.json()["items"])
