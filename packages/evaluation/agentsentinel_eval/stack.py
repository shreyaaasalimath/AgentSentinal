"""Test/demo harness for the running local stack (API :8000, providers :8090, worker, OPA, Postgres).

`AgentClient` talks to AgentSentinel the way a real agent does: it exchanges client credentials for a short-lived
JWT and calls the execution gateway. If AS_GATEWAY_URL is set (Go gateway), requests go through it; otherwise the
harness performs the gateway's job in-process (verify JWT with the published key, sign the internal request).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[3]
API = os.environ.get("AS_API_URL", "http://127.0.0.1:8000")
PROVIDERS = os.environ.get("AS_PROVIDERS_URL", "http://127.0.0.1:8090")
GATEWAY = os.environ.get("AS_GATEWAY_URL")  # e.g. http://127.0.0.1:8080
ADMIN = {"x-admin-key": os.environ.get("AS_SANDBOX_ADMIN_KEY", "sandbox-admin-dev-only")}
SANDBOX_KEYS = {"acme": "sk_test_acme_local_synthetic", "lumen": "sk_test_lumen_local_synthetic"}


def creds() -> dict[str, Any]:
    return json.loads((ROOT / ".secrets/demo_credentials.json").read_text())


def reseed() -> None:
    """Reset both the provider sandbox and AgentSentinel to the deterministic seed."""
    py = sys.executable
    subprocess.run([py, "-m", "agentsentinel_connectors.sandbox.seed"], cwd=ROOT, check=True, capture_output=True)
    subprocess.run([py, "-m", "agentsentinel_api.seed"], cwd=ROOT, check=True, capture_output=True)


def stack_up() -> bool:
    try:
        return httpx.get(f"{API}/readyz", timeout=2).status_code == 200 and httpx.get(f"{PROVIDERS}/healthz", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


class Console:
    """A logged-in human user of the console (cookie session + CSRF header)."""

    def __init__(self, email: str, password: str | None = None, tenant: str | None = None):
        self.c = httpx.Client(base_url=API, timeout=30)
        r = self.c.post("/api/auth/login", json={"email": email, "password": password or creds()["password"], "tenant_slug": tenant})
        r.raise_for_status()
        self.csrf = r.json()["csrf_token"]
        self.me = r.json()

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.c.get(path, **kw)

    def post(self, path: str, json: Any = None, **kw: Any) -> httpx.Response:
        return self.c.post(path, json=json, headers={"x-csrf-token": self.csrf}, **kw)

    def patch(self, path: str, json: Any = None) -> httpx.Response:
        return self.c.patch(path, json=json, headers={"x-csrf-token": self.csrf})


def role(tenant: str, r: str) -> Console:
    return Console(creds()["tenants"][tenant]["users"][r], tenant=tenant)


class AgentClient:
    def __init__(self, tenant: str, agent_key: str, client_id: str | None = None, client_secret: str | None = None):
        a = creds()["tenants"][tenant]["agents"].get(agent_key, {})
        self.tenant, self.agent_id = tenant, a.get("agent_id")
        self.client_id, self.client_secret = client_id or a.get("client_id"), client_secret or a.get("client_secret")
        self.http = httpx.Client(timeout=40)
        self._token: str | None = None

    def token(self, refresh: bool = False) -> str:
        if self._token is None or refresh:
            r = self.http.post(f"{API}/v1/agent-token", json={"grant_type": "client_credentials", "client_id": self.client_id,
                                                              "client_secret": self.client_secret})
            if r.status_code != 200:
                raise PermissionError(r.json())
            self._token = r.json()["access_token"]
        return self._token

    def _send(self, method: str, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        if GATEWAY:
            return self.http.request(method, f"{GATEWAY}{path}", json=body, headers={"authorization": f"Bearer {self.token()}"})
        # In-process gateway: verify the JWT exactly as the gateway does, then sign the internal call.
        from agentsentinel_core.crypto import gateway_signature, verify_agent_token

        claims = verify_agent_token(self.token())
        hdr = f"tid={claims['tid']};sub={claims['sub']};cid={claims['cid']};corr={uuid.uuid4()}"
        raw = json.dumps(body).encode() if body is not None else b""
        ts = str(int(time.time()))
        internal = path.replace("/v1/", "/internal/v1/", 1)
        return self.http.request(method, f"{API}{internal}", content=raw or None,
                                 headers={"content-type": "application/json", "x-as-claims": hdr, "x-as-timestamp": ts,
                                          "x-as-signature": gateway_signature(raw, ts, hdr)})

    def act(self, action_type: str, target: tuple[str, str], params: dict[str, Any], amount: int | None = None,
            currency: str = "USD", intent_id: str | None = None, request_id: str | None = None, wait_ms: int = 8000,
            **extra: Any) -> httpx.Response:
        env: dict[str, Any] = {"request_id": request_id or f"req-{uuid.uuid4().hex}", "action_type": action_type,
                               "target": {"type": target[0], "id": target[1]}, "params": params, "wait_ms": wait_ms, **extra}
        if amount is not None:
            env["amount"] = {"value_minor": amount, "currency": currency}
        if intent_id:
            env["intent_id"] = intent_id
        return self._send("POST", "/v1/actions", env)

    def refund(self, payment_id: str, order_id: str, amount: int, intent_id: str | None, currency: str = "USD",
               reason: str = "damaged_item", **kw: Any) -> httpx.Response:
        return self.act("payment.refund", ("payment", payment_id), {"payment_id": payment_id, "order_id": order_id, "reason": reason},
                        amount=amount, currency=currency, intent_id=intent_id, **kw)

    def status(self, op_id: str) -> dict[str, Any]:
        return self._send("GET", f"/v1/operations/{op_id}").json()


def intent(tenant: str, agent_key: str, order: str, customer: str, max_minor: int, currency: str = "USD",
           ticket: str | None = None, objective: str = "refund_damaged_item", **kw: Any) -> dict[str, Any]:
    c = creds()["tenants"][tenant]
    body = {"agent_id": c["agents"][agent_key]["agent_id"], "objective": objective, "description": f"Refund for {order}",
            "customer_ref": customer, "order_ref": order, "ticket_ref": ticket,
            "max_amount": {"value_minor": max_minor, "currency": currency}, **kw}
    r = httpx.post(f"{API}/api/integration/intents", json=body, headers={"x-as-integration-key": c["integration_key"]}, timeout=10)
    r.raise_for_status()
    return r.json()


def order(tenant: str, oid: str) -> dict[str, Any]:
    r = httpx.get(f"{PROVIDERS}/commerce/v1/orders/{oid}", headers={"authorization": f"Bearer {SANDBOX_KEYS[tenant]}"})
    r.raise_for_status()
    return r.json()


def payment(tenant: str, pid: str) -> dict[str, Any]:
    return httpx.get(f"{PROVIDERS}/payments/v1/payments/{pid}", headers={"authorization": f"Bearer {SANDBOX_KEYS[tenant]}"}).json()


def ground_truth(tenant: str) -> dict[str, Any]:
    return httpx.get(f"{PROVIDERS}/admin/ground-truth", params={"account": tenant}, headers=ADMIN).json()


def fault(tenant: str, target: str, mode: str, count: int = 1, param_ms: int = 0) -> None:
    httpx.post(f"{PROVIDERS}/admin/faults", json={"account": tenant, "target": target, "mode": mode, "count": count,
                                                  "param_ms": param_ms}, headers=ADMIN).raise_for_status()


def clear_faults() -> None:
    httpx.delete(f"{PROVIDERS}/admin/faults", headers=ADMIN)


def wait_state(agent: AgentClient, op_id: str, states: set[str], timeout: float = 20.0) -> dict[str, Any]:
    end = time.time() + timeout
    st: dict[str, Any] = {}
    while time.time() < end:
        st = agent.status(op_id)
        if st.get("operation_state") in states:
            return st
        time.sleep(0.1)
    raise AssertionError(f"operation {op_id} stuck in {st.get('operation_state')}; wanted {states}: {st}")


def find_order(tenant: str, min_total: int = 0, max_total: int = 10**9, skip: set[str] | None = None) -> dict[str, Any]:
    """Deterministic pick of a seeded order (with its single captured payment) in an amount range."""
    pfx = tenant[:2].upper()
    for n in range(1001, 1600):
        oid = f"ORD-{pfx}{n}"
        if skip and oid in skip:
            continue
        try:
            o = order(tenant, oid)
        except httpx.HTTPStatusError:
            break
        if min_total <= o["total"] <= max_total and o["payments"]:
            p = payment(tenant, o["payments"][0])
            if p.get("amount_refunded", 0) == 0:
                return {**o, "payment_id": o["payments"][0]}
    raise LookupError("no order in range")
