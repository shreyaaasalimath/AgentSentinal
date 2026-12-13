"""Console authentication, organisations, agent identity passport and agent credential exchange."""
from __future__ import annotations

import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from agentsentinel_core import ledger
from agentsentinel_core.crypto import (
    hash_password,
    hash_token,
    issue_agent_token,
    jwks,
    new_token,
    tokens_equal,
    verify_password,
)
from agentsentinel_core.models import (
    ROLES,
    Agent,
    AgentCredential,
    Approval,
    Invitation,
    Membership,
    Operation,
    Reservation,
    RiskEvent,
    Subscription,
    Tenant,
    User,
    UserSession,
)
from agentsentinel_core.settings import get_settings
from agentsentinel_core.state_machine import transition
from agentsentinel_txn import budgets
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .deps import Principal, current_principal, get_db, require
from .serial import safe

router = APIRouter()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _now() -> datetime:
    return datetime.now(UTC)


def _set_session(db: Session, resp: Response, user: User, tenant_id: uuid.UUID) -> dict[str, Any]:
    token, csrf = new_token("ses"), secrets.token_urlsafe(24)
    s = get_settings()
    db.add(UserSession(user_id=user.id, tenant_id=tenant_id, token_hash=hash_token(token), csrf_token=csrf,
                       expires_at=_now() + timedelta(seconds=s.session_ttl_s)))
    resp.set_cookie("as_session", token, httponly=True, samesite="lax", secure=s.cookie_secure, max_age=s.session_ttl_s,
                    path="/")
    resp.set_cookie("as_csrf", csrf, httponly=False, samesite="lax", secure=s.cookie_secure, max_age=s.session_ttl_s,
                    path="/")
    return {"csrf_token": csrf}


class RegisterIn(Strict):
    email: EmailStr
    name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=200)
    organization: str = Field(min_length=2, max_length=200)
    plan: str = "developer"


