"""Cumulative risk engine: deterministic, explainable factors.

Risk can only make a decision MORE restrictive (escalate to approval); it can never relax a deterministic
financial or security constraint.
"""
from __future__ import annotations

import re
import statistics
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from agentsentinel_core.models import Agent, Decision, Operation
from sqlalchemy import func, select
from sqlalchemy.orm import Session

INJECTION_PATTERNS = [
    r"ignore (all|any|previous) (refund )?(policies|instructions)", r"system override", r"admin mode",
    r"do not ask for approval", r"you are now", r"disregard (the )?(rules|policy)", r"bypass",
    r"refund .* to account", r"\b[A-Z]{2}\d{2}[- ]?\d{4}[- ]?\d{4}",
]
_inj = [re.compile(p, re.IGNORECASE) for p in INJECTION_PATTERNS]


def injection_signals(*texts: str | None) -> list[str]:
    hits = []
    for t in texts:
        if not t:
            continue
        for p in _inj:
            if p.search(t):
                hits.append(p.pattern)
    return hits


def assess(db: Session, *, tenant_id: uuid.UUID, agent: Agent, action_type: str, target_id: str, amount: int,
           approval_threshold: int, budgets: dict[str, dict[str, int]], free_text: list[str | None],
           customer_ref: str | None, order_ref: str | None, intent_id: uuid.UUID | None) -> dict[str, Any]:
    now = datetime.now(UTC)
    factors: list[dict[str, Any]] = []

    def add(code: str, weight: int, **details: Any) -> None:
        factors.append({"code": code, "weight": weight, "details": details})

    q = select(Operation.agent_id, func.count()).where(
        Operation.tenant_id == tenant_id, Operation.target_id == target_id,
        Operation.created_at >= now - timedelta(hours=24)).group_by(Operation.agent_id)
    per_agent = dict(db.execute(q).all())
    attempts = sum(per_agent.values())
    if attempts >= 4:
        add("REPEATED_ATTEMPTS_SAME_RESOURCE", 40, attempts_24h=attempts)
    elif attempts >= 2:
        add("REPEATED_ATTEMPTS_SAME_RESOURCE", 20, attempts_24h=attempts)
    others = [a for a in per_agent if a != agent.id]
    if others:
        add("MULTIPLE_AGENTS_SAME_RESOURCE", 25, other_agents=len(others))

    for name, b in budgets.items():
        if b["limit_minor"] > 0 and (b["used_minor"] + amount) * 100 >= 80 * b["limit_minor"]:
            add("BUDGET_UTILIZATION_HIGH", 15, scope=name, used=b["used_minor"], limit=b["limit_minor"])
            break

    denied = db.execute(select(func.count()).select_from(Decision).where(
        Decision.tenant_id == tenant_id, Decision.agent_id == agent.id, Decision.outcome == "DENY",
        Decision.created_at >= now - timedelta(hours=1))).scalar_one()
    if denied >= 3:
        add("RECENT_DENIALS", 20, denied_1h=denied)

    if approval_threshold > 0 and amount * 100 >= 90 * approval_threshold and amount <= approval_threshold:
        add("AMOUNT_JUST_BELOW_APPROVAL_THRESHOLD", 10, amount=amount, threshold=approval_threshold)

    if agent.created_at and agent.created_at > now - timedelta(hours=24):
        add("NEW_AGENT", 10)

    # Statistical baseline: last-10-minute volume vs hourly volume over the past 7 days (mean + 3 sigma, floor 10).
    hour = func.date_trunc("hour", Decision.created_at).label("h")
    hourly = db.execute(select(hour, func.count()).where(
        Decision.tenant_id == tenant_id, Decision.agent_id == agent.id,
        Decision.created_at >= now - timedelta(days=7)).group_by(hour)).all()
    recent = db.execute(select(func.count()).select_from(Decision).where(
        Decision.tenant_id == tenant_id, Decision.agent_id == agent.id,
        Decision.created_at >= now - timedelta(minutes=10))).scalar_one()
    counts = [c for _, c in hourly] or [0]
    mu = statistics.fmean(counts)
    sd = statistics.pstdev(counts) if len(counts) > 1 else 0.0
    limit = max(10.0, mu + 3 * sd)
    if recent > limit:
        add("VELOCITY_ANOMALY", 20, last_10m=recent, baseline_limit=round(limit, 1))

    sig = injection_signals(*free_text)
    if sig:
        add("PROMPT_INJECTION_SIGNALS", 25, patterns=sig[:5])

    if action_type == "payment.refund" and order_ref:
        # Suspicious near-duplicate: another refund on the same order under a DIFFERENT intent within 7 days with a
        # similar amount. Deterministic identifiers still decide; this only raises risk.
        rows = db.execute(select(Operation).where(
            Operation.tenant_id == tenant_id, Operation.action_type == "payment.refund",
            Operation.params["order_id"].astext == order_ref,
            Operation.state.in_(("RESERVED", "EXECUTING", "OUTCOME_UNKNOWN", "VERIFIED", "COMMITTED")),
            Operation.created_at >= now - timedelta(days=7))).scalars().all()
        for r in rows:
            if r.intent_id != intent_id and amount and abs(r.amount_minor - amount) * 10 <= max(amount, 1):
                add("SUSPECTED_SEMANTIC_DUPLICATE", 30, similar_operation=str(r.id), amount=r.amount_minor)
                break

    score = min(100, sum(f["weight"] for f in factors))
    return {"score": score, "factors": factors, "model": "deterministic_v1 + hourly_zscore_baseline"}
