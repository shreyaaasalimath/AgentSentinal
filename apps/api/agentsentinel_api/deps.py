from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

from agentsentinel_core.crypto import gateway_signature, hash_token, tokens_equal
from agentsentinel_core.db import new_session
from agentsentinel_core.models import Membership, Tenant, User, UserSession
from agentsentinel_core.settings import get_settings
from agentsentinel_txn.engine import AgentClaims
from fastapi import Cookie, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

PERMS: dict[str, set[str]] = {
    "owner": {"*"},
    "security_admin": {"read", "policies.draft", "twin.run", "agents.write", "credentials.write", "policies.write", "policies.publish", "settings.write",
                       "connectors.write", "emergency", "ledger.read", "ledger.export", "incidents.write", "intents.write",
                       "team.write"},
    "finance_approver": {"read", "approvals.decide", "recovery.write", "compensation.authorize", "intents.write",
                         "ledger.read", "simulate"},
    "developer": {"read", "agents.write", "policies.draft", "simulate", "twin.run", "ledger.read"},
    "incident_investigator": {"read", "incidents.write", "ledger.read", "ledger.export", "replay", "simulate"},
    "auditor": {"read", "ledger.read", "ledger.export"},
    "viewer": {"read"},
}


def get_db() -> Iterator[Session]:
    db = new_session()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


@dataclass
class Principal:
    user: User
    tenant: Tenant
    role: str
    session: UserSession

    def can(self, perm: str) -> bool:
        p = PERMS.get(self.role, set())
        return "*" in p or perm in p or (perm == "read" and bool(p))

    @property
    def actor(self) -> str:
        return f"user:{self.user.id}"


def current_principal(request: Request, as_session: str | None = Cookie(default=None),
                      x_csrf_token: str | None = Header(default=None), db: Session = Depends(get_db, scope="function")) -> Principal:
    if not as_session:
        raise HTTPException(401, {"code": "NOT_AUTHENTICATED"})
    sess = db.execute(select(UserSession).where(UserSession.token_hash == hash_token(as_session))).scalar_one_or_none()
    if sess is None or sess.revoked_at is not None or sess.expires_at < datetime.now(UTC):
        raise HTTPException(401, {"code": "SESSION_EXPIRED"})
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        if not x_csrf_token or not tokens_equal(x_csrf_token, sess.csrf_token):
            raise HTTPException(403, {"code": "CSRF_TOKEN_INVALID"})
    user = db.get(User, sess.user_id)
    m = db.execute(select(Membership).where(Membership.user_id == user.id, Membership.tenant_id == sess.tenant_id)).scalar_one_or_none()
    if m is None or not user.is_active:
        raise HTTPException(403, {"code": "NO_MEMBERSHIP"})
    return Principal(user=user, tenant=db.get(Tenant, sess.tenant_id), role=m.role, session=sess)


def require(perm: str):
    def dep(p: Principal = Depends(current_principal)) -> Principal:
        if not p.can(perm):
            raise HTTPException(403, {"code": "INSUFFICIENT_ROLE", "required": perm, "role": p.role})
        return p

    return dep


async def gateway_claims(request: Request, x_as_claims: str = Header(default=""),
                         x_as_timestamp: str = Header(default=""), x_as_signature: str = Header(default="")) -> AgentClaims:
    """Internal endpoints accept calls only from the gateway (HMAC over timestamp, verified claims and body)."""
    body = await request.body()
    try:
        ts = int(x_as_timestamp)
    except ValueError as e:
        raise HTTPException(401, {"code": "GATEWAY_AUTH_REQUIRED"}) from e
    if abs(time.time() - ts) > 60:
        raise HTTPException(401, {"code": "GATEWAY_SIGNATURE_EXPIRED"})
    expected = gateway_signature(body, x_as_timestamp, x_as_claims)
    if not x_as_signature or not tokens_equal(expected, x_as_signature):
        raise HTTPException(401, {"code": "GATEWAY_SIGNATURE_INVALID"})
    parts = dict(p.split("=", 1) for p in x_as_claims.split(";") if "=" in p)
    try:
        return AgentClaims(tenant_id=uuid.UUID(parts["tid"]), agent_id=uuid.UUID(parts["sub"]),
                           credential_id=uuid.UUID(parts["cid"]), correlation_id=parts.get("corr"))
    except (KeyError, ValueError) as e:
        raise HTTPException(401, {"code": "GATEWAY_CLAIMS_INVALID"}) from e


def integration_tenant(x_as_integration_key: str = Header(default=""), db: Session = Depends(get_db, scope="function")) -> Tenant:
    """Trusted enterprise backend (e.g. the support platform after a human agent approves a case) creating intents."""
    if not x_as_integration_key:
        raise HTTPException(401, {"code": "INTEGRATION_KEY_REQUIRED"})
    h = hash_token(x_as_integration_key)
    for t in db.execute(select(Tenant)).scalars():
        if tokens_equal((t.settings or {}).get("integration_key_hash", ""), h):
            return t
    raise HTTPException(401, {"code": "INTEGRATION_KEY_INVALID"})


settings = get_settings
