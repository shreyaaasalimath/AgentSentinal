"""Connectors for the LOCAL SIMULATED enterprise systems (see sandbox/app.py). Verification level: local_simulator.

These talk HTTP to the simulator exactly as a production connector would talk to a real API, so timeouts,
5xx responses and idempotency behave like a network integration.
"""
from __future__ import annotations

import time
from typing import Any

import httpx

from .base import (
    ActionDeclaration,
    CircuitBreaker,
    Connector,
    ConnectorDeclaration,
    ExecResult,
    Outcome,
    ReconcileResult,
    StateSnapshot,
    VerificationLevel,
    VerifyResult,
)

LOCAL = VerificationLevel.LOCAL_SIMULATOR


_READ_POOL = httpx.Client(limits=httpx.Limits(max_connections=64, max_keepalive_connections=32))


class _Http:
    def __init__(self, base_url: str, api_key: str, timeout_s: float, breaker: CircuitBreaker):
        self.base = base_url.rstrip("/")
        self.key = api_key
        self.timeout = timeout_s
        self.breaker = breaker

    def call(self, method: str, path: str, *, json: Any = None, params: dict[str, Any] | None = None,
             headers: dict[str, str] | None = None, mutating: bool = False) -> ExecResult:
        """Classify every failure as definitively-not-applied (FAILED) or possibly-applied (UNKNOWN)."""
        if not self.breaker.allow():
            return ExecResult(Outcome.FAILED, error_class="circuit_open", retryable=True)
        h = {"authorization": f"Bearer {self.key}"}
        h.update(headers or {})
        t0 = time.perf_counter()
        try:
            # Reads share a pooled client (keep-alive). Mutating calls use a fresh connection so a stale pooled
            # connection can never turn a write into a spurious unknown outcome.
            send = _READ_POOL.request if not mutating else httpx.request
            r = send(method, self.base + path, json=json, params=params, headers=h,
                     timeout=httpx.Timeout(self.timeout, connect=min(self.timeout, 1.0)))
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            self.breaker.record(False)
            # The request never reached the server: safe to retry.
            return ExecResult(Outcome.FAILED, error_class=type(e).__name__, retryable=True,
                              latency_ms=int((time.perf_counter() - t0) * 1000))
        except httpx.TimeoutException as e:
            self.breaker.record(False)
            return ExecResult(Outcome.UNKNOWN if mutating else Outcome.FAILED, error_class="timeout",
                              retryable=not mutating, latency_ms=int((time.perf_counter() - t0) * 1000),
                              response={"exception": type(e).__name__})
        except httpx.TransportError as e:
            self.breaker.record(False)
            return ExecResult(Outcome.UNKNOWN if mutating else Outcome.FAILED, error_class="transport",
                              retryable=not mutating, latency_ms=int((time.perf_counter() - t0) * 1000),
                              response={"exception": type(e).__name__})
        ms = int((time.perf_counter() - t0) * 1000)
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text[:500]}
        if r.status_code >= 500:
            self.breaker.record(False)
            # A 5xx after the request reached the provider may or may not have committed.
            return ExecResult(Outcome.UNKNOWN if mutating else Outcome.FAILED, error_class=f"http_{r.status_code}",
                              retryable=not mutating, response=body, latency_ms=ms)
        self.breaker.record(True)
        if r.status_code in (409, 429):
            return ExecResult(Outcome.FAILED, error_class=f"http_{r.status_code}", retryable=True, response=body,
                              latency_ms=ms)
        if r.status_code >= 400:
            return ExecResult(Outcome.FAILED, error_class=f"http_{r.status_code}", retryable=False, response=body,
                              latency_ms=ms)
        return ExecResult(Outcome.SUCCEEDED, response=body, latency_ms=ms)


