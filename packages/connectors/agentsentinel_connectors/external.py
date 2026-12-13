"""Adapters for real external systems, written against official API documentation.

VERIFICATION LEVEL: implemented_externally_untested. None of these has been exercised against a real sandbox
account from this repository (no credentials were available). They are excluded from the default runtime registry
and can be enabled per tenant once credentials are configured and contract tests pass against the vendor sandbox.

Docs used (accessed 2026-12-12):
* Stripe refunds + idempotency: https://docs.stripe.com/api/refunds , https://docs.stripe.com/api/idempotent_requests
* Slack chat.postMessage: https://api.slack.com/methods/chat.postMessage
* Zendesk tickets: https://developer.zendesk.com/api-reference/ticketing/tickets/tickets/
* Salesforce REST sObjects: https://developer.salesforce.com/docs/atlas.en-us.api_rest.meta/api_rest/
* GitHub issue comments: https://docs.github.com/en/rest/issues/comments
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

UNTESTED = VerificationLevel.IMPLEMENTED_EXTERNALLY_UNTESTED


class StripeConnector(Connector):
    """Stripe refunds in TEST MODE only (refuses live keys)."""

    declaration = ConnectorDeclaration(
        key="stripe", name="Stripe (test mode)", system="payments", version="0.1.0", verification_level=UNTESTED,
        auth="Secret key sk_test_* from secret manager; live keys refused",
        actions=[ActionDeclaration(action_type="payment.refund", description="Create refund on a PaymentIntent",
                                   target_type="payment_intent", financial=True, financial_effect="merchant_cash_outflow",
                                   reversibility="irreversible",
                                   idempotent_by="Idempotency-Key (24h) + metadata[as_op_id] search")])

    def __init__(self, api_key: str, timeout_s: float = 10.0, base_url: str = "https://api.stripe.com"):
        if not api_key.startswith("sk_test_"):
            raise ValueError("StripeConnector only accepts test-mode keys (sk_test_*)")
        self.key = api_key
        self.base = base_url
        self.timeout = timeout_s
        self.breaker = CircuitBreaker()

    def _req(self, method: str, path: str, *, data: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
             headers: dict[str, str] | None = None, mutating: bool = False) -> ExecResult:
        t0 = time.perf_counter()
        try:
            r = httpx.request(method, self.base + path, data=data, params=params, auth=(self.key, ""),
                              headers=headers or {}, timeout=self.timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return ExecResult(Outcome.FAILED, error_class="connect", retryable=True)
        except httpx.HTTPError as e:
            return ExecResult(Outcome.UNKNOWN if mutating else Outcome.FAILED, error_class=type(e).__name__)
        ms = int((time.perf_counter() - t0) * 1000)
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code >= 500:
            return ExecResult(Outcome.UNKNOWN if mutating else Outcome.FAILED, error_class=f"http_{r.status_code}",
                              response=body, latency_ms=ms)
        if r.status_code >= 400:
            return ExecResult(Outcome.FAILED, error_class=f"http_{r.status_code}", response=body, latency_ms=ms,
                              retryable=r.status_code in (409, 429))
        return ExecResult(Outcome.SUCCEEDED, provider_ref=body.get("id"), response=body, latency_ms=ms)

    def health(self) -> dict[str, Any]:
        res = self._req("GET", "/v1/balance")
        return {"connector": "stripe", "healthy": res.outcome == Outcome.SUCCEEDED, "verification_level": UNTESTED}

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        res = self._req("GET", f"/v1/payment_intents/{ident}", params={"expand[]": "latest_charge"})
        if res.outcome != Outcome.SUCCEEDED:
            raise KeyError(ident)
        ch = res.response.get("latest_charge") or {}
        data = {"id": ident, "amount_captured": ch.get("amount_captured", 0), "amount_refunded": ch.get("amount_refunded", 0),
                "currency": res.response.get("currency", "").upper(), "status": res.response.get("status")}
        return StateSnapshot(f"payment:{ident}", data, time.time(), "stripe")

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        data = {"payment_intent": params["payment_id"], "amount": str(params["amount_minor"])}
        if params.get("reason") in ("duplicate", "fraudulent", "requested_by_customer"):
            data["reason"] = params["reason"]
        for k, v in metadata.items():
            data[f"metadata[{k}]"] = v
        return self._req("POST", "/v1/refunds", data=data, headers={"Idempotency-Key": idempotency_key}, mutating=True)

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        res = self._req("GET", f"/v1/refunds/{result.provider_ref}")
        obs = res.response
        mism = [k for k, ok in (("amount", obs.get("amount") == expected["amount_minor"]),
                                ("status", obs.get("status") == "succeeded")) if not ok]
        return VerifyResult(not mism, obs, mism, pending=obs.get("status") == "pending")

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        # Stripe Search API: metadata search (eventual consistency; result is not authoritative if empty)
        res = self._req("GET", "/v1/refunds", params={"payment_intent": params["payment_id"], "limit": 100})
        for r in res.response.get("data", []):
            if r.get("metadata", {}).get("as_op_id") == operation_id:
                return ReconcileResult(True, r.get("status"), r.get("id"), r)
        return ReconcileResult(False, authoritative=res.outcome == Outcome.SUCCEEDED)


class SlackNotifier:
    """chat.postMessage via bot token (untested)."""

    def __init__(self, bot_token: str):
        self.token = bot_token

    def post(self, channel: str, text: str) -> dict[str, Any]:
        r = httpx.post("https://slack.com/api/chat.postMessage", json={"channel": channel, "text": text},
                       headers={"authorization": f"Bearer {self.token}"}, timeout=10)
        return r.json()


class ZendeskSupport:
    """Update ticket status + private comment (untested)."""

    def __init__(self, subdomain: str, email: str, api_token: str):
        self.base = f"https://{subdomain}.zendesk.com/api/v2"
        self.auth = (f"{email}/token", api_token)

    def update_ticket(self, ticket_id: str, status: str | None, comment: str) -> dict[str, Any]:
        body: dict[str, Any] = {"ticket": {"comment": {"body": comment, "public": False}}}
        if status:
            body["ticket"]["status"] = "solved" if status == "resolved" else status
        r = httpx.put(f"{self.base}/tickets/{ticket_id}.json", json=body, auth=self.auth, timeout=10)
        return r.json()


class SalesforceCrm:
    """Create a Task on a Contact via REST sObjects (untested)."""

    def __init__(self, instance_url: str, access_token: str, api_version: str = "v61.0"):
        self.base = f"{instance_url}/services/data/{api_version}"
        self.h = {"authorization": f"Bearer {access_token}"}

    def add_note(self, contact_id: str, subject: str, description: str) -> dict[str, Any]:
        r = httpx.post(f"{self.base}/sobjects/Task", json={"WhoId": contact_id, "Subject": subject[:255],
                                                            "Description": description}, headers=self.h, timeout=10)
        return r.json()


class GitHubIssues:
    """Comment on an issue (used for incident hand-off) (untested)."""

    def __init__(self, token: str):
        self.h = {"authorization": f"Bearer {token}", "accept": "application/vnd.github+json"}

    def comment(self, owner: str, repo: str, number: int, body: str) -> dict[str, Any]:
        r = httpx.post(f"https://api.github.com/repos/{owner}/{repo}/issues/{number}/comments", json={"body": body},
                       headers=self.h, timeout=10)
        return r.json()


EXTERNAL_DECLARATIONS = [
    StripeConnector.declaration,
    ConnectorDeclaration(key="slack", name="Slack notifications", system="notifications", version="0.1.0",
                         verification_level=UNTESTED, auth="Bot token",
                         actions=[ActionDeclaration(action_type="notification.send", description="Post message",
                                                    target_type="channel", reversibility="irreversible")]),
    ConnectorDeclaration(key="zendesk", name="Zendesk Support", system="support", version="0.1.0",
                         verification_level=UNTESTED, auth="API token",
                         actions=[ActionDeclaration(action_type="support.update_ticket", description="Update ticket",
                                                    target_type="ticket", reversibility="reversible")]),
    ConnectorDeclaration(key="salesforce", name="Salesforce CRM", system="crm", version="0.1.0",
                         verification_level=UNTESTED, auth="OAuth access token",
                         actions=[ActionDeclaration(action_type="crm.update_customer", description="Create Task",
                                                    target_type="contact", reversibility="compensatable")]),
    ConnectorDeclaration(key="github", name="GitHub (incident hand-off)", system="engineering", version="0.1.0",
                         verification_level=UNTESTED, auth="Fine-grained token",
                         actions=[ActionDeclaration(action_type="incident.comment", description="Issue comment",
                                                    target_type="issue", consequential=False, reversibility="reversible")]),
]