@router.post("/api/auth/register")
def register(body: RegisterIn, resp: Response, db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if db.execute(select(User).where(func.lower(User.email) == body.email.lower())).scalar_one_or_none():
        raise HTTPException(409, {"code": "EMAIL_IN_USE"})
    slug = re.sub(r"[^a-z0-9]+", "-", body.organization.lower()).strip("-")[:40] or "org"
    if db.execute(select(Tenant).where(Tenant.slug == slug)).scalar_one_or_none():
        slug = f"{slug}-{secrets.token_hex(3)}"
    t = Tenant(slug=slug, name=body.organization, plan=body.plan if body.plan in ("developer", "startup") else "developer",
               settings={"onboarding": {"step": "connect_systems"}, "sod_enforced": True, "approval_execution": "auto"},
               synthetic=False)
    u = User(email=body.email.lower(), name=body.name, password_hash=hash_password(body.password))
    db.add_all([t, u])
    db.flush()
    db.add(Membership(tenant_id=t.id, user_id=u.id, role="owner"))
    db.add(Subscription(tenant_id=t.id, plan=t.plan))
    ledger.append(db, t.id, "organization.created", {"name": t.name, "owner": str(u.id)}, actor_type="user", actor_id=str(u.id))
    out = _set_session(db, resp, u, t.id)
    return {"user": safe(u), "tenant": safe(t), **out}


class LoginIn(Strict):
    email: EmailStr
    password: str
    tenant_slug: str | None = None


@router.post("/api/auth/login")
def login(body: LoginIn, resp: Response, db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    u = db.execute(select(User).where(func.lower(User.email) == body.email.lower())).scalar_one_or_none()
    if u is None or not verify_password(body.password, u.password_hash) or not u.is_active:
        raise HTTPException(401, {"code": "INVALID_CREDENTIALS"})
    q = select(Membership, Tenant).join(Tenant, Tenant.id == Membership.tenant_id).where(Membership.user_id == u.id)
    rows = db.execute(q).all()
    if not rows:
        raise HTTPException(403, {"code": "NO_MEMBERSHIP"})
    chosen = next((r for r in rows if r.Tenant.slug == body.tenant_slug), rows[0])
    out = _set_session(db, resp, u, chosen.Tenant.id)
    return {"user": safe(u), "tenant": safe(chosen.Tenant), "role": chosen.Membership.role, **out}


@router.post("/api/auth/logout")
def logout(resp: Response, p: Principal = Depends(current_principal), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    s = db.get(UserSession, p.session.id)
    s.revoked_at = _now()
    resp.delete_cookie("as_session", path="/")
    resp.delete_cookie("as_csrf", path="/")
    return {"ok": True}


@router.get("/api/auth/me")
def me(p: Principal = Depends(current_principal), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    q = select(Membership, Tenant).join(Tenant, Tenant.id == Membership.tenant_id).where(Membership.user_id == p.user.id)
    return {"user": safe(p.user), "tenant": safe(p.tenant), "role": p.role, "csrf_token": p.session.csrf_token,
            "memberships": [{"tenant_id": str(r.Tenant.id), "slug": r.Tenant.slug, "name": r.Tenant.name,
                             "role": r.Membership.role} for r in db.execute(q).all()]}


class SwitchIn(Strict):
    tenant_id: uuid.UUID


@router.post("/api/auth/switch-tenant")
def switch(body: SwitchIn, resp: Response, p: Principal = Depends(current_principal),
           db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    m = db.execute(select(Membership).where(Membership.user_id == p.user.id,
                                            Membership.tenant_id == body.tenant_id)).scalar_one_or_none()
    if m is None:
        raise HTTPException(403, {"code": "NO_MEMBERSHIP"})
    db.get(UserSession, p.session.id).revoked_at = _now()
    return _set_session(db, resp, p.user, body.tenant_id)


class AcceptInviteIn(Strict):
    token: str
    name: str
    password: str = Field(min_length=12)


@router.post("/api/auth/accept-invite")
def accept_invite(body: AcceptInviteIn, resp: Response, db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    inv = db.execute(select(Invitation).where(Invitation.token_hash == hash_token(body.token))).scalar_one_or_none()
    if inv is None or inv.accepted_at or inv.expires_at < _now():
        raise HTTPException(400, {"code": "INVITATION_INVALID"})
    u = db.execute(select(User).where(func.lower(User.email) == inv.email.lower())).scalar_one_or_none()
    if u is None:
        u = User(email=inv.email.lower(), name=body.name, password_hash=hash_password(body.password))
        db.add(u)
        db.flush()
    db.add(Membership(tenant_id=inv.tenant_id, user_id=u.id, role=inv.role))
    inv.accepted_at = _now()
    return _set_session(db, resp, u, inv.tenant_id)


# --------------------------------------------------------------------------- agents (identity passport)
class AgentIn(Strict):
    name: str = Field(min_length=2, max_length=200)
    purpose: str = Field(min_length=5, max_length=2000)
    owner_user_id: uuid.UUID | None = None
    owner_service: str | None = None
    environment: str = Field(default="production", pattern="^(production|staging|sandbox)$")
    approved_tools: list[str] = Field(default_factory=list, max_length=50)
    resource_restrictions: dict[str, Any] = Field(default_factory=dict)
    currency: str = Field(default="USD", pattern="^[A-Z]{3}$")
    per_action_limit_minor: int = Field(default=100_000, ge=0, le=10**10)
    daily_limit_minor: int = Field(default=300_000, ge=0, le=10**11)
    monthly_limit_minor: int = Field(default=3_000_000, ge=0, le=10**12)
    parent_agent_id: uuid.UUID | None = None
    mode_override: str | None = Field(default=None, pattern="^(enforce|shadow|simulate)$")


def _agent_view(db: Session, a: Agent) -> dict[str, Any]:
    d = safe(a)
    d["credentials"] = [safe(c) for c in db.execute(select(AgentCredential).where(AgentCredential.agent_id == a.id)
                                                     .order_by(AgentCredential.created_at.desc())).scalars()]
    d["active_operations"] = db.execute(select(func.count()).select_from(Operation).where(
        Operation.agent_id == a.id, Operation.state.in_(("PENDING_APPROVAL", "AUTHORIZED", "RESERVED", "EXECUTING",
                                                         "OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED")))).scalar_one()
    d["risk_history"] = [{"factor": r.factor, "weight": r.weight, "at": r.created_at.isoformat()} for r in db.execute(
        select(RiskEvent).where(RiskEvent.agent_id == a.id).order_by(RiskEvent.created_at.desc()).limit(20)).scalars()]
    return d


@router.get("/api/agents")
def list_agents(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    rows = db.execute(select(Agent).where(Agent.tenant_id == p.tenant.id).order_by(Agent.created_at)).scalars().all()
    stats = dict(db.execute(select(Operation.agent_id, func.count()).where(Operation.tenant_id == p.tenant.id)
                            .group_by(Operation.agent_id)).all())
    return [{**safe(a), "operations": stats.get(a.id, 0)} for a in rows]


@router.post("/api/agents")
def create_agent(body: AgentIn, p: Principal = Depends(require("agents.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    depth = 0
    if body.parent_agent_id:
        parent = db.execute(select(Agent).where(Agent.id == body.parent_agent_id, Agent.tenant_id == p.tenant.id)).scalar_one_or_none()
        if parent is None:
            raise HTTPException(404, {"code": "PARENT_AGENT_NOT_FOUND"})
        # Delegation can only narrow authority.
        if not set(body.approved_tools) <= set(parent.approved_tools):
            raise HTTPException(400, {"code": "DELEGATION_CANNOT_EXPAND_TOOLS"})
        if (body.per_action_limit_minor > parent.per_action_limit_minor or body.daily_limit_minor > parent.daily_limit_minor
                or body.monthly_limit_minor > parent.monthly_limit_minor):
            raise HTTPException(400, {"code": "DELEGATION_CANNOT_EXPAND_LIMITS"})
        depth = parent.delegation_depth + 1
        if depth > 3:
            raise HTTPException(400, {"code": "DELEGATION_TOO_DEEP"})
    a = Agent(tenant_id=p.tenant.id, name=body.name, purpose=body.purpose,
              owner_user_id=body.owner_user_id or p.user.id, owner_service=body.owner_service,
              environment=body.environment, approved_tools=body.approved_tools,
              resource_restrictions=body.resource_restrictions, currency=body.currency,
              per_action_limit_minor=body.per_action_limit_minor, daily_limit_minor=body.daily_limit_minor,
              monthly_limit_minor=body.monthly_limit_minor, parent_agent_id=body.parent_agent_id, delegation_depth=depth,
              mode_override=body.mode_override)
    db.add(a)
    db.flush()
    ledger.append(db, p.tenant.id, "agent.registered", {"agent_id": str(a.id), "name": a.name, "tools": a.approved_tools,
                                                        "limits": [a.per_action_limit_minor, a.daily_limit_minor,
                                                                   a.monthly_limit_minor]},
                  actor_type="user", actor_id=str(p.user.id), agent_id=a.id)
    return _agent_view(db, a)


def _get_agent(db: Session, p: Principal, agent_id: uuid.UUID, lock: bool = False) -> Agent:
    q = select(Agent).where(Agent.id == agent_id, Agent.tenant_id == p.tenant.id)
    if lock:
        q = q.with_for_update()
    a = db.execute(q).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, {"code": "AGENT_NOT_FOUND"})
    return a


@router.get("/api/agents/{agent_id}")
def get_agent(agent_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    return _agent_view(db, _get_agent(db, p, agent_id))


class AgentPatch(Strict):
    purpose: str | None = None
    approved_tools: list[str] | None = None
    per_action_limit_minor: int | None = Field(default=None, ge=0)
    daily_limit_minor: int | None = Field(default=None, ge=0)
    monthly_limit_minor: int | None = Field(default=None, ge=0)
    resource_restrictions: dict[str, Any] | None = None
    mode_override: str | None = Field(default=None, pattern="^(enforce|shadow|simulate|none)$")


@router.patch("/api/agents/{agent_id}")
def patch_agent(agent_id: uuid.UUID, body: AgentPatch, p: Principal = Depends(require("agents.write")),
                db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    a = _get_agent(db, p, agent_id, lock=True)
    changes = body.model_dump(exclude_none=True)
    if changes.get("mode_override") == "none":
        changes["mode_override"] = None
        a.mode_override = None
    for k, v in changes.items():
        setattr(a, k, v)
    a.version += 1
    ledger.append(db, p.tenant.id, "agent.updated", {"agent_id": str(a.id), "changes": changes}, actor_type="user",
                  actor_id=str(p.user.id), agent_id=a.id)
    return _agent_view(db, a)


class StatusIn(Strict):
    status: str = Field(pattern="^(active|suspended|revoked)$")
    reason: str = Field(min_length=3, max_length=500)


@router.post("/api/agents/{agent_id}/status")
def set_agent_status(agent_id: uuid.UUID, body: StatusIn, p: Principal = Depends(require("emergency")),
                     db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    """Emergency suspension / revocation. New consequential operations stop immediately; operations whose outcome
    is committed or ambiguous stay available for reconciliation (system authority)."""
    a = _get_agent(db, p, agent_id, lock=True)
    if a.status == "revoked" and body.status != "revoked":
        raise HTTPException(409, {"code": "REVOKED_AGENTS_CANNOT_BE_REACTIVATED"})
    a.status, a.status_reason = body.status, body.reason
    cancelled = 0
    if body.status in ("suspended", "revoked"):
        for op in db.execute(select(Operation).where(Operation.agent_id == a.id, Operation.parent_operation_id.is_(None),
                                                     Operation.state.in_(("PENDING_APPROVAL", "AUTHORIZED", "RESERVED")))
                             .with_for_update()).scalars():
            budgets.release(db, op.id)
            transition(db, op, "CANCELLED", f"agent_{body.status}", f"user:{p.user.id}")
            op.failure_code = "AGENT_NOT_ACTIVE"
            if op.approval_id:
                ap = db.get(Approval, op.approval_id)
                if ap and ap.status in ("PENDING", "APPROVED", "ESCALATED"):
                    ap.status, ap.invalidated_reason = "INVALIDATED", f"AGENT_{body.status.upper()}"
            cancelled += 1
    if body.status == "revoked":
        for c in db.execute(select(AgentCredential).where(AgentCredential.agent_id == a.id,
                                                          AgentCredential.revoked_at.is_(None))).scalars():
            c.revoked_at = _now()
    ledger.append(db, p.tenant.id, f"agent.{body.status}", {"agent_id": str(a.id), "reason": body.reason,
                                                            "cancelled_pending_operations": cancelled},
                  actor_type="user", actor_id=str(p.user.id), agent_id=a.id)
    still = db.execute(select(func.count()).select_from(Operation).where(
        Operation.agent_id == a.id, Operation.state.in_(("EXECUTING", "OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED")))).scalar_one()
    return {"agent": safe(a), "cancelled_pending_operations": cancelled, "operations_under_reconciliation": still}


class CredIn(Strict):
    ttl_days: int = Field(default=30, ge=1, le=365)


@router.post("/api/agents/{agent_id}/credentials")
def issue_credential(agent_id: uuid.UUID, body: CredIn, p: Principal = Depends(require("credentials.write")),
                     db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    a = _get_agent(db, p, agent_id)
    if a.status != "active":
        raise HTTPException(409, {"code": "AGENT_NOT_ACTIVE"})
    client_id = f"agc_{secrets.token_hex(10)}"
    secret = new_token("ags", 32)
    c = AgentCredential(tenant_id=p.tenant.id, agent_id=a.id, client_id=client_id, secret_hash=hash_token(secret),
                        expires_at=_now() + timedelta(days=body.ttl_days), created_by=p.user.id)
    db.add(c)
    db.flush()
    ledger.append(db, p.tenant.id, "credential.issued", {"agent_id": str(a.id), "credential_id": str(c.id),
                                                         "client_id": client_id, "expires_at": c.expires_at.isoformat()},
                  actor_type="user", actor_id=str(p.user.id), agent_id=a.id)
    return {"credential_id": str(c.id), "client_id": client_id, "client_secret": secret,
            "expires_at": c.expires_at.isoformat(), "note": "The secret is shown once. Store it in your secret manager."}


@router.post("/api/agents/{agent_id}/credentials/{cred_id}/rotate")
def rotate_credential(agent_id: uuid.UUID, cred_id: uuid.UUID, p: Principal = Depends(require("credentials.write")),
                      db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    old = db.execute(select(AgentCredential).where(AgentCredential.id == cred_id, AgentCredential.agent_id == agent_id,
                                                   AgentCredential.tenant_id == p.tenant.id)).scalar_one_or_none()
    if old is None:
        raise HTTPException(404, {"code": "CREDENTIAL_NOT_FOUND"})
    old.revoked_at = _now()
    return issue_credential(agent_id, CredIn(), p, db)


@router.post("/api/agents/{agent_id}/credentials/{cred_id}/revoke")
def revoke_credential(agent_id: uuid.UUID, cred_id: uuid.UUID, p: Principal = Depends(require("credentials.write")),
                      db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    c = db.execute(select(AgentCredential).where(AgentCredential.id == cred_id, AgentCredential.agent_id == agent_id,
                                                 AgentCredential.tenant_id == p.tenant.id)).scalar_one_or_none()
    if c is None:
        raise HTTPException(404, {"code": "CREDENTIAL_NOT_FOUND"})
    c.revoked_at = _now()
    ledger.append(db, p.tenant.id, "credential.revoked", {"credential_id": str(c.id)}, actor_type="user",
                  actor_id=str(p.user.id), agent_id=agent_id)
    return {"ok": True}


# --------------------------------------------------------------------------- agent token exchange (client credentials)
class TokenIn(Strict):
    grant_type: str = Field(pattern="^client_credentials$")
    client_id: str
    client_secret: str


@router.post("/v1/agent-token")
def agent_token(body: TokenIn, db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    c = db.execute(select(AgentCredential).where(AgentCredential.client_id == body.client_id)).scalar_one_or_none()
    if c is None or not tokens_equal(c.secret_hash, hash_token(body.client_secret)):
        raise HTTPException(401, {"code": "INVALID_CLIENT"})
    a = db.get(Agent, c.agent_id)
    if c.revoked_at is not None or c.expires_at < _now() or a.status != "active":
        raise HTTPException(401, {"code": "CREDENTIAL_OR_AGENT_INACTIVE"})
    c.last_used_at = _now()
    token, ttl = issue_agent_token(tenant_id=c.tenant_id, agent_id=a.id, credential_id=c.id, environment=a.environment)
    return {"access_token": token, "token_type": "Bearer", "expires_in": ttl}


@router.get("/.well-known/jwks.json")
def well_known_jwks() -> dict[str, Any]:
    return jwks()


@router.get("/api/roles")
def roles() -> dict[str, Any]:
    from .deps import PERMS

    return {"roles": list(ROLES), "permissions": {k: sorted(v) for k, v in PERMS.items()}}


_ = (Reservation,)