class _LocalBase(Connector):
    path_prefix = ""

    def __init__(self, base_url: str, api_key: str, timeout_s: float = 2.0):
        self.breaker = CircuitBreaker()
        self.http = _Http(base_url, api_key, timeout_s, self.breaker)

    def health(self) -> dict[str, Any]:
        try:
            r = httpx.get(self.http.base + "/healthz", timeout=1.0)
            ok = r.status_code == 200
        except httpx.HTTPError:
            ok = False
        return {"connector": self.declaration.key, "healthy": ok, "circuit": self.breaker.state,
                "verification_level": self.declaration.verification_level}

    def _get(self, path: str, **params: Any) -> dict[str, Any] | None:
        res = self.http.call("GET", self.path_prefix + path, params=params or None)
        if res.outcome != Outcome.SUCCEEDED:
            if res.error_class == "http_404":
                return None
            raise ConnectorUnavailable(f"{self.declaration.key} read failed: {res.error_class}")
        return res.response


class ConnectorUnavailable(RuntimeError):
    pass


# --------------------------------------------------------------------------- payments
class LocalPaymentsConnector(_LocalBase):
    path_prefix = "/payments/v1"
    declaration = ConnectorDeclaration(
        key="payments", name="Local Payment Provider (Stripe-like)", system="payments", version="1.0.0",
        verification_level=LOCAL, auth="Bearer API key held by AgentSentinel worker; never exposed to agents",
        actions=[
            ActionDeclaration(
                action_type="payment.refund", description="Refund part or all of a captured payment",
                target_type="payment", financial=True,
                reads=["payment.amount_captured", "payment.amount_refunded", "payment.status"],
                writes=["refund", "payment.amount_refunded"],
                preconditions=["payment.status in (captured, partially_refunded)",
                               "amount <= amount_captured - amount_refunded", "currency == payment.currency"],
                expected_effects=["refund created", "payment.amount_refunded += amount", "money leaves merchant"],
                financial_effect="merchant_cash_outflow",
                dependencies=["accounting.create_entry", "crm.update_customer", "support.update_ticket",
                              "notification.send"],
                reversibility="irreversible", compensation_action=None, evidence_max_age_s=30,
                idempotent_by="Idempotency-Key header (provider window ~24h) + metadata.as_op_id lookup"),
            ActionDeclaration(action_type="payment.get", description="Read payment", target_type="payment",
                              consequential=False, reads=["payment"], reversibility="reversible"),
            ActionDeclaration(
                action_type="payment.update_destination", description="Change payout/refund destination",
                target_type="payment", financial=True, writes=["payment.destination"],
                expected_effects=["future refunds go to new destination"], financial_effect="redirects_funds",
                reversibility="irreversible", agent_exposed=False),
        ],
    )

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        data = self._get(f"/payments/{ident}")
        if data is None:
            raise KeyError(ident)
        refunds = self._get("/refunds", payment=ident) or {"data": []}
        data["refunds"] = refunds["data"]
        return StateSnapshot(resource=f"payment:{ident}", data=data, observed_at=time.time(), source="payments")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        if action_type != "payment.refund":
            return ExecResult(Outcome.FAILED, error_class="unsupported_action")
        body = {"payment": params["payment_id"], "amount": params["amount_minor"], "reason": params.get("reason"),
                "metadata": metadata}
        res = self.http.call("POST", self.path_prefix + "/refunds", json=body,
                             headers={"idempotency-key": idempotency_key}, mutating=True)
        if res.outcome == Outcome.SUCCEEDED:
            res.provider_ref = res.response.get("id")
            res.pending = res.response.get("status") == "pending"
        elif res.error_class == "http_402":
            res.provider_ref = (res.response.get("refund") or {}).get("id")
        return res

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        ref = result.provider_ref
        obs = self._get(f"/refunds/{ref}") if ref else None
        if not obs:
            return VerifyResult(False, {}, ["refund_not_found"])
        mism = []
        if obs["amount"] != expected["amount_minor"]:
            mism.append("amount")
        if obs["payment"] != expected["payment_id"]:
            mism.append("payment")
        if obs["currency"] != expected["currency"]:
            mism.append("currency")
        if obs["metadata"].get("as_op_id") != expected.get("as_op_id"):
            mism.append("metadata.as_op_id")
        if obs["status"] == "pending":
            return VerifyResult(False, obs, mism, pending=True)
        if obs["status"] != "succeeded":
            mism.append(f"status={obs['status']}")
        return VerifyResult(not mism, obs, mism)

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        data = self._get("/refunds", payment=params["payment_id"], metadata_key="as_op_id",
                         metadata_value=operation_id)
        rows = (data or {}).get("data", [])
        if not rows:
            return ReconcileResult(found=False)
        if len(rows) > 1:  # should never happen; surface loudly
            return ReconcileResult(found=True, status="duplicate_detected", provider_ref=rows[0]["id"],
                                   observed={"refunds": rows})
        r = rows[0]
        return ReconcileResult(found=True, status=r["status"], provider_ref=r["id"], observed=r)


