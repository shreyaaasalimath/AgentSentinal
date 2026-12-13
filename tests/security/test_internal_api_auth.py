"""T5: the internal decision API only accepts calls signed by the gateway; the gateway only accepts valid agent tokens."""
import base64
import json
import time
import uuid

import httpx
import pytest
from agentsentinel_core.crypto import gateway_signature

from tests.support import harness as h

ENV = {"request_id": "sec-1", "action_type": "payment.get", "target": {"type": "payment", "id": "pay_acme_00001"},
       "params": {"payment_id": "pay_acme_00001"}}


def _claims():
    a = h.creds()["tenants"]["acme"]["agents"]["refund-agent"]
    tid = h.role("acme", "viewer").me["tenant"]["id"]
    return f"tid={tid};sub={a['agent_id']};cid={uuid.uuid4()};corr=x"


def test_internal_api_requires_signature():
    r = httpx.post(f"{h.API}/internal/v1/actions", json=ENV)
    assert r.status_code == 401


def test_internal_api_rejects_forged_signature_and_stale_timestamp():
    raw = json.dumps(ENV).encode()
    hdr = _claims()
    ts = str(int(time.time()))
    r = httpx.post(f"{h.API}/internal/v1/actions", content=raw, headers={
        "content-type": "application/json", "x-as-claims": hdr, "x-as-timestamp": ts, "x-as-signature": "00" * 32})
    assert r.status_code == 401
    old = str(int(time.time()) - 600)
    r = httpx.post(f"{h.API}/internal/v1/actions", content=raw, headers={
        "content-type": "application/json", "x-as-claims": hdr, "x-as-timestamp": old, "x-as-signature": gateway_signature(raw, old, hdr)})
    assert r.status_code == 401 and r.json()["code"] == "GATEWAY_SIGNATURE_EXPIRED"


def test_signature_covers_body():
    raw = json.dumps(ENV).encode()
    hdr, ts = _claims(), str(int(time.time()))
    sig = gateway_signature(raw, ts, hdr)
    tampered = json.dumps({**ENV, "request_id": "sec-2"}).encode()
    r = httpx.post(f"{h.API}/internal/v1/actions", content=tampered, headers={
        "content-type": "application/json", "x-as-claims": hdr, "x-as-timestamp": ts, "x-as-signature": sig})
    assert r.status_code == 401


def _b64(d: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize("token", [
    "not-a-jwt",
    _b64({"alg": "none", "typ": "JWT"}) + "." + _b64({"sub": "x", "tid": "y", "exp": 9999999999}) + ".",
    _b64({"alg": "HS256", "typ": "JWT", "kid": "k"}) + "." + _b64({"sub": "x", "tid": "y", "exp": 9999999999}) + ".c2ln",
])
def test_gateway_rejects_forged_tokens(gateway, token):
    r = httpx.post(f"{gateway}/v1/actions", json=ENV, headers={"authorization": f"Bearer {token}"})
    assert r.status_code == 401


def test_gateway_rejects_tampered_valid_token(gateway):
    tok = h.AgentClient("acme", "refund-agent").token()
    head, payload, sig = tok.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    claims["tid"] = str(uuid.uuid4())
    forged = f"{head}.{_b64(claims)}.{sig}"
    r = httpx.post(f"{gateway}/v1/actions", json=ENV, headers={"authorization": f"Bearer {forged}"})
    assert r.status_code == 401


def test_gateway_requires_auth(gateway):
    assert httpx.post(f"{gateway}/v1/actions", json=ENV).status_code == 401
    assert httpx.post(f"{gateway}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
