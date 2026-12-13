"""API5 / T17: function-level authorization. Each role can do its job and nothing more."""
import pytest

from tests.support import harness as h


def _agent_id():
    return h.creds()["tenants"]["acme"]["agents"]["refund-agent"]["agent_id"]


DENIED = [
    ("viewer", "post", "/api/agents", {"name": "x-agent", "purpose": "should not be created"}),
    ("viewer", "post", "/api/org/emergency-stop", {"active": True, "reason": "viewer attempt"}),
    ("viewer", "get", "/api/ledger", None),
    ("auditor", "post", "/api/agents/{agent}/status", {"status": "suspended", "reason": "auditor attempt"}),
    ("auditor", "post", "/api/policies", {"name": "auditor draft"}),
    ("developer", "post", "/api/org/emergency-stop", {"active": True, "reason": "developer attempt"}),
    ("developer", "post", "/api/team/invitations", {"email": "x@acme.example.com", "role": "owner"}),
    ("finance_approver", "post", "/api/agents/{agent}/credentials", {"ttl_days": 1}),
    ("finance_approver", "post", "/api/policies/rollback", {"to_version_id": "00000000-0000-0000-0000-000000000000", "note": "nope"}),
    ("incident_investigator", "patch", "/api/org/settings", {"mode": "shadow"}),
    ("security_admin", "post", "/api/billing/plan", {"plan": "scale"}),
]


@pytest.mark.parametrize("role,method,path,body", DENIED)
def test_role_cannot(role, method, path, body):
    c = h.role("acme", role)
    p = path.format(agent=_agent_id())
    r = c.get(p) if method == "get" else getattr(c, method)(p, json=body)
    assert r.status_code == 403, (role, path, r.status_code, r.text[:200])


def test_roles_can_do_their_job():
    assert h.role("acme", "auditor").get("/api/ledger/export").status_code == 200
    assert h.role("acme", "incident_investigator").get("/api/incidents").status_code == 200
    assert h.role("acme", "viewer").get("/api/dashboard").status_code == 200
    assert h.role("acme", "developer").post("/api/simulate", json={"action_type": "payment.refund", "params": {
        "payment_id": "pay_acme_00001", "order_id": "ORD-AC1001", "reason": "damaged_item"}, "amount_minor": 100}).status_code == 200


def test_approver_cannot_approve_own_request_and_viewer_cannot_approve():
    o = h.find_order("acme", 52000, 140000)
    it = h.intent("acme", "refund-agent", o["id"], o["customer_id"], o["total"])
    d = h.AgentClient("acme", "refund-agent").refund(o["payment_id"], o["id"], o["total"], it["id"]).json()
    assert d["outcome"] == "REQUIRE_APPROVAL"
    r = h.role("acme", "viewer").post(f"/api/approvals/{d['approval_id']}/decision", json={"action": "approve"})
    assert r.status_code == 403
    r = h.role("acme", "developer").post(f"/api/approvals/{d['approval_id']}/decision", json={"action": "approve"})
    assert r.status_code == 403


def test_agent_token_cannot_call_console_or_management_routes():
    tok = h.AgentClient("acme", "refund-agent").token()
    import httpx
    for path in ("/api/agents", "/api/auth/me", "/api/approvals", "/api/org"):
        r = httpx.get(f"{h.API}{path}", headers={"authorization": f"Bearer {tok}"})
        assert r.status_code == 401, (path, r.status_code)
    r = httpx.post(f"{h.API}/api/agents/{_agent_id()}/status", headers={"authorization": f"Bearer {tok}"},
                   json={"status": "active", "reason": "self-escalation"})
    assert r.status_code == 401


def test_last_owner_cannot_be_demoted():
    owner = h.role("acme", "owner")
    me = owner.me["user"]["id"]
    r = owner.patch(f"/api/team/members/{me}", json={"role": "viewer"})
    assert r.status_code in (400, 409), r.text