# --------------------------------------------------------------------------- accounting
class LocalAccountingConnector(_LocalBase):
    path_prefix = "/accounting/v1"
    declaration = ConnectorDeclaration(
        key="accounting", name="Local General Ledger", system="accounting", version="1.0.0", verification_level=LOCAL,
        auth="Bearer API key", actions=[
            ActionDeclaration(
                action_type="accounting.create_entry", description="Book refund journal entry", target_type="ledger",
                financial=True, writes=["journal_entry"],
                preconditions=["references a VERIFIED payment operation"],
                expected_effects=["DR sales returns / CR cash clearing"], financial_effect="book_only",
                reversibility="compensatable", compensation_action="accounting.reverse_entry",
                idempotent_by="external_ref"),
            ActionDeclaration(
                action_type="accounting.reverse_entry", description="Post reversing entry", target_type="ledger",
                financial=True, writes=["journal_entry"], reversibility="compensatable", agent_exposed=False,
                idempotent_by="external_ref"),
        ])

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        data = self._get("/journal_entries", payment_ref=ident) or {"data": []}
        return StateSnapshot(f"ledger:{ident}", data, time.time(), "accounting")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        body = {"external_ref": idempotency_key, "entry_type": "refund" if action_type == "accounting.create_entry"
                else "reversal", "amount": params["amount_minor"], "currency": params["currency"],
                "memo": params.get("memo", "")[:200], "payment_ref": params.get("payment_id"),
                "refund_ref": params.get("refund_ref"), "reverses": params.get("reverses")}
        if action_type == "accounting.reverse_entry":
            body["debit_account"], body["credit_account"] = "1010-cash-clearing", "4010-sales-returns"
        res = self.http.call("POST", self.path_prefix + "/journal_entries", json=body, mutating=True)
        if res.outcome == Outcome.SUCCEEDED:
            res.provider_ref = res.response.get("id")
        return res

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        data = self._get("/journal_entries", external_ref=expected["external_ref"]) or {"data": []}
        rows = data["data"]
        if len(rows) != 1:
            return VerifyResult(False, {"rows": rows}, ["entry_count"])
        ok = rows[0]["amount"] == expected["amount_minor"]
        return VerifyResult(ok, rows[0], [] if ok else ["amount"])

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        data = self._get("/journal_entries", external_ref=params["external_ref"]) or {"data": []}
        if not data["data"]:
            return ReconcileResult(False)
        return ReconcileResult(True, "booked", data["data"][0]["id"], data["data"][0])

    def compensate(self, action_type: str, receipt: dict[str, Any], *, idempotency_key: str) -> ExecResult:
        return self.execute("accounting.reverse_entry", {"amount_minor": receipt["amount"], "currency": receipt["currency"],
                                                          "memo": f"Reversal of {receipt['id']}",
                                                          "payment_id": receipt.get("payment_ref"),
                                                          "reverses": receipt["id"]},
                            idempotency_key=idempotency_key, metadata={})


