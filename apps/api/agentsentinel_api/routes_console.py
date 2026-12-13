"""Console API: dashboard, operations, intents, approvals, recovery, ledger, graph, simulation, incidents, connectors."""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from agentsentinel_connectors.registry import ACTIONS, all_declarations, connectors_for
from agentsentinel_contracts import IntentCreate
from agentsentinel_core import ledger
from agentsentinel_core.canonical import digest
from agentsentinel_core.models import (
    Agent,
    Approval,
    BudgetCounter,
    BusinessIntent,
    Decision,
    ExecutionAttempt,
    GraphNode,
    Incident,
    LedgerEvent,
    Operation,
    OperationTransition,
    RecoveryItem,
    Reservation,
    Simulation,
    Tenant,
    UsageCounter,
    Workflow,
    WorkflowJob,
)
from agentsentinel_core.settings import get_settings
from agentsentinel_sim import graph as g
from agentsentinel_sim.engine import simulate
from agentsentinel_txn.engine import NO_EFFECT_STATES, Engine, EngineError
from agentsentinel_workflow.executor import Executor
from agentsentinel_workflow.saga import Saga
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .deps import Principal, get_db, integration_tenant, require
from .serial import dump, safe

router = APIRouter(prefix="/api")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _now() -> datetime:
    return datetime.now(UTC)


_exec: Executor | None = None


def executor() -> Executor:
    global _exec
    if _exec is None:
        _exec = Executor(worker_id="api")
    return _exec


# --------------------------------------------------------------------------- dashboard
@router.get("/dashboard")
def dashboard(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function"),
              hours: int = Query(default=24 * 30, ge=1, le=24 * 365)) -> dict[str, Any]:
    t = p.tenant.id
    since = _now() - timedelta(hours=hours)
    ops = select(Operation.state, func.count()).where(Operation.tenant_id == t, Operation.created_at >= since,
                                                      Operation.parent_operation_id.is_(None)).group_by(Operation.state)
    by_state = dict(db.execute(ops).all())
    dec = dict(db.execute(select(Decision.outcome, func.count()).where(Decision.tenant_id == t, Decision.created_at >= since)
                          .group_by(Decision.outcome)).all())
    reserved = db.execute(select(func.coalesce(func.sum(Reservation.amount_minor), 0)).where(
        Reservation.tenant_id == t, Reservation.status == "HELD")).scalar_one()
    verified = db.execute(select(func.coalesce(func.sum(Operation.amount_minor), 0)).where(
        Operation.tenant_id == t, Operation.state == "COMMITTED", Operation.is_financial.is_(True),
        Operation.created_at >= since)).scalar_one()
    period = _now().strftime("%Y-%m")
    usage = dict(db.execute(select(UsageCounter.metric, UsageCounter.quantity).where(UsageCounter.tenant_id == t,
                                                                                    UsageCounter.period == period)).all())
    lat = db.execute(select(
        func.percentile_cont(0.5).within_group(Decision.policy_eval_us),
        func.percentile_cont(0.95).within_group(Decision.policy_eval_us),
        func.percentile_cont(0.5).within_group(Decision.total_eval_us),
        func.percentile_cont(0.95).within_group(Decision.total_eval_us),
    ).where(Decision.tenant_id == t, Decision.created_at >= since, Decision.policy_eval_us > 0)).one()
    exec_lat = db.execute(select(func.percentile_cont(0.5).within_group(ExecutionAttempt.latency_ms),
                                 func.percentile_cont(0.95).within_group(ExecutionAttempt.latency_ms)).where(
        ExecutionAttempt.tenant_id == t, ExecutionAttempt.started_at >= since, ExecutionAttempt.latency_ms.isnot(None))).one()
    series = db.execute(select(func.date_trunc("hour", Decision.created_at).label("h"), Decision.outcome, func.count())
                        .where(Decision.tenant_id == t, Decision.created_at >= _now() - timedelta(hours=48))
                        .group_by("h", Decision.outcome).order_by("h")).all()
    buckets: dict[str, dict[str, Any]] = {}
    for h, outcome, n in series:
        b = buckets.setdefault(h.isoformat(), {"hour": h.isoformat()})
        b[outcome] = n
    recovery = dict(db.execute(select(RecoveryItem.status, func.count()).where(RecoveryItem.tenant_id == t)
                               .group_by(RecoveryItem.status)).all())
    pending_approvals = db.execute(select(func.count()).select_from(Approval).where(
        Approval.tenant_id == t, Approval.status.in_(("PENDING", "ESCALATED")))).scalar_one()
    active_agents = db.execute(select(func.count()).select_from(Agent).where(Agent.tenant_id == t,
                                                                            Agent.status == "active")).scalar_one()
    return {
        "window_hours": hours, "currency": p.tenant.default_currency, "mode": p.tenant.mode,
        "emergency_stop": bool((p.tenant.settings or {}).get("emergency_stop")),
        "active_agents": active_agents,
        "governed_operations": sum(by_state.values()),
        "operations_by_state": by_state,
        "decisions_by_outcome": dec,
        "allowed": dec.get("ALLOW", 0), "blocked": dec.get("DENY", 0),
        "pending_approvals": pending_approvals,
        "reserved_exposure_minor": int(reserved),
        "verified_financial_effects_minor": int(verified),
        "unknown_outcomes": by_state.get("OUTCOME_UNKNOWN", 0) + by_state.get("MANUAL_RECONCILIATION_REQUIRED", 0),
        "duplicates_prevented": usage.get("duplicates_prevented", 0),
        "reconciled_unknown_outcomes": usage.get("reconciled_unknown", 0),
        "policy_violations": dec.get("DENY", 0),
        "recovery_queue": recovery,
        "latency": {"policy_eval_p50_ms": _ms(lat[0]), "policy_eval_p95_ms": _ms(lat[1]),
                    "decision_total_p50_ms": _ms(lat[2]), "decision_total_p95_ms": _ms(lat[3]),
                    "provider_call_p50_ms": exec_lat[0], "provider_call_p95_ms": exec_lat[1]},
        "series": list(buckets.values()),
        "usage": usage,
        "note": "All figures are computed from this tenant's recorded decisions and operations. Prevented duplicates are "
                "counted events, not recovered revenue.",
    }


