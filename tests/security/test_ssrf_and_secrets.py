"""A10 SSRF, T6 credential exposure, T13 webhook forgery."""
import hashlib
import hmac
import json
import time

import httpx
import pytest

from tests.support import harness as h

SECRET_FIELDS = ("password_hash", "secret_hash", "token_hash", "integration_key_hash", "client_secret")


def test_custom_rego_with_network_builtins_rejected():
    c = h.role("acme", "owner")
    pol = c.get("/api/policies").json()
    for bad in ('package ext\nimport rego.v1\ndeny contains "x" if { http.send({"method": "get", "url": "http://169.254.169.254/"}) }',
                'package ext\nimport rego.v1\ndeny contains "x" if { opa.runtime().env.AS_SECRET_KEY }'):
        pv = c.post("/api/policies", json={"name": "ssrf attempt", "custom_rego": bad, "base_version_id": pol["active_version_id"]}).json()
        v = c.post(f"/api/policies/{pv['id']}/validate", json={}).json()
        assert not v["validation"]["ok"], v["validation"]
        r = c.post(f"/api/policies/{pv['id']}/publish", json={"note": "should fail", "require_twin": False})
        assert r.status_code in (400, 409, 422), r.text


def test_connector_config_accepts_references_not_secrets_or_urls():
    c = h.role("acme", "owner")
    r = c.c.put("/api/connectors/config", json={"connector_key": "payments", "implementation": "stripe",
                                                "secret_ref": "sk_live_abc123", "config": {}}, headers={"x-csrf-token": c.csrf})
    assert r.status_code in (400, 422)
    r = c.c.put("/api/connectors/config", json={"connector_key": "payments", "implementation": "http://169.254.169.254",
                                                "secret_ref": "STRIPE_KEY", "config": {}}, headers={"x-csrf-token": c.csrf})
    assert r.status_code == 422


@pytest.mark.parametrize("path", ["/api/auth/me", "/api/org", "/api/agents", "/api/team", "/api/billing"])
def test_no_secret_material_in_responses(path):
    body = h.role("acme", "owner").get(path).text
    for f in SECRET_FIELDS:
        assert f not in body, (path, f)


def test_agent_detail_does_not_expose_credential_hashes():
    c = h.role("acme", "owner")
    aid = h.creds()["tenants"]["acme"]["agents"]["refund-agent"]["agent_id"]
    body = c.get(f"/api/agents/{aid}").text
    assert "secret_hash" not in body and h.creds()["tenants"]["acme"]["agents"]["refund-agent"]["client_secret"] not in body


def test_provider_webhook_requires_valid_signature():
    payload = json.dumps({"id": "evt_sec_1", "type": "refund.updated", "data": {"id": "re_x"}}).encode()
    r = httpx.post(f"{h.API}/api/webhooks/providers/payments", content=payload,
                   headers={"content-type": "application/json", "x-sandbox-timestamp": str(int(time.time())),
                            "x-sandbox-signature": hmac.new(b"wrong", payload, hashlib.sha256).hexdigest()})
    assert r.status_code in (400, 401)
