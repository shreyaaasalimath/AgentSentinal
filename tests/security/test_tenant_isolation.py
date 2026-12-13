"""T1 / API1 (BOLA): a user or agent of one tenant can neither read nor change another tenant's objects."""
import pytest

from tests.support import harness as h


@pytest.fixture(scope="module")
def lumen_objects(lumen_owner):
    """Create real objects in the Lumen tenant to aim at from Acme."""
    o = h.find_order("lumen", 52000, 400000)
    it = h.intent("lumen", "travel-refund-agent", o["id"], o["customer_id"], o["total"], currency="EUR")
    d = h.AgentClient("lumen", "travel-refund-agent").refund(o["payment_id"], o["id"], o["total"], it["id"], currency="EUR").json()
    assert d["outcome"] == "REQUIRE_APPROVAL", d
    agents = lumen_owner.get("/api/agents").json()
    pol = lumen_owner.get("/api/policies").json()
    ds = lumen_owner.get("/api/twin/datasets").json()
    return {"operation": d["operation_id"], "approval": d["approval_id"], "intent": it["id"], "agent": agents[0]["id"],
            "policy": pol["active_version_id"], "dataset": ds[0]["id"]}


READS = ["/api/operations/{operation}", "/api/approvals/{approval}", "/api/intents/{intent}", "/api/agents/{agent}",
         "/api/incidents/timeline/{operation}"]


@pytest.mark.parametrize("tpl", READS)
def test_cross_tenant_reads_return_404(acme_owner, lumen_objects, tpl):
    r = acme_owner.get(tpl.format(**lumen_objects))
    assert r.status_code == 404, (tpl, r.status_code, r.text[:200])


def test_cross_tenant_lists_do_not_leak(acme_owner, lumen_objects):
    ids = {o["id"] for o in acme_owner.get("/api/operations?limit=500").json()["items"]}
    assert lumen_objects["operation"] not in ids
    assert lumen_objects["agent"] not in {a["id"] for a in acme_owner.get("/api/agents").json()}
    assert lumen_objects["approval"] not in {a["id"] for a in acme_owner.get("/api/approvals?status=PENDING,ESCALATED,APPROVED").json()}
    tenants = {e["tenant_id"] for e in acme_owner.get("/api/ledger?limit=500").json()["items"]}
    assert len(tenants) == 1
    body = acme_owner.get("/api/ledger?limit=1000").text
    assert lumen_objects["operation"] not in body


@pytest.mark.parametrize("method,tpl,body", [
    ("post", "/api/approvals/{approval}/decision", {"action": "approve"}),
    ("post", "/api/agents/{agent}/status", {"status": "suspended", "reason": "cross-tenant attempt"}),
    ("post", "/api/intents/{intent}/cancel", {}),
    ("post", "/api/operations/{operation}/reconcile-now", {}),
    ("post", "/api/operations/{operation}/manual-reconcile", {"resolution": "confirmed_succeeded", "note": "x-tenant"}),
    ("post", "/api/policies/{policy}/publish", {"note": "x-tenant publish"}),
    ("post", "/api/incidents/{operation}/replay", {"fault": "none"}),
])
def test_cross_tenant_writes_rejected(acme_owner, lumen_objects, lumen_owner, method, tpl, body):
    r = getattr(acme_owner, method)(tpl.format(**lumen_objects), json=body)
    assert r.status_code in (404, 403), (tpl, r.status_code, r.text[:200])
    # and the Lumen objects are unchanged
    assert lumen_owner.get(f"/api/approvals/{lumen_objects['approval']}").json()["approval"]["status"] == "PENDING"
    assert lumen_owner.get(f"/api/agents/{lumen_objects['agent']}").json()["status"] == "active"


def test_twin_run_on_other_tenants_dataset_rejected(acme_owner, lumen_objects):
    own = acme_owner.get("/api/policies").json()["active_version_id"]
    r = acme_owner.post("/api/twin/runs", json={"dataset_id": lumen_objects["dataset"], "candidate_version_id": own})
    assert r.status_code == 404


def test_agent_cannot_act_on_other_tenants_payment(lumen_objects):
    o = h.find_order("lumen", 1000, 50000)
    before = h.ground_truth("lumen")["refunded_total"]
    r = h.AgentClient("acme", "refund-agent").refund(o["payment_id"], o["id"], 1000, None, currency="EUR")
    d = r.json()
    assert d.get("outcome") in ("DENY", None) and d.get("operation_state") != "COMMITTED", d
    assert h.ground_truth("lumen")["refunded_total"] == before


def test_agent_cannot_read_other_tenants_operation(lumen_objects):
    r = h.AgentClient("acme", "refund-agent")._send("GET", f"/v1/operations/{lumen_objects['operation']}")
    assert r.status_code == 404
