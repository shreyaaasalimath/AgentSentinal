"""A07 / T12: authentication, sessions and CSRF."""
import httpx

from tests.support import harness as h


def test_wrong_password_rejected_without_detail():
    r = httpx.post(f"{h.API}/api/auth/login", json={"email": "owner@acme.example.com", "password": "wrong-password-123"})
    assert r.status_code == 401
    r2 = httpx.post(f"{h.API}/api/auth/login", json={"email": "nobody@acme.example.com", "password": "wrong-password-123"})
    assert r2.status_code == 401 and r.json() == r2.json()  # no user enumeration


def test_session_is_usable_immediately_after_login():
    """Regression: the session row must be committed before the login response is sent."""
    for _ in range(25):
        c = h.role("acme", "viewer")
        assert c.get("/api/auth/me").status_code == 200


def test_mutation_without_csrf_header_rejected():
    c = h.role("acme", "owner")
    r = c.c.patch("/api/org/settings", json={"retention_days": 400})  # cookie but no CSRF header
    assert r.status_code == 403 and r.json()["code"] == "CSRF_TOKEN_INVALID"
    r = c.c.patch("/api/org/settings", json={"retention_days": 400}, headers={"x-csrf-token": "forged"})
    assert r.status_code == 403


def test_logout_revokes_session():
    c = h.role("acme", "viewer")
    assert c.post("/api/auth/logout").status_code in (200, 204)
    assert c.get("/api/auth/me").status_code == 401


def test_session_cookie_flags():
    r = httpx.post(f"{h.API}/api/auth/login", json={"email": "viewer@acme.example.com", "password": h.creds()["password"]})
    cookies = [v for k, v in r.headers.multi_items() if k == "set-cookie"]
    ses = next(c for c in cookies if c.startswith("as_session="))
    assert "HttpOnly" in ses and "samesite=lax" in ses.lower()


def test_integration_key_required_and_checked():
    body = {"agent_id": h.creds()["tenants"]["acme"]["agents"]["refund-agent"]["agent_id"], "objective": "refund_damaged_item",
            "description": "x", "order_ref": "ORD-AC1001", "max_amount": {"value_minor": 100, "currency": "USD"}}
    assert httpx.post(f"{h.API}/api/integration/intents", json=body).status_code == 401
    assert httpx.post(f"{h.API}/api/integration/intents", json=body, headers={"x-as-integration-key": "ik_forged"}).status_code == 401


def test_agent_token_exchange_rejects_bad_secret():
    a = h.creds()["tenants"]["acme"]["agents"]["refund-agent"]
    r = httpx.post(f"{h.API}/v1/agent-token", json={"grant_type": "client_credentials", "client_id": a["client_id"],
                                                    "client_secret": a["client_secret"] + "x"})
    assert r.status_code == 401