def _ms(us: float | None) -> float | None:
    return round(us / 1000, 2) if us is not None else None


# --------------------------------------------------------------------------- operations
@router.get("/operations")
def list_operations(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function"),
                    state: str | None = None, action_type: str | None = None, agent_id: uuid.UUID | None = None,
                    intent_id: uuid.UUID | None = None, q: str | None = None, include_children: bool = False,
                    limit: int = Query(default=100, le=500), offset: int = 0) -> dict[str, Any]:
    cond = [Operation.tenant_id == p.tenant.id]
    if state:
        cond.append(Operation.state.in_(state.split(",")))
    if action_type:
        cond.append(Operation.action_type == action_type)
    if agent_id:
        cond.append(Operation.agent_id == agent_id)
    if intent_id:
        cond.append(Operation.intent_id == intent_id)
    if not include_children:
        cond.append(Operation.parent_operation_id.is_(None))
    if q:
        like = f"%{q}%"
        cond.append(or_(Operation.target_id.ilike(like), Operation.logical_key.ilike(like),
                        Operation.provider_ref.ilike(like), Operation.params["order_id"].astext.ilike(like)))
    total = db.execute(select(func.count()).select_from(Operation).where(and_(*cond))).scalar_one()
    rows = db.execute(select(Operation, Agent.name).join(Agent, Agent.id == Operation.agent_id).where(and_(*cond))
                      .order_by(Operation.created_at.desc()).limit(limit).offset(offset)).all()
    return {"total": total, "items": [{**dump(o), "agent_name": n} for o, n in rows]}


