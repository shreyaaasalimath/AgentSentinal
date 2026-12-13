"""Atomic, concurrency-safe financial reservations.

All counters touched by one operation are reserved in ONE database transaction, in a deterministic order (sorted by
counter id) to avoid deadlocks. Each reservation is a single conditional UPDATE:

    UPDATE budget_counters SET reserved_minor = reserved_minor + :amt
    WHERE id = :id AND reserved_minor + committed_minor + :amt <= limit_minor

which PostgreSQL executes under a row lock, so concurrent reservations serialize per counter and can never jointly
exceed the limit. A CHECK constraint enforces the same rule as defence in depth.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from agentsentinel_core.models import Agent, BudgetCounter, Reservation, Tenant
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class Scope:
    scope_type: str
    scope_id: str
    window_key: str
    limit_minor: int
    currency: str

    @property
    def label(self) -> str:
        return self.scope_type


class ReservationFailed(Exception):
    def __init__(self, scope: Scope, available: int):
        super().__init__(f"{scope.scope_type} exhausted (available {available})")
        self.scope = scope
        self.available = available


def windows(tenant: Tenant, at: datetime) -> tuple[str, str]:
    local = at.astimezone(ZoneInfo(tenant.timezone or "UTC"))
    return local.strftime("%Y-%m-%d"), local.strftime("%Y-%m")


def scopes_for_refund(*, tenant: Tenant, agent: Agent, intent_id: uuid.UUID | None, intent_cap: int | None,
                      payment_id: str, refundable_cap: int, currency: str, tenant_daily_limit: int,
                      at: datetime) -> list[Scope]:
    day, month = windows(tenant, at)
    out = [
        Scope("agent_day", str(agent.id), day, agent.daily_limit_minor, currency),
        Scope("agent_month", str(agent.id), month, agent.monthly_limit_minor, currency),
        Scope("tenant_day", str(tenant.id), day, tenant_daily_limit, currency),
        Scope("payment", payment_id, "lifetime", refundable_cap, currency),
    ]
    if intent_id is not None and intent_cap is not None:
        out.append(Scope("intent", str(intent_id), "lifetime", intent_cap, currency))
    return out


def ensure_counters(db: Session, tenant_id: uuid.UUID, scopes: list[Scope]) -> list[BudgetCounter]:
    rows = []
    for sc in scopes:
        db.execute(pg_insert(BudgetCounter).values(
            id=uuid.uuid4(), tenant_id=tenant_id, scope_type=sc.scope_type, scope_id=sc.scope_id,
            window_key=sc.window_key, currency=sc.currency, limit_minor=sc.limit_minor,
        ).on_conflict_do_nothing(constraint="uq_budget_scope"))
        row = db.execute(select(BudgetCounter).where(
            BudgetCounter.tenant_id == tenant_id, BudgetCounter.scope_type == sc.scope_type,
            BudgetCounter.scope_id == sc.scope_id, BudgetCounter.window_key == sc.window_key,
            BudgetCounter.currency == sc.currency)).scalar_one()
        rows.append(row)
    return rows


def sync_limits(db: Session, counters: list[BudgetCounter], scopes: list[Scope]) -> None:
    """Limits can change (policy/agent edits). Lowering a limit below current usage is allowed by CHECK only if
    usage fits, so we clamp at current usage: no new reservations succeed, existing ones are preserved."""
    for c, sc in zip(counters, scopes, strict=True):
        if c.limit_minor != sc.limit_minor:
            db.execute(text("UPDATE budget_counters SET limit_minor = GREATEST(:lim, reserved_minor + committed_minor) "
                            "WHERE id = :id"), {"lim": sc.limit_minor, "id": c.id})


def snapshot(db: Session, tenant_id: uuid.UUID, scopes: list[Scope]) -> dict[str, dict[str, int]]:
    out = {}
    for sc in scopes:
        row = db.execute(select(BudgetCounter).where(
            BudgetCounter.tenant_id == tenant_id, BudgetCounter.scope_type == sc.scope_type,
            BudgetCounter.scope_id == sc.scope_id, BudgetCounter.window_key == sc.window_key,
            BudgetCounter.currency == sc.currency)).scalar_one_or_none()
        used = (row.reserved_minor + row.committed_minor) if row else 0
        out[sc.scope_type] = {"limit_minor": sc.limit_minor, "used_minor": used}
    return out


def reserve(db: Session, *, tenant_id: uuid.UUID, operation_id: uuid.UUID, amount: int, currency: str,
            scopes: list[Scope], enforce: bool = True) -> Reservation | None:
    counters = ensure_counters(db, tenant_id, scopes)
    sync_limits(db, counters, scopes)
    pairs = sorted(zip(counters, scopes, strict=True), key=lambda p: str(p[0].id))
    taken = []
    for c, sc in pairs:
        row = db.execute(text(
            "UPDATE budget_counters SET reserved_minor = reserved_minor + :amt, updated_at = now() "
            "WHERE id = :id AND reserved_minor + committed_minor + :amt <= limit_minor "
            "RETURNING reserved_minor"), {"amt": amount, "id": c.id}).first()
        if row is None:
            if not enforce:
                continue
            cur = db.execute(text("SELECT limit_minor - reserved_minor - committed_minor FROM budget_counters "
                                  "WHERE id=:id"), {"id": c.id}).scalar_one()
            raise ReservationFailed(sc, int(cur))
        taken.append({"counter_id": str(c.id), "scope": sc.scope_type, "amount": amount})
    if not taken:
        return None
    res = Reservation(tenant_id=tenant_id, operation_id=operation_id, amount_minor=amount, currency=currency,
                      status="HELD", counters=taken)
    db.add(res)
    db.flush()
    return res


def _apply(db: Session, res: Reservation, sql: str) -> None:
    for t in sorted(res.counters, key=lambda x: x["counter_id"]):
        db.execute(text(sql), {"amt": t["amount"], "id": t["counter_id"]})


def commit(db: Session, operation_id: uuid.UUID) -> None:
    res = db.execute(select(Reservation).where(Reservation.operation_id == operation_id).with_for_update()).scalar_one_or_none()
    if res is None or res.status != "HELD":
        return
    _apply(db, res, "UPDATE budget_counters SET reserved_minor = reserved_minor - :amt, "
                    "committed_minor = committed_minor + :amt, updated_at = now() WHERE id = :id")
    res.status = "COMMITTED"


def release(db: Session, operation_id: uuid.UUID) -> None:
    res = db.execute(select(Reservation).where(Reservation.operation_id == operation_id).with_for_update()).scalar_one_or_none()
    if res is None or res.status != "HELD":
        return
    _apply(db, res, "UPDATE budget_counters SET reserved_minor = reserved_minor - :amt, updated_at = now() WHERE id = :id")
    res.status = "RELEASED"
