"""AgentSentinel Python SDK for agent developers.

    from agentsentinel_sdk import AgentSentinel
    sentinel = AgentSentinel(gateway_url, token_url, client_id, client_secret)
    d = sentinel.refund(payment_id="pay_1", order_id="ORD-1", amount_minor=2500, currency="USD",
                        reason="damaged_item", intent_id=intent_id)
    if d.allowed: ...

Design rules the SDK follows for you:
* one request_id per logical attempt, reused on every retry of that attempt (safe retries);
* retries only on transport errors / 503 / 429 and always with the same request_id and payload;
* money is passed as integer minor units; floats raise TypeError.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx

__all__ = ["AgentSentinel", "Decision", "AgentSentinelError"]
__version__ = "0.1.0"


class AgentSentinelError(Exception):
    pass


@dataclass
class Decision:
    outcome: str
    reason_codes: list[str] = field(default_factory=list)
    operation_id: str | None = None
    operation_state: str | None = None
    approval_id: str | None = None
    receipt: dict[str, Any] | None = None
    next_actions: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    http_status: int = 0

    @property
    def allowed(self) -> bool:
        return self.outcome == "ALLOW"

    @property
    def completed(self) -> bool:
        return self.operation_state == "COMMITTED"

    @property
    def needs_approval(self) -> bool:
        return self.outcome == "REQUIRE_APPROVAL"

    @classmethod
    def from_json(cls, d: dict[str, Any], status: int) -> Decision:
        return cls(outcome=d.get("outcome", "DENY"), reason_codes=d.get("reason_codes", []), operation_id=d.get("operation_id"),
                   operation_state=d.get("operation_state"), approval_id=d.get("approval_id"), receipt=d.get("receipt"),
                   next_actions=d.get("next_actions", []), raw=d, http_status=status)


class AgentSentinel:
    def __init__(self, gateway_url: str, token_url: str, client_id: str, client_secret: str, *, timeout_s: float = 40.0,
                 max_retries: int = 3):
        self.gateway = gateway_url.rstrip("/")
        self.token_url = token_url
        self._cid, self._secret = client_id, client_secret
        self._http = httpx.Client(timeout=timeout_s)
        self._token: str | None = None
        self._exp = 0.0
        self.max_retries = max_retries

    # ------------------------------------------------------------------ auth
    def _bearer(self) -> str:
        if self._token is None or time.time() > self._exp - 60:
            r = self._http.post(self.token_url, json={"grant_type": "client_credentials", "client_id": self._cid,
                                                      "client_secret": self._secret})
            if r.status_code != 200:
                raise AgentSentinelError(f"token exchange failed: {r.status_code} {r.text[:200]}")
            body = r.json()
            self._token, self._exp = body["access_token"], time.time() + body["expires_in"]
        return self._token

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        delay = 0.25
        for attempt in range(self.max_retries + 1):
            try:
                r = self._http.request(method, self.gateway + path, json=body,
                                       headers={"authorization": f"Bearer {self._bearer()}"})
            except httpx.TransportError:
                if attempt == self.max_retries:
                    raise
            else:
                if r.status_code == 401 and attempt == 0:
                    self._token = None  # token may have expired; retry once with a fresh one
                    continue
                if r.status_code not in (429, 503) or attempt == self.max_retries:
                    return r.status_code, r.json()
            time.sleep(delay)
            delay = min(delay * 2, 4.0)
        raise AgentSentinelError("unreachable")

    # ------------------------------------------------------------------ actions
    def act(self, action_type: str, *, target_type: str, target_id: str, params: dict[str, Any],
            amount_minor: int | None = None, currency: str | None = None, intent_id: str | None = None,
            request_id: str | None = None, wait_ms: int = 8000, dry_run: bool = False) -> Decision:
        if amount_minor is not None and not isinstance(amount_minor, int) or isinstance(amount_minor, bool):
            raise TypeError("amount_minor must be an integer number of minor units")
        env: dict[str, Any] = {"request_id": request_id or f"sdk-{uuid.uuid4().hex}", "action_type": action_type,
                               "target": {"type": target_type, "id": target_id}, "params": params, "wait_ms": wait_ms,
                               "dry_run": dry_run}
        if amount_minor is not None:
            env["amount"] = {"value_minor": amount_minor, "currency": currency}
        if intent_id:
            env["intent_id"] = intent_id
        status, body = self._request("POST", "/v1/actions", env)
        return Decision.from_json(body, status)

    def refund(self, *, payment_id: str, order_id: str, amount_minor: int, currency: str, reason: str,
               intent_id: str, note: str | None = None, request_id: str | None = None, wait_ms: int = 8000) -> Decision:
        params = {"payment_id": payment_id, "order_id": order_id, "reason": reason}
        if note:
            params["note"] = note
        return self.act("payment.refund", target_type="payment", target_id=payment_id, params=params,
                        amount_minor=amount_minor, currency=currency, intent_id=intent_id, request_id=request_id,
                        wait_ms=wait_ms)

    def read(self, action_type: str, resource_id: str) -> dict[str, Any]:
        d = self.act(action_type, target_type=action_type.split(".")[0], target_id=resource_id, params={"id": resource_id})
        if not d.allowed:
            raise AgentSentinelError(f"read denied: {d.reason_codes}")
        return (d.receipt or {}).get("data", {})

    def status(self, operation_id: str) -> Decision:
        status, body = self._request("GET", f"/v1/operations/{operation_id}")
        return Decision.from_json(body, status)

    def wait(self, operation_id: str, *, until: tuple[str, ...] = ("COMMITTED", "FAILED", "DENIED", "CANCELLED",
                                                                     "MANUAL_RECONCILIATION_REQUIRED"),
             timeout_s: float = 60.0, poll_s: float = 0.5) -> Decision:
        end = time.time() + timeout_s
        d = self.status(operation_id)
        while d.operation_state not in until and time.time() < end:
            time.sleep(poll_s)
            d = self.status(operation_id)
        return d

    def tools(self) -> list[dict[str, Any]]:
        return self._request("GET", "/v1/tools")[1]["tools"]
