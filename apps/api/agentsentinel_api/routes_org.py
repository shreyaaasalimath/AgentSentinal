"""Organisation settings, team, billing (test mode), data requests, integrations, provider webhooks, AI helpers."""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from agentsentinel_ai import extract_intent
from agentsentinel_core import ledger
from agentsentinel_core.canonical import digest
from agentsentinel_core.crypto import hash_token
from agentsentinel_core.db import session_scope
from agentsentinel_core.models import (
    Agent,
    AuditExport,
    ConnectorConfig,
    InboxMessage,
    Invitation,
    Invoice,
    LedgerEvent,
    Membership,
    Operation,
    Subscription,
    Tenant,
    UsageCounter,
    User,
)
from agentsentinel_core.settings import get_settings
from agentsentinel_txn.engine import Engine
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .deps import PERMS, Principal, get_db, require
from .serial import dump

router = APIRouter(prefix="/api")

# Pricing is configuration, not a claim of market validation. Amounts in USD minor units.
PLANS: dict[str, dict[str, Any]] = {
    "developer": {"name": "Developer", "price_minor": 0, "included_governed_actions": 1000, "agents": 3,
                  "features": ["Shadow & simulate modes", "Local simulators", "Evidence ledger (30-day retention)"]},
    "growth": {"name": "Growth", "price_minor": 49900, "included_governed_actions": 25000, "agents": 25,
               "overage_per_1000_minor": 1500,
               "features": ["Enforce mode", "Approvals", "Impact simulation", "Recovery queue", "1-year retention"]},
    "scale": {"name": "Scale", "price_minor": 249900, "included_governed_actions": 250000, "agents": 200,
              "overage_per_1000_minor": 900,
              "features": ["Policy digital twin", "Incident replay", "SSO (planned)", "Custom Rego modules"]},
    "enterprise": {"name": "Enterprise", "price_minor": 1000000, "included_governed_actions": None, "agents": None,
                   "features": ["Self-hosted / VPC deployment", "Custom connectors", "Dedicated support (contract)"],
                   "note": "Indicative starting price; set by contract."},
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --------------------------------------------------------------------------- organisation settings
@router.get("/org")
def org(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    s = dict(p.tenant.settings or {})
    s.pop("integration_key_hash", None)
    return {"tenant": {**dump(p.tenant), "settings": s}, "role": p.role, "permissions": sorted(PERMS.get(p.role, set()))}


class SettingsIn(Strict):
    mode: str | None = Field(default=None, pattern="^(enforce|shadow|simulate)$")
    approval_execution: str | None = Field(default=None, pattern="^(auto|agent_resubmit)$")
    sod_enforced: bool | None = None
    webhook_url: str | None = Field(default=None, max_length=500)
    retention_days: int | None = Field(default=None, ge=7, le=3650)
    approval_ttl_minutes: int | None = Field(default=None, ge=5, le=10080)


@router.patch("/org/settings")
def update_settings(body: SettingsIn, p: Principal = Depends(require("settings.write")),
                    db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    t = db.execute(select(Tenant).where(Tenant.id == p.tenant.id).with_for_update()).scalar_one()
    changes = body.model_dump(exclude_none=True)
    if "mode" in changes:
        t.mode = changes.pop("mode")
    if "retention_days" in changes:
        t.retention_days = changes.pop("retention_days")
    t.settings = {**(t.settings or {}), **changes}
    ledger.append(db, t.id, "org.settings_changed", {"changes": body.model_dump(exclude_none=True)},
                  actor_type="user", actor_id=str(p.user.id))
    return org(Principal(p.user, t, p.role, p.session), db)


class EmergencyIn(Strict):
    active: bool
    reason: str = Field(min_length=3, max_length=500)


@router.post("/org/emergency-stop")
def emergency_stop(body: EmergencyIn, p: Principal = Depends(require("emergency")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    """Tenant-wide kill switch: new consequential actions are denied and queued executions are not started.
    Effects that already reached a provider are not undone; they continue through verification/reconciliation."""
    t = db.execute(select(Tenant).where(Tenant.id == p.tenant.id).with_for_update()).scalar_one()
    t.settings = {**(t.settings or {}), "emergency_stop": body.active, "emergency_reason": body.reason,
                  "emergency_at": datetime.now(UTC).isoformat()}
    ledger.append(db, t.id, "org.emergency_stop" if body.active else "org.emergency_stop_lifted",
                  {"reason": body.reason}, actor_type="user", actor_id=str(p.user.id))
    return {"emergency_stop": body.active}


class IntegrationKeyOut(BaseModel):
    integration_key: str
    note: str


@router.post("/org/integration-key")
def rotate_integration_key(p: Principal = Depends(require("settings.write")), db: Session = Depends(get_db, scope="function")) -> IntegrationKeyOut:
    key = "as_int_" + secrets.token_urlsafe(32)
    t = db.execute(select(Tenant).where(Tenant.id == p.tenant.id).with_for_update()).scalar_one()
    t.settings = {**(t.settings or {}), "integration_key_hash": hash_token(key)}
    ledger.append(db, t.id, "org.integration_key_rotated", {}, actor_type="user", actor_id=str(p.user.id))
    return IntegrationKeyOut(integration_key=key, note="Shown once. Used by trusted systems (e.g. the support desk) to create intents.")


# --------------------------------------------------------------------------- team
@router.get("/team")
def team(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    rows = db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                      .where(Membership.tenant_id == p.tenant.id)).all()
    inv = db.execute(select(Invitation).where(Invitation.tenant_id == p.tenant.id, Invitation.accepted_at.is_(None))).scalars()
    return {"members": [{"user_id": str(u.id), "email": u.email, "name": u.name, "role": m.role, "since": m.created_at.isoformat()}
                        for m, u in rows],
            "invitations": [{"id": str(i.id), "email": i.email, "role": i.role, "expires_at": i.expires_at.isoformat()} for i in inv],
            "roles": {r: sorted(v) for r, v in PERMS.items()}}


class InviteIn(Strict):
    email: EmailStr
    role: str


@router.post("/team/invitations")
def invite(body: InviteIn, p: Principal = Depends(require("team.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if body.role not in PERMS:
        raise HTTPException(400, {"code": "UNKNOWN_ROLE"})
    if body.role == "owner" and p.role != "owner":
        raise HTTPException(403, {"code": "ONLY_OWNER_CAN_INVITE_OWNER"})
    token = secrets.token_urlsafe(24)
    i = Invitation(tenant_id=p.tenant.id, email=body.email.lower(), role=body.role, token_hash=hash_token(token),
                   invited_by=p.user.id, expires_at=datetime.now(UTC) + timedelta(days=7))
    db.add(i)
    db.flush()
    ledger.append(db, p.tenant.id, "team.invited", {"email_digest": digest(body.email.lower()), "role": body.role},
                  actor_type="user", actor_id=str(p.user.id))
    return {"id": str(i.id), "invite_token": token,
            "note": "No email is sent in local mode. Share the token; the invitee accepts at /accept-invite."}


class RoleIn(Strict):
    role: str


@router.patch("/team/members/{user_id}")
def change_role(user_id: uuid.UUID, body: RoleIn, p: Principal = Depends(require("team.write")),
                db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if body.role not in PERMS:
        raise HTTPException(400, {"code": "UNKNOWN_ROLE"})
    m = db.execute(select(Membership).where(Membership.tenant_id == p.tenant.id, Membership.user_id == user_id)
                   .with_for_update()).scalar_one_or_none()
    if m is None:
        raise HTTPException(404)
    if (m.role == "owner" or body.role == "owner") and p.role != "owner":
        raise HTTPException(403, {"code": "ONLY_OWNER_CAN_CHANGE_OWNER"})
    if user_id == p.user.id:
        raise HTTPException(409, {"code": "CANNOT_CHANGE_OWN_ROLE"})
    if m.role == "owner" and body.role != "owner":
        owners = db.execute(select(Membership).where(Membership.tenant_id == p.tenant.id, Membership.role == "owner")).scalars().all()
        if len(owners) <= 1:
            raise HTTPException(409, {"code": "LAST_OWNER"})
    old, m.role = m.role, body.role
    ledger.append(db, p.tenant.id, "team.role_changed", {"user_id": str(user_id), "from": old, "to": body.role},
                  actor_type="user", actor_id=str(p.user.id))
    return {"user_id": str(user_id), "role": m.role}


@router.delete("/team/members/{user_id}")
def remove_member(user_id: uuid.UUID, p: Principal = Depends(require("team.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    m = db.execute(select(Membership).where(Membership.tenant_id == p.tenant.id, Membership.user_id == user_id)).scalar_one_or_none()
    if m is None:
        raise HTTPException(404)
    if m.role == "owner" or user_id == p.user.id:
        raise HTTPException(409, {"code": "CANNOT_REMOVE_OWNER_OR_SELF"})
    db.delete(m)
    ledger.append(db, p.tenant.id, "team.member_removed", {"user_id": str(user_id)}, actor_type="user", actor_id=str(p.user.id))
    return {"removed": str(user_id)}


# --------------------------------------------------------------------------- billing (test mode only)
@router.get("/billing")
def billing(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    sub = db.get(Subscription, p.tenant.id)
    period = datetime.now(UTC).strftime("%Y-%m")
    usage = dict(db.execute(select(UsageCounter.metric, UsageCounter.quantity).where(
        UsageCounter.tenant_id == p.tenant.id, UsageCounter.period == period)).all())
    plan_key = sub.plan if sub else p.tenant.plan
    plan = PLANS.get(plan_key, PLANS["developer"])
    governed = usage.get("governed_actions", 0)
    incl = plan.get("included_governed_actions")
    over = max(0, governed - incl) if incl is not None else 0
    est = plan["price_minor"] + (-(-over // 1000)) * plan.get("overage_per_1000_minor", 0)
    invoices = db.execute(select(Invoice).where(Invoice.tenant_id == p.tenant.id).order_by(Invoice.created_at.desc())).scalars().all()
    return {"plan": plan_key, "plans": PLANS, "subscription": dump(sub) if sub else None, "period": period, "usage": usage,
            "estimated_invoice_minor": est, "currency": "USD", "invoices": [dump(i) for i in invoices],
            "billing_provider": "local_test_mode",
            "note": "Test mode: no payment method is collected and no charge is made. Stripe Billing integration is documented "
                    "in docs/business/BILLING.md and requires test keys."}


class PlanIn(Strict):
    plan: str


@router.post("/billing/plan")
def change_plan(body: PlanIn, p: Principal = Depends(require("settings.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if p.role != "owner":
        raise HTTPException(403, {"code": "ONLY_OWNER_CAN_CHANGE_PLAN"})
    if body.plan not in PLANS:
        raise HTTPException(400, {"code": "UNKNOWN_PLAN"})
    db.execute(pg_insert(Subscription).values(tenant_id=p.tenant.id, plan=body.plan, status="active", billing_provider="local_test_mode",
                                              current_period_start=datetime.now(UTC))
               .on_conflict_do_update(index_elements=["tenant_id"], set_={"plan": body.plan, "updated_at": datetime.now(UTC)}))
    db.execute(update(Tenant).where(Tenant.id == p.tenant.id).values(plan=body.plan))
    ledger.append(db, p.tenant.id, "billing.plan_changed", {"plan": body.plan, "test_mode": True}, actor_type="user",
                  actor_id=str(p.user.id))
    return {"plan": body.plan, "test_mode": True}


@router.post("/billing/invoices/preview")
def invoice_preview(p: Principal = Depends(require("settings.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    b = billing(p, db)
    plan = PLANS[b["plan"]] if b["plan"] in PLANS else PLANS["developer"]
    lines = [{"description": f"{plan['name']} plan", "amount_minor": plan["price_minor"]}]
    if b["estimated_invoice_minor"] > plan["price_minor"]:
        lines.append({"description": "Governed action overage", "amount_minor": b["estimated_invoice_minor"] - plan["price_minor"]})
    inv = Invoice(tenant_id=p.tenant.id, period=b["period"], amount_minor=b["estimated_invoice_minor"], currency="USD",
                  status="draft", line_items=lines, test_mode=True)
    db.add(inv)
    db.flush()
    return dump(inv)


# --------------------------------------------------------------------------- data requests
class DataReqIn(Strict):
    kind: str = Field(pattern="^(export|delete_customer_data)$")
    subject_ref: str | None = Field(default=None, max_length=128)


@router.post("/data-requests")
def data_request(body: DataReqIn, p: Principal = Depends(require("settings.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    details: dict[str, Any] = {"subject_ref": body.subject_ref}
    if body.kind == "export":
        ops = db.execute(select(Operation).where(Operation.tenant_id == p.tenant.id)).scalars().all()
        agents = db.execute(select(Agent).where(Agent.tenant_id == p.tenant.id)).scalars().all()
        details.update({"operations": len(ops), "agents": len(agents),
                        "bundle": {"operations": [dump(o) for o in ops[:5000]], "agents": [dump(a) for a in agents]}})
        status = "completed"
    else:
        if not body.subject_ref:
            raise HTTPException(400, {"code": "SUBJECT_REQUIRED"})
        # Redact ledger payloads that mention the subject (digest-preserving), keep hashes for integrity.
        evs = db.execute(select(LedgerEvent).where(LedgerEvent.tenant_id == p.tenant.id, LedgerEvent.redacted.is_(False))).scalars().all()
        n = 0
        for e in evs:
            if e.payload and body.subject_ref in json.dumps(e.payload):
                e.payload, e.redacted = None, True
                n += 1
        details["redacted_ledger_events"] = n
        status = "completed"
    r = AuditExport(tenant_id=p.tenant.id, kind=body.kind, status=status, requested_by=p.actor,
                    details={k: v for k, v in details.items() if k != "bundle"})
    db.add(r)
    db.flush()
    ledger.append(db, p.tenant.id, f"data_request.{body.kind}", {"request_id": str(r.id),
                                                                  "subject_digest": digest(body.subject_ref or "")},
                  actor_type="user", actor_id=str(p.user.id))
    return {"id": str(r.id), "status": status, **details}


@router.get("/data-requests")
def data_requests(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    return [dump(r) for r in db.execute(select(AuditExport).where(AuditExport.tenant_id == p.tenant.id)
                                        .order_by(AuditExport.created_at.desc())).scalars()]


# --------------------------------------------------------------------------- connectors config
class ConnectorCfgIn(Strict):
    connector_key: str
    implementation: str = Field(pattern="^(local_simulator|stripe|slack|zendesk|salesforce|github)$")
    enabled: bool = True
    secret_ref: str | None = Field(default=None, max_length=128, description="Name of an env var / secret manager entry; never the secret itself")
    config: dict[str, Any] = {}


@router.put("/connectors/config")
def set_connector(body: ConnectorCfgIn, p: Principal = Depends(require("connectors.write")),
                  db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if body.secret_ref and (body.secret_ref.startswith("sk_") or len(body.secret_ref) > 64):
        raise HTTPException(400, {"code": "SECRET_VALUES_NOT_ACCEPTED", "detail": "Provide the name of a secret, not its value."})
    db.execute(pg_insert(ConnectorConfig).values(tenant_id=p.tenant.id, connector_key=body.connector_key,
                                                 implementation=body.implementation, enabled=body.enabled,
                                                 config=body.config, secret_ref=body.secret_ref)
               .on_conflict_do_update(constraint="uq_connector_cfg", set_={"implementation": body.implementation, "enabled": body.enabled,
                                                                            "config": body.config, "secret_ref": body.secret_ref}))
    ledger.append(db, p.tenant.id, "connector.configured", {"connector": body.connector_key, "implementation": body.implementation},
                  actor_type="user", actor_id=str(p.user.id))
    return {"ok": True}


# --------------------------------------------------------------------------- AI helpers (untrusted)
class ExtractIn(Strict):
    text: str = Field(min_length=3, max_length=8000)


@router.post("/ai/extract-intent")
def ai_extract(body: ExtractIn, p: Principal = Depends(require("read"))) -> dict[str, Any]:
    return extract_intent(body.text, p.tenant.default_currency)


# --------------------------------------------------------------------------- provider webhooks (sandbox PSP)
@router.post("/webhooks/providers/{slug}")
async def provider_webhook(slug: str, request: Request, x_sandbox_timestamp: str = Header(default=""),
                           x_sandbox_signature: str = Header(default="")) -> dict[str, Any]:
    body = await request.body()
    secret = get_settings().webhook_secret.encode()
    expected = hmac.new(secret, x_sandbox_timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    if not x_sandbox_signature or not hmac.compare_digest(expected, x_sandbox_signature):
        raise HTTPException(401, {"code": "BAD_SIGNATURE"})
    try:
        if abs(time.time() - int(x_sandbox_timestamp)) > 300:
            raise HTTPException(401, {"code": "STALE_WEBHOOK"})
    except ValueError as e:
        raise HTTPException(401, {"code": "BAD_TIMESTAMP"}) from e
    event = json.loads(body)
    with session_scope() as db:
        tenant = db.execute(select(Tenant).where(Tenant.slug == slug)).scalar_one_or_none()
        if tenant is None:
            raise HTTPException(404)
        # Inbox dedupe: duplicate webhook deliveries are acknowledged and ignored.
        ins = pg_insert(InboxMessage).values(tenant_id=tenant.id, source=f"webhook:{slug}", message_key=str(event.get("id")),
                                             payload_digest=digest({"b": body.decode()})).on_conflict_do_nothing(
            constraint="uq_inbox").returning(InboxMessage.id)
        if db.execute(ins).first() is None:
            return {"received": True, "duplicate": True}
        obj = (event.get("data") or {}).get("object") or {}
        op_id = (obj.get("metadata") or {}).get("as_op_id")
        queued = False
        if op_id:
            op = db.execute(select(Operation).where(Operation.tenant_id == tenant.id, Operation.id == uuid.UUID(op_id))).scalar_one_or_none()
            if op and op.state in ("EXECUTING", "OUTCOME_UNKNOWN"):
                step = "reconcile" if op.state == "OUTCOME_UNKNOWN" else "verify_pending"
                Engine().enqueue(db, op, step, dedupe=f"{op.id}:webhook:{event.get('id')}")
                queued = True
        ledger.append(db, tenant.id, "provider.webhook_received", {"event_id": event.get("id"), "type": event.get("type"),
                                                                   "operation_id": op_id, "queued": queued},
                      actor_type="provider", actor_id=f"sandbox:{slug}")
    return {"received": True, "duplicate": False, "queued": queued}
