"""Seed AgentSentinel with SYNTHETIC demo tenants (Acme Commerce, Lumen Travel Co.).

Creates users for every role, agents, credentials (secrets written to .secrets/demo_credentials.json, mode 0600),
an integration key, a published policy v1 per tenant, a candidate draft, policy test cases and a deterministic
historical dataset for the policy twin. Development only: refuses to run when AS_ENV=production.

Usage: python -m agentsentinel_api.seed [--reset]
"""
from __future__ import annotations

import json
import os
import random
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from agentsentinel_core import ledger
from agentsentinel_core.canonical import digest
from agentsentinel_core.crypto import hash_password, hash_token, new_token
from agentsentinel_core.db import get_engine, session_scope
from agentsentinel_core.models import (
    Agent,
    AgentCredential,
    HistoricalDataset,
    HistoricalTransaction,
    Membership,
    PolicyTestCase,
    PolicyVersion,
    Subscription,
    Tenant,
    User,
)
from agentsentinel_core.settings import get_settings
from agentsentinel_policy import templates
from sqlalchemy import text

DEMO_PASSWORD = os.environ.get("AS_DEMO_PASSWORD", "AgentSentinel-demo-2026!")
CRED_FILE = Path(".secrets/demo_credentials.json")
REFUND_TOOLS = ["payment.refund", "accounting.create_entry", "crm.update_customer", "support.update_ticket",
                "notification.send", "order.get", "customer.get", "payment.get", "ticket.get"]
ROLES = ["owner", "security_admin", "finance_approver", "developer", "incident_investigator", "auditor", "viewer"]

TENANTS: dict[str, dict[str, Any]] = {
    "acme": {"name": "Acme Commerce", "currency": "USD", "timezone": "America/New_York", "template": "refund_controls_v1",
             "plan": "growth",
             "agents": [
                 {"key": "refund-agent", "name": "Refund Agent", "purpose": "Resolve refund requests from support tickets",
                  "tools": REFUND_TOOLS, "per_action": 150000, "daily": 300000, "monthly": 3000000},
                 {"key": "refund-agent-b", "name": "Refund Agent (EU shift)", "purpose": "Second refund agent instance",
                  "tools": REFUND_TOOLS, "per_action": 150000, "daily": 300000, "monthly": 3000000},
                 {"key": "support-triage", "name": "Support Triage Agent", "purpose": "Classify tickets, update CRM",
                  "tools": ["crm.update_customer", "support.update_ticket", "order.get", "customer.get", "ticket.get"],
                  "per_action": 0, "daily": 0, "monthly": 0},
                 {"key": "billing-agent", "name": "Billing Ops Agent", "purpose": "Subscription and account lifecycle",
                  "tools": ["subscription.cancel", "customer.delete_account", "customer.get", "order.get",
                            "payment.update_destination"],
                  "per_action": 0, "daily": 0, "monthly": 0},
             ]},
    "lumen": {"name": "Lumen Travel Co.", "currency": "EUR", "timezone": "Europe/Berlin", "template": "travel_agency_eur",
              "plan": "developer",
              "agents": [
                  {"key": "travel-refund-agent", "name": "Travel Refund Agent", "purpose": "Refund cancelled bookings",
                   "tools": REFUND_TOOLS, "per_action": 100000, "daily": 200000, "monthly": 1500000},
              ]},
}


def reset() -> None:
    """Development reset. TRUNCATE bypasses the ledger's row-level append-only trigger; this is exactly why the
    ledger is described as tamper-evident, not tamper-proof, against database superusers."""
    tables = [r[0] for r in get_engine().connect().execute(text(
        "select tablename from pg_tables where schemaname='public' and tablename <> 'alembic_version'"))]
    with get_engine().begin() as c:
        c.execute(text("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE"))


