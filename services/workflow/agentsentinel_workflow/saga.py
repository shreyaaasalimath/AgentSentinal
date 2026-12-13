"""Refund completion saga (dependency-aware, durable).

After the refund is VERIFIED+COMMITTED the workflow drives downstream consistency, each as its own governed,
idempotent child operation (same logical keys an agent would use, so agent-initiated and workflow-initiated steps
collapse into one):

    accounting.create_entry  ->  crm.update_customer  ->  notification.send(refund_issued)  ->  support.update_ticket(resolved)

The refund itself is never repeated by the saga. A failing downstream step is retried with backoff; if it keeps
failing the workflow enters REPAIRING with a recovery item, and repair later resumes from that step.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from agentsentinel_connectors.registry import ACTIONS
from agentsentinel_core import ledger
from agentsentinel_core.canonical import digest
from agentsentinel_core.db import session_scope
from agentsentinel_core.models import BusinessIntent, Operation, RecoveryItem, Workflow
from agentsentinel_core.state_machine import transition
from agentsentinel_txn.engine import Engine
from sqlalchemy import select
from sqlalchemy.orm import Session

STEPS = ["accounting", "crm", "notification", "ticket"]


def _now() -> datetime:
    return datetime.now(UTC)


def _child_spec(step: str, wf: Workflow, refund: Operation) -> tuple[str, str, dict[str, Any], str, str] | None:
    ctx = wf.context or {}
    if step == "accounting":
        return ("accounting.create_entry", f"accounting:{refund.id}", {"refund_operation_id": str(refund.id),
                                                                       "memo": "refund booking (workflow)"},
                "ledger", str(refund.id))
    if step == "crm":
        if not ctx.get("customer_id"):
            return None
        return ("crm.update_customer", f"crm:wf:{wf.id}", {"customer_id": ctx["customer_id"],
                                                          "note": f"Refund {refund.provider_ref} verified (op {refund.id})",
                                                          "fields": {"last_refund_ref": refund.provider_ref or ""}},
                "customer", ctx["customer_id"])
    if step == "notification":
        if not ctx.get("customer_id"):
            return None
        return ("notification.send", f"notify:{refund.id}:refund_issued",
                {"customer_id": ctx["customer_id"], "template": "refund_issued", "related_operation_id": str(refund.id)},
                "customer", ctx["customer_id"])
    if step == "ticket":
        if not ctx.get("ticket_id"):
            return None
        return ("support.update_ticket", f"ticket:wf:{wf.id}:resolved",
                {"ticket_id": ctx["ticket_id"], "status": "resolved", "related_operation_id": str(refund.id),
                 "comment": f"Refund {refund.provider_ref} verified and booked. Resolving."}, "ticket", ctx["ticket_id"])
    return None


class Saga:
    def __init__(self, engine: Engine):
        self.engine = engine

    def advance(self, workflow_id: uuid.UUID) -> None:
        with session_scope() as db:
            wf = db.execute(select(Workflow).where(Workflow.id == workflow_id).with_for_update()).scalar_one()
            if wf.paused or wf.state in ("COMPLETED", "FAILED"):
                return
            refund = db.get(Operation, uuid.UUID(wf.steps["refund"]["operation_id"]))
            steps = dict(wf.steps)
            steps["refund"] = {**steps["refund"], "status": refund.state}
            if refund.state in ("FAILED", "DENIED", "CANCELLED", "EXPIRED"):
                wf.state, wf.steps = "FAILED", steps
                self._close_intent(db, wf, "cancelled")
                return
            if refund.state != "COMMITTED":
                wf.steps = steps
                return
            for step in STEPS:
                spec = _child_spec(step, wf, refund)
                if spec is None:
                    steps[step] = {"status": "SKIPPED"}
                    continue
                action, lkey, params, ttype, tid = spec
                child = db.execute(select(Operation).where(Operation.tenant_id == wf.tenant_id,
                                                           Operation.logical_key == lkey)).scalar_one_or_none()
                if child is None:
                    child = self._create_child(db, wf, refund, action, lkey, params, ttype, tid)
                    steps[step] = {"operation_id": str(child.id), "status": child.state}
                    wf.steps, wf.state = steps, "RUNNING"
                    return
                steps[step] = {"operation_id": str(child.id), "status": child.state}
                if child.state == "COMMITTED":
                    continue
                if child.state in ("FAILED", "MANUAL_RECONCILIATION_REQUIRED", "COMPENSATION_FAILED"):
                    wf.state, wf.steps = "REPAIRING", steps
                    self._open_repair(db, wf, child, step)
                    return
                wf.steps, wf.state = steps, "RUNNING"
                return  # step in flight
            wf.steps, wf.state, wf.completed_at = steps, "COMPLETED", _now()
            for r in db.execute(select(RecoveryItem).where(RecoveryItem.workflow_id == wf.id,
                                                           RecoveryItem.status != "RESOLVED")).scalars():
                r.status, r.resolution, r.resolved_by, r.resolved_at = "RESOLVED", "workflow completed", "system:saga", _now()
            self._close_intent(db, wf, "completed")
            ledger.append(db, wf.tenant_id, "workflow.completed", {"workflow_id": str(wf.id), "steps": steps},
                          actor_type="system", actor_id="saga", workflow_id=wf.id, intent_id=wf.intent_id)

    def _close_intent(self, db: Session, wf: Workflow, status: str) -> None:
        if wf.intent_id:
            it = db.get(BusinessIntent, wf.intent_id)
            if it and it.status == "active" and it.max_operations <= 1:
                it.status = status

    def _create_child(self, db: Session, wf: Workflow, refund: Operation, action: str, lkey: str, params: dict[str, Any],
                      ttype: str, tid: str) -> Operation:
        conn_key, decl = ACTIONS[action]
        child = Operation(tenant_id=wf.tenant_id, agent_id=refund.agent_id, intent_id=wf.intent_id, workflow_id=wf.id,
                          parent_operation_id=refund.id, logical_key=lkey, action_type=action, target_type=ttype,
                          target_id=tid, connector=conn_key, params=params, payload_digest=digest(params),
                          amount_minor=0, currency=refund.currency, state="PROPOSED", reversibility=decl.reversibility,
                          is_financial=False, mode=refund.mode, policy_version_id=refund.policy_version_id,
                          provider_idempotency_key=f"as_op_{uuid.uuid4()}", correlation_id=refund.correlation_id)
        db.add(child)
        db.flush()
        child.provider_idempotency_key = f"as_op_{child.id}"
        transition(db, child, "VALIDATED", "workflow_step", "system:saga")
        transition(db, child, "SIMULATED", "deterministic_step", "system:saga")
        transition(db, child, "AUTHORIZED", "authorized_by_intent_completion_conditions", "system:saga")
        self.engine.enqueue(db, child, "execute")
        ledger.append(db, wf.tenant_id, "workflow.step_started", {"workflow_id": str(wf.id), "action": action,
                                                                  "operation_id": str(child.id)},
                      actor_type="system", actor_id="saga", workflow_id=wf.id, operation_id=child.id)
        return child

    def _open_repair(self, db: Session, wf: Workflow, child: Operation, step: str) -> None:
        exists = db.execute(select(RecoveryItem).where(RecoveryItem.workflow_id == wf.id, RecoveryItem.kind == "DOWNSTREAM_FAILURE",
                                                       RecoveryItem.status != "RESOLVED")).scalar_one_or_none()
        if exists:
            return
        db.add(RecoveryItem(tenant_id=wf.tenant_id, operation_id=child.id, workflow_id=wf.id, kind="DOWNSTREAM_FAILURE",
                            severity="high",
                            summary=f"Refund is VERIFIED and money has moved, but step '{step}' ({child.action_type}) failed. "
                                    "Repair downstream state; never re-issue the refund.",
                            details={"step": step, "failure": child.failure_code}))

    def mark_step_dead(self, op_id: uuid.UUID, error: str) -> None:
        """Called when a downstream step exhausted its retries (the op is left AUTHORIZED, never executing)."""
        with session_scope() as db:
            op = db.execute(select(Operation).where(Operation.id == op_id).with_for_update()).scalar_one()
            op.failure_code = f"RETRIES_EXHAUSTED:{error[:60]}"
            if op.workflow_id and op.parent_operation_id:
                wf = db.get(Workflow, op.workflow_id)
                wf.state = "REPAIRING"
                step = next((k for k, v in wf.steps.items() if v.get("operation_id") == str(op.id)), op.action_type)
                self._open_repair(db, wf, op, step)

    def repair(self, tenant_id: uuid.UUID, workflow_id: uuid.UUID, user: str) -> dict[str, Any]:
        """Resume a REPAIRING workflow: failed downstream child ops get a fresh attempt (idempotent keys)."""
        with session_scope() as db:
            wf = db.execute(select(Workflow).where(Workflow.id == workflow_id, Workflow.tenant_id == tenant_id)
                            .with_for_update()).scalar_one_or_none()
            if wf is None:
                raise LookupError("workflow not found")
            n = 0
            for v in wf.steps.values():
                oid = v.get("operation_id")
                if not oid:
                    continue
                op = db.execute(select(Operation).where(Operation.id == uuid.UUID(oid)).with_for_update()).scalar_one()
                if op.parent_operation_id is None:
                    continue  # the refund itself is never retried by repair
                if op.state == "FAILED":
                    # Definitively rejected step: archive it; advance() creates a fresh child operation.
                    op.logical_key = f"{op.logical_key}#archived:{op.id}"
                    n += 1
                elif op.state == "AUTHORIZED":
                    self.engine.enqueue(db, op, "execute", dedupe=f"{op.id}:repair:{op.version}:{_now().timestamp()}")
                    n += 1
            wf.state = "RUNNING"
            db.flush()
            from agentsentinel_core.models import WorkflowJob
            db.add(WorkflowJob(tenant_id=wf.tenant_id, workflow_id=wf.id, step="saga_advance", status="QUEUED",
                               dedupe_key=f"{wf.id}:repair_advance:{_now().timestamp()}", payload={}))
            ledger.append(db, wf.tenant_id, "workflow.repair_started", {"workflow_id": str(wf.id), "steps_retried": n},
                          actor_type="user", actor_id=user, workflow_id=wf.id)
            return {"workflow_id": str(wf.id), "steps_retried": n}