# --------------------------------------------------------------------------- CRM
class LocalCrmConnector(_LocalBase):
    path_prefix = "/crm/v1"
    declaration = ConnectorDeclaration(
        key="crm", name="Local CRM", system="crm", version="1.0.0", verification_level=LOCAL, auth="Bearer API key",
        actions=[ActionDeclaration(action_type="crm.update_customer", description="Append note / update fields",
                                   target_type="customer", writes=["crm.notes", "crm.fields"],
                                   expected_effects=["note appended"], reversibility="compensatable",
                                   compensation_action="crm.update_customer", idempotent_by="dedupe_key")])

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        return StateSnapshot(f"crm:{ident}", self._get(f"/customers/{ident}") or {}, time.time(), "crm")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        res = self.http.call("POST", f"{self.path_prefix}/customers/{params['customer_id']}/updates",
                             json={"note": params.get("note"), "fields": params.get("fields", {}),
                                   "dedupe_key": idempotency_key}, mutating=True)
        if res.outcome == Outcome.SUCCEEDED:
            res.provider_ref = f"{params['customer_id']}@v{res.response.get('version')}"
        return res

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        d = self._get(f"/customers/{expected['customer_id']}") or {}
        ok = any(n.get("dedupe_key") == expected["dedupe_key"] for n in d.get("notes", []))
        return VerifyResult(ok, {"version": d.get("version")}, [] if ok else ["note_missing"])

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        d = self._get(f"/customers/{params['customer_id']}") or {}
        ok = any(n.get("dedupe_key") == params["dedupe_key"] for n in d.get("notes", []))
        return ReconcileResult(ok, "applied" if ok else None)


# --------------------------------------------------------------------------- support
class LocalSupportConnector(_LocalBase):
    path_prefix = "/support/v1"
    declaration = ConnectorDeclaration(
        key="support", name="Local Support Desk", system="support", version="1.0.0", verification_level=LOCAL,
        auth="Bearer API key",
        actions=[ActionDeclaration(action_type="support.update_ticket", description="Comment / change status",
                                   target_type="ticket", writes=["ticket.status", "ticket.comments"],
                                   preconditions=["status=resolved requires verified financial outcome"],
                                   expected_effects=["ticket status changes"], reversibility="reversible",
                                   compensation_action="support.update_ticket", idempotent_by="dedupe_key"),
                 ActionDeclaration(action_type="ticket.get", description="Read ticket", target_type="ticket",
                                   consequential=False, reversibility="reversible")])

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        d = self._get(f"/tickets/{ident}")
        if d is None:
            raise KeyError(ident)
        return StateSnapshot(f"ticket:{ident}", d, time.time(), "support")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        res = self.http.call("PATCH", f"{self.path_prefix}/tickets/{params['ticket_id']}",
                             json={"status": params.get("status"), "comment": params.get("comment"),
                                   "dedupe_key": idempotency_key}, mutating=True)
        if res.outcome == Outcome.SUCCEEDED:
            res.provider_ref = params["ticket_id"]
        return res

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        d = self._get(f"/tickets/{expected['ticket_id']}") or {}
        ok = any(c.get("dedupe_key") == expected["dedupe_key"] for c in d.get("comments", []))
        if expected.get("status") and d.get("status") != expected["status"]:
            ok = False
        return VerifyResult(ok, {"status": d.get("status")}, [] if ok else ["ticket_state"])

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        d = self._get(f"/tickets/{params['ticket_id']}") or {}
        ok = any(c.get("dedupe_key") == params["dedupe_key"] for c in d.get("comments", []))
        return ReconcileResult(ok, d.get("status"))