def _historical_rows(rng: random.Random, tenant_cfg: dict[str, Any], agent_ids: list[str], n: int) -> list[dict[str, Any]]:
    start = datetime(2026, 9, 1, tzinfo=UTC)
    rows = []
    cur = tenant_cfg["currency"]
    for i in range(n):
        at = start + timedelta(minutes=rng.randint(0, 60 * 24 * 60))
        captured = rng.choice([8900, 9900, 11900, 12900, 29900, 32900, 39900, 54900, 61900, 74900, 89000, 129900])
        label = rng.choices(["legit", "abuse", "duplicate", "over_refund"], [88, 6, 4, 2])[0]
        if label == "over_refund":
            amount = captured + rng.choice([1000, 5000, 20000])
        elif label == "duplicate":
            amount = captured
        else:
            amount = rng.choice([captured, captured, captured // 2, min(captured, rng.randint(1000, captured))])
        refundable = captured if label != "duplicate" else 0
        risk = rng.randint(0, 40) + (45 if label == "abuse" else 0)
        rows.append({"ref": f"H-{i + 1:05d}", "occurred_at": at, "payload": {
            "agent_ref": rng.choice(agent_ids), "amount_minor": amount, "currency": cur, "captured_minor": captured,
            "refundable_minor": refundable, "payment_status": "captured" if refundable else "refunded",
            "reason": rng.choice(["damaged_item", "not_received", "customer_request", "late_delivery", "duplicate_charge"]),
            "risk_score": min(risk, 100), "label": label, "agent_daily_limit_minor": 300000,
            "intent_max_minor": amount if label != "abuse" else amount, "synthetic": True}})
    return rows


def seed(do_reset: bool = True) -> dict[str, Any]:
    s = get_settings()
    if s.env == "production":
        raise SystemExit("refusing to seed demo data in production")
    if do_reset:
        reset()
    rng = random.Random(20261212)
    creds: dict[str, Any] = {"password": DEMO_PASSWORD, "tenants": {}}
    with session_scope() as db:
        for slug, cfg in TENANTS.items():
            integration_key = "as_int_" + secrets.token_urlsafe(24)
            t = Tenant(slug=slug, name=cfg["name"], plan=cfg["plan"], mode="enforce", default_currency=cfg["currency"],
                       timezone=cfg["timezone"], synthetic=True,
                       settings={"sod_enforced": True, "approval_execution": "auto", "approval_ttl_minutes": 240,
                                 "integration_key_hash": hash_token(integration_key), "onboarding": {"step": "done"}})
            db.add(t)
            db.flush()
            db.add(Subscription(tenant_id=t.id, plan=cfg["plan"], status="active", billing_provider="local_test_mode",
                                current_period_start=datetime.now(UTC)))
            users: dict[str, User] = {}
            for role in ROLES + ["finance_approver_2"]:
                email = f"{role.replace('_2', '2').replace('_', '.')}@{slug}.example.com"
                u = User(email=email, name=f"{cfg['name'].split()[0]} {role.replace('_', ' ').title()}",
                         password_hash=hash_password(DEMO_PASSWORD))
                db.add(u)
                db.flush()
                db.add(Membership(tenant_id=t.id, user_id=u.id, role=role.replace("_2", "")))
                users[role] = u
            ledger.append(db, t.id, "tenant.created", {"slug": slug, "synthetic": True}, actor_type="system", actor_id="seed")
            tcreds: dict[str, Any] = {"tenant_id": str(t.id), "integration_key": integration_key,
                                      "users": {r: u.email for r, u in users.items()}, "agents": {}}
            agent_ids = []
            for ag in cfg["agents"]:
                a = Agent(tenant_id=t.id, name=ag["name"], purpose=ag["purpose"], owner_user_id=users["developer"].id,
                          owner_service="support-platform", environment="production", status="active",
                          approved_tools=ag["tools"], currency=cfg["currency"], per_action_limit_minor=ag["per_action"],
                          daily_limit_minor=ag["daily"], monthly_limit_minor=ag["monthly"],
                          created_at=datetime.now(UTC) - timedelta(days=30))
                db.add(a)
                db.flush()
                agent_ids.append(str(a.id))
                client_id = f"agc_{secrets.token_hex(10)}"
                secret = new_token("ags", 32)
                db.add(AgentCredential(tenant_id=t.id, agent_id=a.id, client_id=client_id, secret_hash=hash_token(secret),
                                       expires_at=datetime.now(UTC) + timedelta(days=90), created_by=users["security_admin"].id))
                ledger.append(db, t.id, "agent.registered", {"agent_id": str(a.id), "name": a.name, "tools": ag["tools"]},
                              actor_type="system", actor_id="seed", agent_id=a.id)
                tcreds["agents"][ag["key"]] = {"agent_id": str(a.id), "client_id": client_id, "client_secret": secret}
            tpl = templates()[cfg["template"]]
            pv1 = PolicyVersion(tenant_id=t.id, version=1, name=tpl["name"], status="PUBLISHED", template=cfg["template"],
                                params=tpl["params"], digest=digest({"template": cfg["template"], "params": tpl["params"], "rego": ""}),
                                source="template", notes="Initial policy from template", validation={"ok": True, "errors": []},
                                created_by="system:seed", published_by="system:seed", published_at=datetime.now(UTC))
            db.add(pv1)
            db.flush()
            t.active_policy_version_id = pv1.id
            ledger.append(db, t.id, "policy.published", {"version": 1, "digest": pv1.digest, "note": "seed"},
                          actor_type="system", actor_id="seed")
            cand = {**tpl["params"], "approval_threshold_minor": tpl["params"]["approval_threshold_minor"] * 3 // 5,
                    "risk_approval_score": 60}
            db.add(PolicyVersion(tenant_id=t.id, version=2, name="Candidate: lower approval threshold", status="DRAFT",
                                 template=cfg["template"], params=cand, parent_version_id=pv1.id,
                                 digest=digest({"template": cfg["template"], "params": cand, "rego": ""}), source="manual",
                                 notes="Demo candidate for the policy twin", validation={}, created_by=f"user:{users['developer'].id}"))
            for name, amount, refundable, expected in [("small refund allowed", 5000, 10000, "ALLOW"),
                                                       ("refund above threshold needs approval", tpl["params"]["approval_threshold_minor"] + 100, 10**7, "REQUIRE_APPROVAL"),
                                                       ("over-refund denied", 20000, 10000, "DENY")]:
                db.add(PolicyTestCase(tenant_id=t.id, name=name, expected_outcome=expected, input={
                    "action": {"type": "payment.refund", "consequential": True, "financial": True, "reversibility": "irreversible",
                               "amount_minor": amount, "currency": cfg["currency"], "reason": "damaged_item", "destination_override": False},
                    "agent": {"id": "a1", "status": "active", "approved_tools": ["payment.refund"], "per_action_limit_minor": 10**9},
                    "intent": {"status": "active", "expired": False, "agent_id": "a1", "allowed_actions": ["payment.refund"],
                               "forbidden_actions": [], "operations_used": 0, "max_operations": 1, "remaining_minor": 10**9,
                               "currency": cfg["currency"], "target_matches": {}},
                    "resource": {"refundable_minor": refundable, "payment_status": "captured", "currency": cfg["currency"]},
                    "budgets": {}, "risk": {"score": 0},
                    "simulation": {"unsupported": False, "stale_evidence": False, "missing_evidence": []},
                    "invariant_violations": []}))
            rows = _historical_rows(rng, cfg, [a for a in agent_ids[:2]], 1500 if slug == "acme" else 600)
            ds = HistoricalDataset(tenant_id=t.id, name=f"{cfg['name']} refunds Sep-Oct 2026 (synthetic)", version=1,
                                   seed=20261212, row_count=len(rows), synthetic=True,
                                   digest=digest([{"ref": r["ref"], "at": r["occurred_at"].isoformat(), "p": r["payload"]} for r in rows]),
                                   description="Deterministically generated refund requests with ground-truth labels "
                                               "(legit / abuse / duplicate / over_refund). Not real customer data.")
            db.add(ds)
            db.flush()
            db.bulk_insert_mappings(HistoricalTransaction, [{"tenant_id": t.id, "dataset_id": ds.id, **r} for r in rows])
            creds["tenants"][slug] = tcreds
    CRED_FILE.parent.mkdir(parents=True, exist_ok=True)
    CRED_FILE.write_text(json.dumps(creds, indent=2))
    os.chmod(CRED_FILE, 0o600)
    hooks = configure_sandbox_webhooks()
    return {"tenants": list(TENANTS), "credentials_file": str(CRED_FILE), "sandbox_webhooks": hooks}


def configure_sandbox_webhooks(api_base: str = "http://127.0.0.1:8000") -> str:
    s = get_settings()
    try:
        for slug in TENANTS:
            httpx.post(f"{s.providers_url}/admin/accounts/{slug}/webhook", json={"url": f"{api_base}/api/webhooks/providers/{slug}"},
                       headers={"x-admin-key": os.environ.get("AS_SANDBOX_ADMIN_KEY", "sandbox-admin-dev-only")}, timeout=2.0)
        return "configured"
    except httpx.HTTPError:
        return "providers not running; run `make seed` again after `make dev` to configure webhooks"


if __name__ == "__main__":
    print(json.dumps(seed(do_reset="--no-reset" not in sys.argv), indent=2))