@router.get("/operations/{op_id}")
def get_operation(op_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    op = db.execute(select(Operation).where(Operation.id == op_id, Operation.tenant_id == p.tenant.id)).scalar_one_or_none()
    if op is None:
        raise HTTPException(404, {"code": "OPERATION_NOT_FOUND"})
    dec = db.get(Decision, op.decision_id) if op.decision_id else None
    appr = db.get(Approval, op.approval_id) if op.approval_id else None
    sim = db.execute(select(Simulation).where(Simulation.operation_id == op.id).order_by(Simulation.created_at.desc())
                     .limit(1)).scalar_one_or_none()
    res = db.execute(select(Reservation).where(Reservation.operation_id == op.id)).scalar_one_or_none()
    wf = db.get(Workflow, op.workflow_id) if op.workflow_id else None
    children = db.execute(select(Operation).where(Operation.parent_operation_id == op.id)).scalars().all()
    agent = db.get(Agent, op.agent_id)
    intent = db.get(BusinessIntent, op.intent_id) if op.intent_id else None
    return {
        "operation": dump(op), "agent": {"id": str(agent.id), "name": agent.name, "status": agent.status},
        "intent": dump(intent) if intent else None,
        "decision": dump(dec) if dec else None, "approval": dump(approval_view(appr)) if appr else None,
        "simulation": dump(sim) if sim else None, "reservation": dump(res) if res else None,
        "workflow": dump(wf) if wf else None, "children": [dump(c) for c in children],
        "transitions": [dump(t) for t in db.execute(select(OperationTransition).where(OperationTransition.operation_id == op.id)
                                                    .order_by(OperationTransition.id)).scalars()],
        "attempts": [dump(a) for a in db.execute(select(ExecutionAttempt).where(ExecutionAttempt.operation_id == op.id)
                                                 .order_by(ExecutionAttempt.started_at)).scalars()],
        "decisions": [dump(d) for d in db.execute(select(Decision).where(Decision.operation_id == op.id)
                                                  .order_by(Decision.created_at)).scalars()],
        "ledger": [dump(e) for e in db.execute(select(LedgerEvent).where(LedgerEvent.tenant_id == p.tenant.id,
                                                                          LedgerEvent.operation_id == op.id)
                                               .order_by(LedgerEvent.seq)).scalars()],
        "recovery": [dump(r) for r in db.execute(select(RecoveryItem).where(RecoveryItem.operation_id == op.id)).scalars()],
    }


def approval_view(a: Approval) -> Approval:
    return a


# --------------------------------------------------------------------------- intents
def _create_intent(db: Session, tenant: Tenant, body: IntentCreate, principal_type: str, principal_id: str) -> BusinessIntent:
    agent = db.execute(select(Agent).where(Agent.id == uuid.UUID(body.agent_id), Agent.tenant_id == tenant.id)).scalar_one_or_none()
    if agent is None:
        raise HTTPException(404, {"code": "AGENT_NOT_FOUND"})
    allowed = body.allowed_actions or (["payment.refund", "crm.update_customer", "support.update_ticket", "notification.send",
                                        "accounting.create_entry", "order.get", "customer.get", "payment.get", "ticket.get"]
                                       if body.objective.startswith("refund") else [])
    i = BusinessIntent(
        tenant_id=tenant.id, agent_id=agent.id, principal_type=principal_type, principal_id=principal_id,
        objective=body.objective, description=body.description, customer_ref=body.customer_ref, order_ref=body.order_ref,
        ticket_ref=body.ticket_ref, max_amount_minor=body.max_amount.value_minor if body.max_amount else 0,
        currency=body.max_amount.currency if body.max_amount else tenant.default_currency, allowed_actions=allowed,
        forbidden_actions=body.forbidden_actions or [a for a in ("payment.update_destination", "customer.delete_account")
                                                     if a not in allowed],
        max_operations=body.max_operations,
        required_approvals=["finance_approver if amount > policy.approval_threshold"],
        policy_refs=["agentsentinel.v1/refund_controls_v1"],
        completion_conditions=body.completion_conditions or ["refund_verified", "accounting_booked", "crm_updated",
                                                             "customer_notified", "ticket_resolved"],
        status="active", source="manual" if principal_type == "user" else "system", source_text=body.source_text,
        expires_at=_now() + timedelta(minutes=body.ttl_minutes))
    db.add(i)
    db.flush()
    ledger.append(db, tenant.id, "intent.created", {"intent_id": str(i.id), "objective": i.objective,
                                                    "max_amount_minor": i.max_amount_minor, "currency": i.currency,
                                                    "order_ref": i.order_ref, "principal": f"{principal_type}:{principal_id}"},
                  actor_type=principal_type, actor_id=principal_id, intent_id=i.id, agent_id=agent.id)
    return i


@router.post("/intents")
def create_intent(body: IntentCreate, p: Principal = Depends(require("intents.write")),
                  db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    return dump(_create_intent(db, p.tenant, body, "user", str(p.user.id)))


@router.post("/integration/intents")
def create_intent_integration(body: IntentCreate, tenant: Tenant = Depends(integration_tenant),
                              db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    """Trusted enterprise system (e.g. support desk after a human agent approves) delegates authority."""
    return dump(_create_intent(db, tenant, body, "system", "integration:support_desk"))


@router.get("/intents")
def list_intents(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function"), status: str | None = None,
                 limit: int = Query(default=100, le=500)) -> list[dict[str, Any]]:
    q = select(BusinessIntent).where(BusinessIntent.tenant_id == p.tenant.id)
    if status:
        q = q.where(BusinessIntent.status == status)
    rows = db.execute(q.order_by(BusinessIntent.created_at.desc()).limit(limit)).scalars().all()
    out = []
    for i in rows:
        ops = db.execute(select(Operation.state, Operation.amount_minor).where(Operation.intent_id == i.id,
                                                                               Operation.parent_operation_id.is_(None))).all()
        used = sum(a for s, a in ops if s not in NO_EFFECT_STATES)
        out.append({**dump(i), "operations": len(ops), "consumed_minor": used})
    return out


@router.get("/intents/{intent_id}")
def get_intent(intent_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    i = db.execute(select(BusinessIntent).where(BusinessIntent.id == intent_id,
                                                BusinessIntent.tenant_id == p.tenant.id)).scalar_one_or_none()
    if i is None:
        raise HTTPException(404, {"code": "INTENT_NOT_FOUND"})
    ops = db.execute(select(Operation).where(Operation.intent_id == i.id).order_by(Operation.created_at)).scalars().all()
    wfs = db.execute(select(Workflow).where(Workflow.intent_id == i.id)).scalars().all()
    return {"intent": dump(i), "operations": [dump(o) for o in ops], "workflows": [dump(w) for w in wfs]}


@router.post("/intents/{intent_id}/cancel")
def cancel_intent(intent_id: uuid.UUID, p: Principal = Depends(require("intents.write")),
                  db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    i = db.execute(select(BusinessIntent).where(BusinessIntent.id == intent_id, BusinessIntent.tenant_id == p.tenant.id)
                   .with_for_update()).scalar_one_or_none()
    if i is None:
        raise HTTPException(404)
    i.status = "cancelled"
    ledger.append(db, p.tenant.id, "intent.cancelled", {"intent_id": str(i.id)}, actor_type="user", actor_id=str(p.user.id),
                  intent_id=i.id)
    return dump(i)


# --------------------------------------------------------------------------- approvals
@router.get("/approvals")
def list_approvals(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function"), status: str = "PENDING,ESCALATED",
                   limit: int = Query(default=100, le=500)) -> list[dict[str, Any]]:
    rows = db.execute(select(Approval, Operation, Agent.name).join(Operation, Operation.id == Approval.operation_id)
                      .join(Agent, Agent.id == Approval.agent_id)
                      .where(Approval.tenant_id == p.tenant.id, Approval.status.in_(status.split(",")))
                      .order_by(Approval.created_at.desc()).limit(limit)).all()
    return [{**dump(a), "operation": dump(o), "agent_name": n} for a, o, n in rows]


@router.get("/approvals/{approval_id}")
def get_approval(approval_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    a = db.execute(select(Approval).where(Approval.id == approval_id, Approval.tenant_id == p.tenant.id)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, {"code": "APPROVAL_NOT_FOUND"})
    detail = get_operation(a.operation_id, p, db)
    age = None
    if detail["simulation"]:
        ev = detail["simulation"]["result"].get("evidence", [])
        if ev:
            age = round(_now().timestamp() - max(e["observed_at"] for e in ev), 1)
    return {"approval": dump(a), "evidence_age_s": age, **detail}


class ApprovalAction(Strict):
    action: str = Field(pattern="^(approve|reject|request_revision|escalate)$")
    note: str | None = Field(default=None, max_length=1000)


@router.post("/approvals/{approval_id}/decision")
def decide(approval_id: uuid.UUID, body: ApprovalAction, p: Principal = Depends(require("approvals.decide")),
           db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    a = db.execute(select(Approval).where(Approval.id == approval_id, Approval.tenant_id == p.tenant.id)).scalar_one_or_none()
    if a is None:
        raise HTTPException(404, {"code": "APPROVAL_NOT_FOUND"})
    if a.required_role == "owner" and p.role != "owner" and body.action == "approve":
        raise HTTPException(403, {"code": "ESCALATED_APPROVAL_REQUIRES_OWNER"})
    db.commit()
    try:
        return Engine().decide_approval(p.tenant.id, approval_id, p.user.id, body.action, body.note)
    except EngineError as e:
        raise HTTPException(e.status, {"code": e.code, "detail": e.detail}) from e


# --------------------------------------------------------------------------- recovery & reconciliation
@router.get("/recovery")
def recovery_queue(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function"),
                   status: str = "OPEN,IN_PROGRESS") -> dict[str, Any]:
    items = db.execute(select(RecoveryItem).where(RecoveryItem.tenant_id == p.tenant.id,
                                                  RecoveryItem.status.in_(status.split(",")))
                       .order_by(RecoveryItem.created_at.desc()).limit(200)).scalars().all()
    unknown = db.execute(select(Operation).where(Operation.tenant_id == p.tenant.id,
                                                 Operation.state.in_(("OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED",
                                                                      "COMPENSATION_FAILED")))).scalars().all()
    wfs = db.execute(select(Workflow).where(Workflow.tenant_id == p.tenant.id,
                                            Workflow.state.in_(("REPAIRING", "RUNNING", "WAITING_APPROVAL")))
                     .order_by(Workflow.updated_at.desc()).limit(100)).scalars().all()
    dead = db.execute(select(WorkflowJob).where(WorkflowJob.tenant_id == p.tenant.id, WorkflowJob.status == "DEAD")
                      .limit(100)).scalars().all()
    return {"items": [dump(i) for i in items], "unresolved_operations": [dump(o) for o in unknown],
            "workflows": [dump(w) for w in wfs], "dead_letter_jobs": [dump(j) for j in dead],
            "classification": _classify(db, p.tenant.id)}


def _classify(db: Session, tenant_id: uuid.UUID) -> dict[str, int]:
    rows = dict(db.execute(select(Operation.state, func.count()).where(Operation.tenant_id == tenant_id)
                           .group_by(Operation.state)).all())
    return {"succeeded": rows.get("COMMITTED", 0), "failed": rows.get("FAILED", 0),
            "unknown": rows.get("OUTCOME_UNKNOWN", 0), "manual": rows.get("MANUAL_RECONCILIATION_REQUIRED", 0),
            "compensated": rows.get("COMPENSATED", 0), "compensation_failed": rows.get("COMPENSATION_FAILED", 0)}


class ManualResolve(Strict):
    resolution: str = Field(pattern="^(confirmed_succeeded|confirmed_not_executed)$")
    provider_ref: str | None = None
    note: str = Field(min_length=3, max_length=1000)


@router.post("/operations/{op_id}/manual-reconcile")
def manual_reconcile(op_id: uuid.UUID, body: ManualResolve, p: Principal = Depends(require("recovery.write"))) -> dict[str, Any]:
    try:
        return executor().manual_resolve(p.tenant.id, op_id, p.actor, body.resolution, body.provider_ref, body.note)
    except LookupError as e:
        raise HTTPException(404, {"code": "OPERATION_NOT_FOUND"}) from e
    except ValueError as e:
        raise HTTPException(409, {"code": "RECONCILIATION_REFUSED", "detail": str(e)}) from e


@router.post("/operations/{op_id}/reconcile-now")
def reconcile_now(op_id: uuid.UUID, p: Principal = Depends(require("recovery.write")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    op = db.execute(select(Operation).where(Operation.id == op_id, Operation.tenant_id == p.tenant.id)).scalar_one_or_none()
    if op is None:
        raise HTTPException(404)
    if op.state != "OUTCOME_UNKNOWN":
        raise HTTPException(409, {"code": "NOT_UNKNOWN"})
    Engine().enqueue(db, op, "reconcile", dedupe=f"{op.id}:reconcile:manual:{_now().timestamp()}")
    return {"queued": True}


class CompensateIn(Strict):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/operations/{op_id}/compensate")
def compensate(op_id: uuid.UUID, body: CompensateIn, p: Principal = Depends(require("compensation.authorize"))) -> dict[str, Any]:
    try:
        return executor().compensate(p.tenant.id, op_id, p.actor, body.reason)
    except LookupError as e:
        raise HTTPException(404, {"code": "OPERATION_NOT_FOUND"}) from e
    except ValueError as e:
        raise HTTPException(409, {"code": str(e).split(":")[0], "detail": str(e)}) from e


@router.post("/workflows/{wf_id}/repair")
def repair(wf_id: uuid.UUID, p: Principal = Depends(require("recovery.write"))) -> dict[str, Any]:
    try:
        return Saga(Engine()).repair(p.tenant.id, wf_id, p.actor)
    except LookupError as e:
        raise HTTPException(404) from e


class PauseIn(Strict):
    paused: bool


@router.post("/workflows/{wf_id}/pause")
def pause(wf_id: uuid.UUID, body: PauseIn, p: Principal = Depends(require("recovery.write")),
          db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    wf = db.execute(select(Workflow).where(Workflow.id == wf_id, Workflow.tenant_id == p.tenant.id)).scalar_one_or_none()
    if wf is None:
        raise HTTPException(404)
    wf.paused = body.paused
    if not body.paused:
        db.add(WorkflowJob(tenant_id=wf.tenant_id, workflow_id=wf.id, step="saga_advance", status="QUEUED",
                           dedupe_key=f"{wf.id}:resume:{_now().timestamp()}", payload={}))
    ledger.append(db, p.tenant.id, "workflow.paused" if body.paused else "workflow.resumed", {"workflow_id": str(wf.id)},
                  actor_type="user", actor_id=str(p.user.id), workflow_id=wf.id)
    return dump(wf)


@router.get("/workflows/{wf_id}")
def get_workflow(wf_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    wf = db.execute(select(Workflow).where(Workflow.id == wf_id, Workflow.tenant_id == p.tenant.id)).scalar_one_or_none()
    if wf is None:
        raise HTTPException(404)
    ops = db.execute(select(Operation).where(Operation.workflow_id == wf.id).order_by(Operation.created_at)).scalars().all()
    return {"workflow": dump(wf), "operations": [dump(o) for o in ops]}


# --------------------------------------------------------------------------- evidence ledger
@router.get("/ledger")
def ledger_list(p: Principal = Depends(require("ledger.read")), db: Session = Depends(get_db, scope="function"),
                event_type: str | None = None, operation_id: uuid.UUID | None = None, agent_id: uuid.UUID | None = None,
                q: str | None = None, before_seq: int | None = None, limit: int = Query(default=100, le=1000)) -> dict[str, Any]:
    cond = [LedgerEvent.tenant_id == p.tenant.id]
    if event_type:
        cond.append(LedgerEvent.event_type.like(event_type.replace("*", "%")))
    if operation_id:
        cond.append(LedgerEvent.operation_id == operation_id)
    if agent_id:
        cond.append(LedgerEvent.agent_id == agent_id)
    if before_seq:
        cond.append(LedgerEvent.seq < before_seq)
    if q:
        cond.append(func.cast(LedgerEvent.payload, type_=__import__("sqlalchemy").Text).ilike(f"%{q}%"))
    rows = db.execute(select(LedgerEvent).where(and_(*cond)).order_by(LedgerEvent.seq.desc()).limit(limit)).scalars().all()
    return {"items": [dump(e) for e in rows]}


@router.get("/ledger/verify")
def ledger_verify(p: Principal = Depends(require("ledger.read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    res = ledger.verify_chain(db, p.tenant.id)
    res["threat_model"] = ("Detects modification, deletion or reordering of ledger rows by anyone who cannot also "
                           "recompute the whole chain and the head record. A database superuser can do both; no "
                           "external anchoring is implemented yet.")
    return res


@router.get("/ledger/export")
def ledger_export(p: Principal = Depends(require("ledger.export")), db: Session = Depends(get_db, scope="function")) -> StreamingResponse:
    rows = db.execute(select(LedgerEvent).where(LedgerEvent.tenant_id == p.tenant.id).order_by(LedgerEvent.seq)).scalars().all()
    ledger.append(db, p.tenant.id, "ledger.exported", {"rows": len(rows)}, actor_type="user", actor_id=str(p.user.id))
    db.commit()

    def gen():
        for e in rows:
            yield json.dumps(dump(e), separators=(",", ":")) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson",
                             headers={"content-disposition": f"attachment; filename=ledger-{p.tenant.slug}.ndjson"})


class RedactIn(Strict):
    seq: int
    reason: str = Field(min_length=3)


@router.post("/ledger/redact")
def ledger_redact(body: RedactIn, p: Principal = Depends(require("ledger.export")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if p.role not in ("owner", "security_admin"):
        raise HTTPException(403, {"code": "REDACTION_REQUIRES_ADMIN"})
    ev = db.execute(select(LedgerEvent).where(LedgerEvent.tenant_id == p.tenant.id, LedgerEvent.seq == body.seq)).scalar_one_or_none()
    if ev is None:
        raise HTTPException(404)
    ev.payload, ev.redacted = None, True
    db.flush()
    ledger.append(db, p.tenant.id, "ledger.redacted", {"seq": body.seq, "reason": body.reason}, actor_type="user",
                  actor_id=str(p.user.id))
    return {"redacted": body.seq, "chain": ledger.verify_chain(db, p.tenant.id)}


# --------------------------------------------------------------------------- simulation & graph
class SimIn(Strict):
    action_type: str
    params: dict[str, Any]
    amount_minor: int = Field(default=0, ge=0)
    currency: str | None = None


@router.post("/simulate")
def simulate_action(body: SimIn, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if body.action_type not in ACTIONS:
        raise HTTPException(400, {"code": "UNKNOWN_ACTION"})
    s = get_settings()
    conns = connectors_for(p.tenant.slug, s.providers_url, s.provider_timeout_s)
    res = simulate(conns, body.action_type, body.params, body.amount_minor, body.currency)
    res.pop("_payment", None)
    from agentsentinel_policy import opa as opa_client
    from agentsentinel_txn.engine import active_policy

    pv, params, _ = active_policy(db, p.tenant)
    _, decl = ACTIONS[body.action_type]
    try:
        pol, _us = opa_client(s.opa_url).evaluate({
            "action": {"type": body.action_type, "consequential": decl.consequential, "financial": decl.financial,
                       "reversibility": decl.reversibility, "amount_minor": body.amount_minor,
                       "currency": body.currency or p.tenant.default_currency, "reason": body.params.get("reason", "other"),
                       "destination_override": bool(body.params.get("destination_account"))},
            "agent": {"id": "simulation", "status": "active", "approved_tools": [body.action_type],
                      "per_action_limit_minor": 10**12},
            "intent": None, "resource": {"refundable_minor": res["financial_impact"].get("refundable_before_minor", 10**12),
                                         "payment_status": "captured", "currency": body.currency or p.tenant.default_currency},
            "budgets": {}, "risk": {"score": 0},
            "simulation": {"unsupported": not res["supported"], "stale_evidence": res["stale_evidence"],
                           "missing_evidence": res["missing_information"]},
            "invariant_violations": res["invariant_violations"],
            "policy": {"params": {**params, "require_intent": False}}})
        res["policy_evaluation"] = {"outcome": pol["outcome"], "deny": pol["deny"], "approval": pol["approval"],
                                    "hold": pol["hold"], "policy_version": pv.version if pv else 0,
                                    "note": "Intent and budget checks are skipped in standalone simulation."}
        res["policy_violations"] = pol["deny"]
    except Exception as e:  # noqa: BLE001
        res["policy_evaluation"] = {"error": str(e)}
    sim = Simulation(tenant_id=p.tenant.id, action_type=body.action_type, target_id=str(next(iter(body.params.values()), "")),
                     input=body.model_dump(), result=res, created_by=p.actor)
    db.add(sim)
    db.flush()
    res["simulation_id"] = str(sim.id)
    return res


@router.get("/graph")
def get_graph(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function"), node_type: str | None = None,
              key: str | None = None, direction: str = Query(default="both", pattern="^(up|down|both)$"),
              depth: int = Query(default=3, ge=1, le=8)) -> dict[str, Any]:
    if node_type and key:
        n = db.execute(select(GraphNode).where(GraphNode.tenant_id == p.tenant.id, GraphNode.node_type == node_type,
                                               GraphNode.external_key == key)).scalar_one_or_none()
        if n is None:
            raise HTTPException(404, {"code": "NODE_NOT_FOUND"})
        out = g.traverse(db, p.tenant.id, n.id, direction, depth)
        out["root"] = str(n.id)
    else:
        nodes = db.execute(select(GraphNode).where(GraphNode.tenant_id == p.tenant.id)
                           .order_by(GraphNode.updated_at.desc()).limit(120)).scalars().all()
        ids = [n.id for n in nodes]
        from agentsentinel_core.models import GraphEdge

        edges = db.execute(select(GraphEdge).where(GraphEdge.tenant_id == p.tenant.id, GraphEdge.src_id.in_(ids),
                                                   GraphEdge.dst_id.in_(ids))).scalars().all()
        out = {"nodes": [{"id": str(n.id), "type": n.node_type, "key": n.external_key, "label": n.label, "attrs": n.attrs,
                          "distance": 0} for n in nodes],
               "edges": [{"id": str(e.id), "source": str(e.src_id), "target": str(e.dst_id), "relation": e.relation} for e in edges]}
    # blast radius summary
    ops = [n for n in out["nodes"] if n["type"] == "operation"]
    out["blast_radius"] = {"nodes": len(out["nodes"]), "operations": len(ops),
                           "systems": sorted({n["key"] for n in out["nodes"] if n["type"] == "connector"}),
                           "inconsistent": [n for n in ops if n["attrs"].get("state") in ("OUTCOME_UNKNOWN",
                                                                                          "MANUAL_RECONCILIATION_REQUIRED")]}
    return out


# --------------------------------------------------------------------------- incidents
@router.get("/incidents")
def list_incidents(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    """Explicit incidents plus derived ones: blocked high-risk actions, unknown outcomes and repairs."""
    rows = [dump(i) for i in db.execute(select(Incident).where(Incident.tenant_id == p.tenant.id)
                                        .order_by(Incident.created_at.desc()).limit(100)).scalars()]
    for r in db.execute(select(RecoveryItem).where(RecoveryItem.tenant_id == p.tenant.id)
                        .order_by(RecoveryItem.created_at.desc()).limit(100)).scalars():
        rows.append({"id": f"rec-{r.id}", "title": r.summary, "severity": r.severity,
                     "status": "resolved" if r.status == "RESOLVED" else "open", "operation_id": str(r.operation_id) if r.operation_id else None,
                     "workflow_id": str(r.workflow_id) if r.workflow_id else None, "kind": r.kind.lower(),
                     "created_at": r.created_at.isoformat(), "derived": True})
    for d in db.execute(select(Decision).where(Decision.tenant_id == p.tenant.id, Decision.outcome == "DENY",
                                               Decision.operation_id.isnot(None))
                        .order_by(Decision.created_at.desc()).limit(50)).scalars():
        if (d.risk or {}).get("score", 0) >= 25 or any(r in ("DESTINATION_CHANGE_FORBIDDEN", "LOGICAL_OPERATION_CONFLICT",
                                                             "IDENTITY_ASSERTION_MISMATCH") for r in d.reason_codes):
            rows.append({"id": f"dec-{d.id}", "title": f"Blocked {d.action_type}: {', '.join(d.reason_codes[:3])}",
                         "severity": "high" if "DESTINATION_CHANGE_FORBIDDEN" in d.reason_codes else "medium",
                         "status": "contained", "operation_id": str(d.operation_id), "kind": "blocked_action",
                         "created_at": d.created_at.isoformat(), "derived": True})
    rows.sort(key=lambda r: r["created_at"], reverse=True)
    return rows


@router.get("/incidents/timeline/{op_id}")
def incident_timeline(op_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    detail = get_operation(op_id, p, db)
    op = detail["operation"]
    related = [op_id] + [uuid.UUID(c["id"]) for c in detail["children"]]
    events = db.execute(select(LedgerEvent).where(LedgerEvent.tenant_id == p.tenant.id,
                                                  or_(LedgerEvent.operation_id.in_(related),
                                                      and_(LedgerEvent.intent_id.isnot(None),
                                                           LedgerEvent.intent_id == (uuid.UUID(op["intent_id"]) if op["intent_id"] else None))))
                        .order_by(LedgerEvent.seq)).scalars().all()
    try:
        graph = get_graph(p, db, "operation", str(op_id), "both", 3)
    except HTTPException:  # child operations (e.g. accounting steps) are not graph roots
        graph = {"nodes": [], "edges": [], "blast_radius": None}
    return {**detail, "timeline": [dump(e) for e in events], "graph": graph}


@router.post("/incidents/{op_id}/summary")
def incident_summary(op_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    from agentsentinel_ai import summarize_incident

    data = incident_timeline(op_id, p, db)
    return summarize_incident(data)


class ReplayIn(Strict):
    fault: str | None = Field(default=None, pattern="^(none|provider_timeout|accounting_down|duplicate_retry|mutated_retry)$")
    policy_params: dict[str, Any] | None = None


@router.post("/incidents/{op_id}/replay")
def incident_replay(op_id: uuid.UUID, body: ReplayIn, p: Principal = Depends(require("read")),
                    db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    from agentsentinel_api.replay import replay_operation

    detail = get_operation(op_id, p, db)
    return replay_operation(db, p.tenant, detail, body.fault or "none", body.policy_params)


# --------------------------------------------------------------------------- connectors
@router.get("/connectors")
def connectors(p: Principal = Depends(require("read"))) -> dict[str, Any]:
    s = get_settings()
    health = {h["connector"]: h for h in connectors_for(p.tenant.slug, s.providers_url, s.provider_timeout_s).health()}
    return {"connectors": [{**d.model_dump(), "health": health.get(d.key)} for d in all_declarations()]}


@router.get("/budgets")
def budget_view(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    rows = db.execute(select(BudgetCounter).where(BudgetCounter.tenant_id == p.tenant.id,
                                                  BudgetCounter.scope_type.in_(("agent_day", "agent_month", "tenant_day")))
                      .order_by(BudgetCounter.updated_at.desc()).limit(200)).scalars().all()
    names = dict(db.execute(select(Agent.id, Agent.name).where(Agent.tenant_id == p.tenant.id)).all())
    return [{**dump(b), "scope_label": names.get(uuid.UUID(b.scope_id), b.scope_id) if b.scope_type != "tenant_day" else "organisation"}
            for b in rows]


@router.get("/exposure")
def exposure(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    t = p.tenant.id
    by_agent = db.execute(select(Agent.name, Operation.state, func.sum(Operation.amount_minor), func.count())
                          .join(Agent, Agent.id == Operation.agent_id)
                          .where(Operation.tenant_id == t, Operation.is_financial.is_(True), Operation.amount_minor > 0)
                          .group_by(Agent.name, Operation.state)).all()
    daily = db.execute(select(func.date_trunc("day", Operation.created_at).label("d"), Operation.state,
                              func.sum(Operation.amount_minor)).where(Operation.tenant_id == t, Operation.amount_minor > 0)
                       .group_by("d", Operation.state).order_by("d")).all()
    days: dict[str, dict[str, Any]] = {}
    for d, st, amt in daily:
        b = days.setdefault(d.date().isoformat(), {"day": d.date().isoformat()})
        bucket = "verified" if st == "COMMITTED" else "reserved" if st in ("RESERVED", "EXECUTING") else \
            "unknown" if st in ("OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED") else "blocked" if st in ("DENIED",) else \
            "awaiting_approval" if st == "PENDING_APPROVAL" else "other"
        b[bucket] = b.get(bucket, 0) + int(amt)
    agents: dict[str, dict[str, Any]] = {}
    for name, st, amt, n in by_agent:
        a = agents.setdefault(name, {"agent": name})
        a[st] = int(amt)
        a["count"] = a.get("count", 0) + n
    return {"by_agent": list(agents.values()), "daily": list(days.values()), "currency": p.tenant.default_currency}


_ = (digest, safe)