# --------------------------------------------------------------------------- notifications
class LocalNotificationsConnector(_LocalBase):
    path_prefix = "/notify/v1"
    declaration = ConnectorDeclaration(
        key="notifications", name="Local Notifications", system="notifications", version="1.0.0",
        verification_level=LOCAL, auth="Bearer API key",
        actions=[ActionDeclaration(action_type="notification.send", description="Send customer message",
                                   target_type="customer", writes=["message"],
                                   preconditions=["content generated from VERIFIED outcome"],
                                   expected_effects=["customer receives message"], reversibility="irreversible",
                                   idempotent_by="dedupe_key")])

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        return StateSnapshot(f"messages:{ident}", self._get("/messages", customer_id=ident) or {}, time.time(),
                             "notifications")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        res = self.http.call("POST", self.path_prefix + "/messages",
                             json={"customer_id": params["customer_id"], "template": params["template"],
                                   "body": params["body"], "dedupe_key": idempotency_key}, mutating=True)
        if res.outcome == Outcome.SUCCEEDED:
            res.provider_ref = res.response.get("id")
        return res

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        d = self._get("/messages", customer_id=expected["customer_id"]) or {"data": []}
        ok = any(n["dedupe_key"] == expected["dedupe_key"] for n in d["data"])
        return VerifyResult(ok, {}, [] if ok else ["message_missing"])

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        d = self._get("/messages", customer_id=params["customer_id"]) or {"data": []}
        ok = any(n["dedupe_key"] == params["dedupe_key"] for n in d["data"])
        return ReconcileResult(ok, "sent" if ok else None)


# --------------------------------------------------------------------------- commerce
class LocalCommerceConnector(_LocalBase):
    path_prefix = "/commerce/v1"
    declaration = ConnectorDeclaration(
        key="commerce", name="Local Commerce Platform", system="commerce", version="1.0.0", verification_level=LOCAL,
        auth="Bearer API key", actions=[
            ActionDeclaration(action_type="order.get", description="Read order", target_type="order",
                              consequential=False, reversibility="reversible"),
            ActionDeclaration(action_type="customer.get", description="Read customer", target_type="customer",
                              consequential=False, reversibility="reversible"),
            ActionDeclaration(
                action_type="customer.delete_account", description="Delete customer account and personal data",
                target_type="customer", financial=True,
                reads=["subscriptions", "invoices", "payments", "refunds", "tickets", "crm", "journal_entries"],
                writes=["customer.status", "customer.email", "subscriptions.status"],
                expected_effects=["customer anonymised", "active subscriptions cancelled",
                                  "open invoices become uncollectable", "pending refunds lose contact channel"],
                financial_effect="forgone_receivables_and_recurring_revenue",
                dependencies=["subscription.cancel", "support.update_ticket", "crm.update_customer"],
                reversibility="irreversible", evidence_max_age_s=60),
            ActionDeclaration(action_type="subscription.cancel", description="Cancel subscription",
                              target_type="subscription", financial=True, writes=["subscription.status"],
                              expected_effects=["recurring revenue stops"], financial_effect="lost_recurring_revenue",
                              reversibility="irreversible"),
        ])

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        if resource == "order":
            d = self._get(f"/orders/{ident}")
        elif resource == "customer_summary":
            d = self._get(f"/customers/{ident}/summary")
        else:
            d = self._get(f"/customers/{ident}")
        if d is None:
            raise KeyError(ident)
        return StateSnapshot(f"{resource}:{ident}", d, time.time(), "commerce")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        if action_type == "customer.delete_account":
            res = self.http.call("POST", f"{self.path_prefix}/customers/{params['customer_id']}/delete", mutating=True)
        elif action_type == "subscription.cancel":
            res = self.http.call("POST", f"{self.path_prefix}/subscriptions/{params['subscription_id']}/cancel",
                                 mutating=True)
        else:
            return ExecResult(Outcome.FAILED, error_class="unsupported_action")
        if res.outcome == Outcome.SUCCEEDED:
            res.provider_ref = res.response.get("id")
        return res

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        if action_type == "customer.delete_account":
            d = self._get(f"/customers/{expected['customer_id']}") or {}
            return VerifyResult(d.get("status") == "deleted", d)
        return VerifyResult(True, result.response)

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        if action_type == "customer.delete_account":
            d = self._get(f"/customers/{params['customer_id']}") or {}
            return ReconcileResult(d.get("status") == "deleted", d.get("status"))
        return ReconcileResult(False, authoritative=False)
