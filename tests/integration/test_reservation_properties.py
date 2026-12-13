"""Property test of the core money invariant against real PostgreSQL: concurrent conditional reservations on a
shared counter can never exceed its limit, and the CHECK constraint rejects violations even from buggy code."""
from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from agentsentinel_core.db import get_engine
from agentsentinel_txn import budgets
from agentsentinel_txn.budgets import ReservationFailed, Scope
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError


@pytest.fixture(scope="module")
def tenant():
    tid = uuid.uuid4()
    with get_engine().begin() as c:
        c.execute(text("INSERT INTO tenants (id, slug, name, plan, mode, default_currency, timezone, settings, retention_days, synthetic, created_at) "
                       "VALUES (:id, :slug, 'prop-test', 'developer', 'enforce', 'USD', 'UTC', '{}', 30, true, now())"),
                  {"id": tid, "slug": f"prop-{tid.hex[:8]}"})
    yield tid
    with get_engine().begin() as c:
        c.execute(text("DELETE FROM budget_counters WHERE tenant_id=:t"), {"t": tid})
        c.execute(text("SET LOCAL agentsentinel.retention_purge = 'on'"))
        c.execute(text("DELETE FROM ledger_events WHERE tenant_id=:t"), {"t": tid})
        c.execute(text("DELETE FROM tenants WHERE id=:t"), {"t": tid})


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(limit=st.integers(min_value=0, max_value=100_000),
       amounts=st.lists(st.integers(min_value=1, max_value=40_000), min_size=1, max_size=24))
def test_concurrent_reservations_never_exceed_limit(tenant, limit, amounts):
    from sqlalchemy.orm import Session

    scope = Scope("tenant_day", f"prop-{uuid.uuid4().hex}", "2026-12-13", limit, "USD")
    with Session(get_engine()) as db:
        budgets.ensure_counters(db, tenant, [scope])
        db.commit()

    def one(amount: int) -> int:
        with Session(get_engine()) as db:
            counter = budgets.ensure_counters(db, tenant, [scope])[0]
            row = db.execute(text(
                "UPDATE budget_counters SET reserved_minor = reserved_minor + :amt "
                "WHERE id = :id AND reserved_minor + committed_minor + :amt <= limit_minor RETURNING reserved_minor"),
                {"amt": amount, "id": counter.id}).first()
            db.commit()
            return amount if row else 0

    with ThreadPoolExecutor(8) as ex:
        accepted = list(ex.map(one, amounts))
    with Session(get_engine()) as db:
        reserved = db.execute(text("SELECT reserved_minor FROM budget_counters WHERE tenant_id=:t AND scope_id=:s"),
                              {"t": tenant, "s": scope.scope_id}).scalar_one()
    assert reserved == sum(accepted) <= limit
    rejected = [a for a, acc in zip(amounts, accepted) if acc == 0]
    for a in rejected:  # every rejection was justified at the end state (monotone counter)
        assert reserved + a > limit or a > limit


def test_check_constraint_blocks_overcommit_even_without_condition(tenant):
    from sqlalchemy.orm import Session

    scope = Scope("tenant_day", f"chk-{uuid.uuid4().hex}", "2026-12-13", 1000, "USD")
    with Session(get_engine()) as db:
        c = budgets.ensure_counters(db, tenant, [scope])[0]
        db.commit()
        with pytest.raises(IntegrityError):
            db.execute(text("UPDATE budget_counters SET reserved_minor = 5000 WHERE id=:id"), {"id": c.id})
            db.commit()


def test_reserve_raises_with_remaining_capacity(tenant):
    from sqlalchemy.orm import Session

    scope = Scope("agent_day", f"r-{uuid.uuid4().hex}", "2026-12-13", 1000, "USD")
    with Session(get_engine()) as db:
        c = budgets.ensure_counters(db, tenant, [scope])[0]
        db.execute(text("UPDATE budget_counters SET reserved_minor = 800 WHERE id=:id"), {"id": c.id})
        db.commit()
        with pytest.raises(ReservationFailed) as ei:
            budgets.reserve(db, tenant_id=tenant, operation_id=uuid.uuid4(), amount=300, currency="USD", scopes=[scope])
        assert ei.value.available == 200
