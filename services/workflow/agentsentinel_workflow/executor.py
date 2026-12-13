"""Durable execution, verification, unknown-outcome reconciliation and compensation of operations.

Discipline (the reason duplicate financial effects cannot occur in supported flows):
1. An ``execution_attempts`` row with status STARTED is COMMITTED *before* any external call.
2. The provider idempotency key is ``as_op_<operation id>`` for every attempt of the same logical operation.
3. Any ambiguous result (timeout, transport error, 5xx, worker crash) moves the operation to OUTCOME_UNKNOWN; the
   reservation stays held.
4. OUTCOME_UNKNOWN is resolved only by an authoritative provider lookup (metadata.as_op_id). A re-send happens only
   if the lookup is authoritative AND negative AND the first attempt is still inside the provider's idempotency
   window — and it reuses the same key. Otherwise a human reconciles.
5. Budgets are committed only after the provider receipt is verified.
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from agentsentinel_connectors.base import ExecResult, Outcome
from agentsentinel_connectors.local import ConnectorUnavailable
from agentsentinel_connectors.registry import connectors_for
from agentsentinel_core import ledger
from agentsentinel_core.db import session_scope
from agentsentinel_core.models import (
    Agent,
    Approval,
    ExecutionAttempt,
    Incident,
    Operation,
    OutboxEvent,
    RecoveryItem,
    Tenant,
)
from agentsentinel_core.money import format_minor
from agentsentinel_core.settings import Settings, get_settings
from agentsentinel_core.state_machine import transition
from agentsentinel_txn import budgets
from agentsentinel_txn.engine import Engine, bump_usage
from agentsentinel_txn.logical import payment_state_digest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

log = logging.getLogger("agentsentinel.executor")
MAX_RESENDS = 3


class Retry(Exception):
    def __init__(self, delay_s: float, reason: str):
        super().__init__(reason)
        self.delay_s = delay_s


def _now() -> datetime:
    return datetime.now(UTC)


class Executor:
    def __init__(self, settings: Settings | None = None, worker_id: str = "worker"):
        self.s = settings or get_settings()
        self.engine = Engine(self.s)
        self.worker_id = worker_id

    def conns(self, tenant: Tenant):
        return connectors_for(tenant.slug, self.s.providers_url, self.s.provider_timeout_s)

    # ------------------------------------------------------------------ helpers
    def _recovery(self, db: Session, op: Operation, kind: str, summary: str, severity: str = "medium",
                  details: dict[str, Any] | None = None) -> None:
        existing = db.execute(select(RecoveryItem).where(RecoveryItem.operation_id == op.id, RecoveryItem.kind == kind,
                                                         RecoveryItem.status != "RESOLVED")).scalar_one_or_none()
        if existing:
            existing.details = {**existing.details, **(details or {})}
            return
        db.add(RecoveryItem(tenant_id=op.tenant_id, operation_id=op.id, workflow_id=op.workflow_id, kind=kind,
                            severity=severity, summary=summary, details=details or {}))
        db.add(OutboxEvent(tenant_id=op.tenant_id, topic="recovery.opened", key=str(op.id),
                           payload={"operation_id": str(op.id), "kind": kind, "summary": summary}))

    def _resolve_recovery(self, db: Session, op: Operation, kinds: tuple[str, ...], resolution: str) -> None:
        for r in db.execute(select(RecoveryItem).where(RecoveryItem.operation_id == op.id, RecoveryItem.kind.in_(kinds),
                                                       RecoveryItem.status != "RESOLVED")).scalars():
            r.status, r.resolution, r.resolved_by, r.resolved_at = "RESOLVED", resolution, "system:reconciler", _now()

    def _incident(self, db: Session, op: Operation, kind: str, title: str, severity: str) -> None:
        db.add(Incident(tenant_id=op.tenant_id, title=title, severity=severity, operation_id=op.id,
                        workflow_id=op.workflow_id, agent_id=op.agent_id, kind=kind,
                        summary=f"{op.action_type} {op.id}: {title}"))

    def _lock(self, db: Session, op_id: uuid.UUID) -> Operation:
        return db.execute(select(Operation).where(Operation.id == op_id).with_for_update()).scalar_one()

    def _connector_params(self, db: Session, op: Operation) -> dict[str, Any]:
        """Parameters sent to the provider are derived from AgentSentinel's verified state, not from agent text."""
        p = dict(op.params)
        if op.action_type == "payment.refund":
            return {"payment_id": p["payment_id"], "amount_minor": op.amount_minor, "reason": p["reason"]}
        if op.action_type == "accounting.create_entry":
            ref = db.get(Operation, uuid.UUID(p["refund_operation_id"]))
            if ref is None or ref.state not in ("VERIFIED", "COMMITTED") or not ref.receipt:
                raise ValueError("ACCOUNTING_REQUIRES_VERIFIED_PAYMENT")
            return {"amount_minor": ref.receipt["amount"], "currency": ref.receipt["currency"],
                    "payment_id": ref.receipt["payment"], "refund_ref": ref.receipt["id"],
                    "memo": f"Refund {ref.receipt['id']} for {ref.params.get('order_id')} (op {ref.id})"}
        if op.action_type == "notification.send":
            ref = db.get(Operation, uuid.UUID(p["related_operation_id"])) if p.get("related_operation_id") else None
            body = self.render_notification(p["template"], ref, p.get("body"))
            return {"customer_id": p["customer_id"], "template": p["template"], "body": body}
        if op.action_type == "support.update_ticket":
            return {"ticket_id": p["ticket_id"], "status": p.get("status"), "comment": p.get("comment") or ""}
        if op.action_type == "crm.update_customer":
            return {"customer_id": p["customer_id"], "note": p.get("note"), "fields": p.get("fields", {})}
        return p

    @staticmethod
    def render_notification(template: str, ref: Operation | None, agent_text: str | None) -> str:
        if template == "refund_issued":
            if ref is None or ref.state != "COMMITTED" or not ref.receipt:
                raise ValueError("NOTIFICATION_MUST_REFLECT_VERIFIED_OUTCOME")
            return (f"Your refund of {format_minor(ref.receipt['amount'], ref.receipt['currency'])} has been issued to "
                    f"your original payment method (reference {ref.receipt['id']}). It may take 5-10 business days to appear.")
        if template == "refund_pending":
            return "Your refund request is being processed. We will confirm once the payment provider completes it."
        if template == "refund_failed":
            return "We could not complete your refund automatically. A member of our team will contact you."
        return (agent_text or "")[:1000]

    # ------------------------------------------------------------------ execute
    def execute(self, op_id: uuid.UUID) -> None:
        with session_scope() as db:
            op = self._lock(db, op_id)
            tenant = db.get(Tenant, op.tenant_id)
            if op.state == "EXECUTING":
                last = db.execute(select(ExecutionAttempt).where(ExecutionAttempt.operation_id == op.id)
                                  .order_by(ExecutionAttempt.started_at.desc()).limit(1)).scalar_one_or_none()
                if last is not None and last.status == "STARTED":
                    # A previous worker died (or its lease expired) between recording the attempt and the result.
                    last.status, last.error_class, last.finished_at = "UNKNOWN", "worker_lost_during_call", _now()
                    transition(db, op, "OUTCOME_UNKNOWN", "worker_crash_recovery", f"worker:{self.worker_id}")
                    ledger.append(db, op.tenant_id, "operation.outcome_unknown",
                                  {"operation_id": str(op.id), "cause": "worker_lost_during_call",
                                   "attempt": last.attempt_no}, actor_type="system", actor_id=self.worker_id,
                                  operation_id=op.id)
                    self._recovery(db, op, "UNKNOWN_OUTCOME", "Worker lost during provider call; reconciling",
                                   "high", {"attempt": last.attempt_no})
                    self.engine.enqueue(db, op, "reconcile")
                return
            if op.state not in ("RESERVED", "AUTHORIZED"):
                return
            agent = db.get(Agent, op.agent_id)
            system_initiated = bool(op.parent_operation_id)
            if not system_initiated and (agent.status != "active" or tenant.settings.get("emergency_stop")):
                budgets.release(db, op.id)
                transition(db, op, "CANCELLED", "agent_not_active_before_execution", "system:executor")
                op.failure_code = "AGENT_NOT_ACTIVE"
                ledger.append(db, op.tenant_id, "operation.cancelled", {"operation_id": str(op.id),
                                                                        "reason": "agent_not_active_before_execution"},
                              actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                return
            appr = db.get(Approval, op.approval_id) if op.approval_id else None
            if appr is not None and (appr.status not in ("APPROVED", "USED") or appr.payload_digest != op.payload_digest
                                     or (appr.status == "APPROVED" and appr.expires_at < _now())):
                budgets.release(db, op.id)
                transition(db, op, "CANCELLED", "approval_binding_invalid", "system:executor")
                op.failure_code = "APPROVAL_BINDING_INVALID"
                return
            try:
                cparams = self._connector_params(db, op)
            except ValueError as e:
                transition(db, op, "FAILED", str(e), "system:executor")
                op.failure_code = str(e)
                budgets.release(db, op.id)
                return
            # Time-of-check/time-of-use: re-read authoritative state immediately before the call.
            if op.action_type == "payment.refund":
                try:
                    p = self.conns(tenant).by_key["payments"].read_state("payment", op.params["payment_id"]).data
                except ConnectorUnavailable as e:
                    raise Retry(1.0, "provider state unavailable for revalidation") from e
                refundable = p["amount_captured"] - p["amount_refunded"]
                sd = payment_state_digest(p)
                changed = (appr is not None and appr.state_digest and appr.state_digest != sd)
                if refundable < op.amount_minor or changed:
                    budgets.release(db, op.id)
                    if appr is not None:
                        appr.status, appr.invalidated_reason = "INVALIDATED", "RESOURCE_STATE_CHANGED"
                    transition(db, op, "CANCELLED", "state_changed_since_authorization", "system:executor")
                    op.failure_code = "STATE_CHANGED_REQUIRES_REEVALUATION"
                    op.logical_key = f"{op.logical_key}#archived:{op.id}"
                    ledger.append(db, op.tenant_id, "operation.revalidation_failed",
                                  {"operation_id": str(op.id), "refundable_minor": refundable,
                                   "state_digest_now": sd, "approved_state_digest": appr.state_digest if appr else None},
                                  actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                    return
            if appr is not None and appr.status == "APPROVED":
                appr.status, appr.used_at = "USED", _now()
            n = db.execute(select(func.count()).select_from(ExecutionAttempt).where(
                ExecutionAttempt.operation_id == op.id, ExecutionAttempt.kind == "execute")).scalar_one()
            att = ExecutionAttempt(tenant_id=op.tenant_id, operation_id=op.id, attempt_no=n + 1, kind="execute",
                                   connector=op.connector, provider_idempotency_key=op.provider_idempotency_key,
                                   status="STARTED", request=cparams, worker_id=self.worker_id)
            db.add(att)
            transition(db, op, "EXECUTING", "attempt_started", f"worker:{self.worker_id}")
            ledger.append(db, op.tenant_id, "execution.attempt_started",
                          {"operation_id": str(op.id), "attempt": n + 1, "idempotency_key": op.provider_idempotency_key},
                          actor_type="system", actor_id=self.worker_id, operation_id=op.id)
            att_id = att.id
            tenant_slug = tenant.slug
        # ---- external call (no DB transaction or lock held)
        self._call_and_record(op_id, att_id, tenant_slug, cparams)

    def _call_and_record(self, op_id: uuid.UUID, att_id: uuid.UUID, tenant_slug: str, cparams: dict[str, Any]) -> None:
        with session_scope() as db:
            op = db.get(Operation, op_id)
            conn, _ = connectors_for(tenant_slug, self.s.providers_url, self.s.provider_timeout_s).for_action(op.action_type)
            key, action = op.provider_idempotency_key, op.action_type
        res = conn.execute(action, cparams, idempotency_key=key, metadata={"as_op_id": str(op_id)})
        if self.s.fault_crash_after_provider_call and os.environ.get("AS_ENV", "development") != "production":
            log.error("FAULT INJECTION: crashing worker after provider call (op %s)", op_id)
            os._exit(137)
        self._record_result(op_id, att_id, res, conn, cparams)

    def _record_result(self, op_id: uuid.UUID, att_id: uuid.UUID, res: ExecResult, conn: Any,
                       cparams: dict[str, Any]) -> None:
        verify = None
        if res.outcome == Outcome.SUCCEEDED and not res.pending:
            with session_scope() as db:
                op = db.get(Operation, op_id)
                expected = self._expected(op, cparams)
            try:
                verify = conn.verify(op.action_type, res, expected)
            except ConnectorUnavailable:
                verify = None
        with session_scope() as db:
            op = self._lock(db, op_id)
            att = db.get(ExecutionAttempt, att_id)
            att.finished_at, att.latency_ms, att.response = _now(), res.latency_ms, res.response
            att.error_class = res.error_class
            if op.state != "EXECUTING":
                att.status = "UNKNOWN"
                return
            if res.outcome == Outcome.SUCCEEDED and res.pending:
                att.status = "SUCCEEDED"
                op.provider_ref = res.provider_ref
                op.receipt = res.response
                ledger.append(db, op.tenant_id, "execution.pending", {"operation_id": str(op.id), "provider_ref": res.provider_ref},
                              actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                self.engine.enqueue(db, op, "verify_pending", delay_s=0.5, dedupe=f"{op.id}:verify_pending:{_now().timestamp()}")
                return
            if res.outcome == Outcome.SUCCEEDED:
                att.status = "SUCCEEDED"
                op.provider_ref = res.provider_ref
                if verify is None:
                    transition(db, op, "OUTCOME_UNKNOWN", "verification_unavailable", "system:verifier")
                    self.engine.enqueue(db, op, "reconcile", delay_s=0.5)
                    return
                self._apply_verification(db, op, verify.verified, verify.observed, verify.mismatches)
                return
            if res.outcome == Outcome.FAILED and res.retryable:
                att.status = "FAILED"
                back = "RESERVED" if op.is_financial and op.action_type == "payment.refund" else "AUTHORIZED"
                transition(db, op, back, f"not_sent:{res.error_class}", "system:executor")
                ledger.append(db, op.tenant_id, "execution.not_sent_retry", {"operation_id": str(op.id),
                                                                             "error_class": res.error_class},
                              actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                raise Retry(0.5, f"request not sent: {res.error_class}")
            if res.outcome == Outcome.FAILED:
                att.status = "FAILED"
                transition(db, op, "FAILED", f"provider_rejected:{res.error_class}", "system:executor")
                op.failure_code = "PROVIDER_REJECTED"
                op.failure_detail = str(res.response)[:500]
                op.provider_ref = res.provider_ref
                budgets.release(db, op.id)
                ledger.append(db, op.tenant_id, "execution.failed", {"operation_id": str(op.id),
                                                                     "error_class": res.error_class,
                                                                     "response": res.response},
                              actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                self._resolve_recovery(db, op, ("UNKNOWN_OUTCOME",), "provider confirmed failure; reservation released")
                if op.workflow_id:
                    self.engine.enqueue(db, op, "saga_advance", dedupe=f"{op.workflow_id}:advance:{op.id}:{op.version}")
                return
            # UNKNOWN
            att.status = "UNKNOWN"
            transition(db, op, "OUTCOME_UNKNOWN", f"ambiguous:{res.error_class}", "system:executor")
            ledger.append(db, op.tenant_id, "operation.outcome_unknown", {"operation_id": str(op.id),
                                                                          "error_class": res.error_class},
                          actor_type="system", actor_id=self.worker_id, operation_id=op.id)
            bump_usage(db, op.tenant_id, "unknown_outcomes")
            if op.is_financial:
                self._recovery(db, op, "UNKNOWN_OUTCOME", f"{op.action_type}: provider outcome unknown ({res.error_class}); "
                               "reservation held, reconciling", "high", {"error_class": res.error_class})
            self.engine.enqueue(db, op, "reconcile", delay_s=self.s.reconcile_after_s)

    def _expected(self, op: Operation, cparams: dict[str, Any]) -> dict[str, Any]:
        if op.action_type == "payment.refund":
            return {"amount_minor": op.amount_minor, "payment_id": op.params["payment_id"], "currency": op.currency
                    or cparams.get("currency"), "as_op_id": str(op.id)}
        if op.action_type == "accounting.create_entry":
            return {"external_ref": op.provider_idempotency_key, "amount_minor": cparams["amount_minor"]}
        if op.action_type in ("crm.update_customer",):
            return {"customer_id": cparams["customer_id"], "dedupe_key": op.provider_idempotency_key}
        if op.action_type == "support.update_ticket":
            return {"ticket_id": cparams["ticket_id"], "dedupe_key": op.provider_idempotency_key, "status": cparams.get("status")}
        if op.action_type == "notification.send":
            return {"customer_id": cparams["customer_id"], "dedupe_key": op.provider_idempotency_key}
        return {**cparams}

    def _apply_verification(self, db: Session, op: Operation, verified: bool, observed: dict[str, Any],
                            mismatches: list[str]) -> None:
        if not verified:
            transition(db, op, "MANUAL_RECONCILIATION_REQUIRED", "receipt_verification_mismatch", "system:verifier")
            op.receipt = observed
            self._recovery(db, op, "VERIFICATION_MISMATCH", f"Provider receipt does not match operation: {mismatches}",
                           "critical", {"observed": observed, "mismatches": mismatches})
            self._incident(db, op, "verification_mismatch", "Provider receipt mismatch", "critical")
            return
        transition(db, op, "VERIFIED", "receipt_verified", "system:verifier")
        op.receipt = observed or op.receipt
        budgets.commit(db, op.id)
        transition(db, op, "COMMITTED", "reservation_committed", "system:verifier")
        ledger.append(db, op.tenant_id, "operation.verified_committed",
                      {"operation_id": str(op.id), "provider_ref": op.provider_ref, "receipt": observed},
                      actor_type="system", actor_id=self.worker_id, operation_id=op.id, workflow_id=op.workflow_id)
        db.add(OutboxEvent(tenant_id=op.tenant_id, topic="operation.committed", key=str(op.id),
                           payload={"operation_id": str(op.id), "action_type": op.action_type,
                                    "provider_ref": op.provider_ref, "amount_minor": op.amount_minor}))
        if op.is_financial and op.amount_minor:
            bump_usage(db, op.tenant_id, "verified_financial_minor", op.amount_minor)
        self._resolve_recovery(db, op, ("UNKNOWN_OUTCOME",), f"verified provider receipt {op.provider_ref}")
        if op.workflow_id:
            self.engine.enqueue(db, op, "saga_advance", dedupe=f"{op.workflow_id}:advance:{op.id}:{op.version}")

    # ------------------------------------------------------------------ pending verification
    def verify_pending(self, op_id: uuid.UUID) -> None:
        with session_scope() as db:
            op = db.get(Operation, op_id)
            if op.state != "EXECUTING" or not op.provider_ref:
                return
            tenant = db.get(Tenant, op.tenant_id)
            conn, _ = self.conns(tenant).for_action(op.action_type)
            expected = self._expected(op, {})
            ref = op.provider_ref
        v = conn.verify(op.action_type, ExecResult(Outcome.SUCCEEDED, provider_ref=ref), expected)
        if v.pending:
            raise Retry(0.5, "refund still pending at provider")
        with session_scope() as db:
            op = self._lock(db, op_id)
            if op.state != "EXECUTING":
                return
            if v.observed.get("status") == "failed":
                transition(db, op, "FAILED", "provider_failed_after_pending", "system:verifier")
                op.failure_code = "PROVIDER_FAILED_AFTER_PENDING"
                budgets.release(db, op.id)
                return
            self._apply_verification(db, op, v.verified, v.observed, v.mismatches)

    # ------------------------------------------------------------------ reconcile
    def reconcile(self, op_id: uuid.UUID) -> None:
        with session_scope() as db:
            op = db.get(Operation, op_id)
            if op.state != "OUTCOME_UNKNOWN":
                return
            tenant = db.get(Tenant, op.tenant_id)
            conn, _ = self.conns(tenant).for_action(op.action_type)
            first = db.execute(select(ExecutionAttempt).where(ExecutionAttempt.operation_id == op.id,
                                                              ExecutionAttempt.kind == "execute")
                               .order_by(ExecutionAttempt.attempt_no)).scalars().all()
            cparams = self._connector_params(db, op)
            rparams = {**cparams, "external_ref": op.provider_idempotency_key, "dedupe_key": op.provider_idempotency_key}
            n_rec = db.execute(select(func.count()).select_from(ExecutionAttempt).where(
                ExecutionAttempt.operation_id == op.id, ExecutionAttempt.kind == "reconcile")).scalar_one()
            rec_att = ExecutionAttempt(tenant_id=op.tenant_id, operation_id=op.id, attempt_no=n_rec + 1, kind="reconcile",
                                       connector=op.connector, provider_idempotency_key=op.provider_idempotency_key,
                                       status="STARTED", request={"lookup": "metadata.as_op_id"}, worker_id=self.worker_id)
            db.add(rec_att)
            db.flush()
            rec_id = rec_att.id
            tenant_slug = tenant.slug
        try:
            rr = conn.reconcile(op.action_type, operation_id=str(op_id), params=rparams)
        except ConnectorUnavailable:
            rr = None
        with session_scope() as db:
            op = self._lock(db, op_id)
            rec = db.get(ExecutionAttempt, rec_id)
            rec.finished_at = _now()
            if op.state != "OUTCOME_UNKNOWN":
                rec.status = "UNKNOWN"
                return
            if rr is None or not rr.authoritative:
                rec.status, rec.error_class = "FAILED", "lookup_unavailable"
                if n_rec + 1 >= self.s.max_step_attempts:
                    transition(db, op, "MANUAL_RECONCILIATION_REQUIRED", "provider_lookup_unavailable", "system:reconciler")
                    self._recovery(db, op, "MANUAL_RECONCILIATION", "Provider state could not be read; human must confirm",
                                   "critical")
                    return
                raise Retry(min(30.0, 0.5 * 2 ** n_rec), "provider lookup unavailable")
            rec.response = {"found": rr.found, "status": rr.status, "provider_ref": rr.provider_ref}
            ledger.append(db, op.tenant_id, "reconciliation.lookup",
                          {"operation_id": str(op.id), "found": rr.found, "status": rr.status, "provider_ref": rr.provider_ref},
                          actor_type="system", actor_id=self.worker_id, operation_id=op.id)
            if rr.found and rr.status == "duplicate_detected":
                rec.status = "SUCCEEDED"
                transition(db, op, "MANUAL_RECONCILIATION_REQUIRED", "duplicate_effect_detected", "system:reconciler")
                self._recovery(db, op, "DUPLICATE_EFFECT", "More than one provider record for one logical operation",
                               "critical", rr.observed)
                self._incident(db, op, "duplicate_effect", "Duplicate provider effect detected", "critical")
                return
            if rr.found and rr.status in ("succeeded", "booked", "applied", "sent", "resolved", "open", "pending", "deleted"):
                rec.status = "SUCCEEDED"
                op.provider_ref = rr.provider_ref
                if rr.status == "pending":
                    transition(db, op, "EXECUTING", "reconciled_pending", "system:reconciler")
                    self.engine.enqueue(db, op, "verify_pending", delay_s=0.5, dedupe=f"{op.id}:verify_pending:{_now().timestamp()}")
                    return
                if op.action_type == "payment.refund":
                    obs = rr.observed
                    ok = (obs.get("amount") == op.amount_minor and obs.get("payment") == op.params["payment_id"])
                    self._apply_verification(db, op, ok, obs, [] if ok else ["amount_or_payment"])
                else:
                    self._apply_verification(db, op, True, rr.observed or {"status": rr.status}, [])
                bump_usage(db, op.tenant_id, "reconciled_unknown")
                return
            if rr.found and rr.status in ("failed", "canceled"):
                rec.status = "SUCCEEDED"
                transition(db, op, "FAILED", "reconciled_failed", "system:reconciler")
                op.failure_code = "PROVIDER_FAILED"
                budgets.release(db, op.id)
                self._resolve_recovery(db, op, ("UNKNOWN_OUTCOME",), "provider reports failed; reservation released")
                return
            rec.status = "NOT_FOUND"
            # Authoritative negative lookup.
            first_started = min((a.started_at for a in first), default=_now())
            resends = len(first) - 1
            inside_window = _now() - first_started < timedelta(seconds=self.s.provider_idempotency_window_s)
            if inside_window and resends < MAX_RESENDS:
                n = len(first)
                att = ExecutionAttempt(tenant_id=op.tenant_id, operation_id=op.id, attempt_no=n + 1, kind="execute",
                                       connector=op.connector, provider_idempotency_key=op.provider_idempotency_key,
                                       status="STARTED", request=cparams, worker_id=self.worker_id)
                db.add(att)
                transition(db, op, "EXECUTING", "safe_resend_same_idempotency_key", "system:reconciler")
                ledger.append(db, op.tenant_id, "execution.safe_resend",
                              {"operation_id": str(op.id), "attempt": n + 1, "idempotency_key": op.provider_idempotency_key,
                               "basis": "authoritative negative lookup inside provider idempotency window"},
                              actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                att_id = att.id
            else:
                transition(db, op, "MANUAL_RECONCILIATION_REQUIRED",
                           "outside_idempotency_window" if not inside_window else "resend_limit", "system:reconciler")
                self._recovery(db, op, "MANUAL_RECONCILIATION",
                               "Outcome unknown and automatic re-send is not provably safe; human must reconcile",
                               "critical", {"inside_window": inside_window, "resends": resends})
                return
        self._call_and_record(op_id, att_id, tenant_slug, cparams)

    # ------------------------------------------------------------------ human reconciliation & compensation
    def manual_resolve(self, tenant_id: uuid.UUID, op_id: uuid.UUID, user: str, resolution: str,
                       provider_ref: str | None, note: str) -> dict[str, Any]:
        with session_scope() as db:
            op = db.execute(select(Operation).where(Operation.id == op_id, Operation.tenant_id == tenant_id)
                            .with_for_update()).scalar_one_or_none()
            if op is None:
                raise LookupError("operation not found")
            if op.state != "MANUAL_RECONCILIATION_REQUIRED":
                raise ValueError(f"operation is {op.state}, not awaiting manual reconciliation")
            tenant = db.get(Tenant, tenant_id)
        conn, _ = self.conns(tenant).for_action(op.action_type)
        if resolution == "confirmed_succeeded":
            if not provider_ref:
                raise ValueError("provider_ref required")
            v = conn.verify(op.action_type, ExecResult(Outcome.SUCCEEDED, provider_ref=provider_ref),
                            self._expected(op, {}))
            with session_scope() as db:
                op = self._lock(db, op_id)
                op.provider_ref = provider_ref
                if not v.verified:
                    raise ValueError(f"provider record does not verify: {v.mismatches}")
                self._apply_verification(db, op, True, v.observed, [])
                for r in db.execute(select(RecoveryItem).where(RecoveryItem.operation_id == op.id,
                                                               RecoveryItem.status != "RESOLVED")).scalars():
                    r.status, r.resolution, r.resolved_by, r.resolved_at = "RESOLVED", note, user, _now()
                ledger.append(db, op.tenant_id, "reconciliation.manual_confirmed", {"operation_id": str(op.id),
                                                                                    "provider_ref": provider_ref, "note": note},
                              actor_type="user", actor_id=user, operation_id=op.id)
                return {"state": op.state}
        if resolution == "confirmed_not_executed":
            rr = conn.reconcile(op.action_type, operation_id=str(op_id),
                                params={**op.params, "external_ref": op.provider_idempotency_key,
                                        "dedupe_key": op.provider_idempotency_key})
            if rr.found:
                raise ValueError("provider shows a record for this operation; cannot mark as not executed")
            with session_scope() as db:
                op = self._lock(db, op_id)
                transition(db, op, "FAILED", "manually_confirmed_not_executed", user)
                op.failure_code = "CONFIRMED_NOT_EXECUTED"
                budgets.release(db, op.id)
                for r in db.execute(select(RecoveryItem).where(RecoveryItem.operation_id == op.id,
                                                               RecoveryItem.status != "RESOLVED")).scalars():
                    r.status, r.resolution, r.resolved_by, r.resolved_at = "RESOLVED", note, user, _now()
                ledger.append(db, op.tenant_id, "reconciliation.manual_not_executed", {"operation_id": str(op.id),
                                                                                       "note": note},
                              actor_type="user", actor_id=user, operation_id=op.id)
                return {"state": op.state}
        raise ValueError("unknown resolution")

    def compensate(self, tenant_id: uuid.UUID, op_id: uuid.UUID, user: str, reason: str) -> dict[str, Any]:
        """Independently authorised compensation (caller must hold an approver/admin role)."""
        with session_scope() as db:
            op = db.execute(select(Operation).where(Operation.id == op_id, Operation.tenant_id == tenant_id)
                            .with_for_update()).scalar_one_or_none()
            if op is None:
                raise LookupError("operation not found")
            if op.state in ("OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED", "EXECUTING"):
                raise ValueError("COMPENSATION_REQUIRES_KNOWN_OUTCOME")
            if op.reversibility == "irreversible":
                raise ValueError("IRREVERSIBLE_NO_AUTOMATIC_COMPENSATION: money already moved cannot be 'rolled back'; "
                                 "open a new, separately authorised business intent if a corrective action is needed")
            if op.state not in ("COMMITTED", "COMPENSATION_FAILED"):
                raise ValueError(f"cannot compensate operation in state {op.state}")
            transition(db, op, "COMPENSATING", f"compensation_authorized:{reason}", user)
            tenant = db.get(Tenant, tenant_id)
            receipt = op.receipt or {}
            ledger.append(db, op.tenant_id, "compensation.started", {"operation_id": str(op.id), "reason": reason},
                          actor_type="user", actor_id=user, operation_id=op.id)
        conn, decl = self.conns(tenant).for_action(op.action_type)
        try:
            res = conn.compensate(op.action_type, receipt, idempotency_key=f"{op.provider_idempotency_key}:compensation")
        except NotImplementedError:
            res = ExecResult(Outcome.FAILED, error_class="no_compensation")
        with session_scope() as db:
            op = self._lock(db, op_id)
            if res.outcome == Outcome.SUCCEEDED:
                transition(db, op, "COMPENSATED", "compensation_succeeded", "system:compensator")
                ledger.append(db, op.tenant_id, "compensation.succeeded", {"operation_id": str(op.id),
                                                                          "compensation_ref": res.provider_ref},
                              actor_type="system", actor_id=self.worker_id, operation_id=op.id)
                return {"state": op.state, "compensation_ref": res.provider_ref}
            transition(db, op, "COMPENSATION_FAILED", f"compensation_failed:{res.error_class}", "system:compensator")
            self._recovery(db, op, "COMPENSATION_FAILED", f"Compensation failed ({res.error_class})", "high")
            ledger.append(db, op.tenant_id, "compensation.failed", {"operation_id": str(op.id), "error": res.error_class},
                          actor_type="system", actor_id=self.worker_id, operation_id=op.id)
            return {"state": op.state, "error": res.error_class}
