"""Operation state machine. The only way to change ``Operation.state`` is :func:`transition`."""
from __future__ import annotations

from sqlalchemy import update
from sqlalchemy.orm import Session

from .models import Operation, OperationTransition

TERMINAL = {"COMMITTED", "FAILED", "DENIED", "CANCELLED", "EXPIRED", "COMPENSATED", "SIMULATED_ONLY"}

ALLOWED: dict[str, set[str]] = {
    "PROPOSED": {"VALIDATED", "DENIED", "FAILED"},
    "VALIDATED": {"SIMULATED", "DENIED", "FAILED"},
    "SIMULATED": {"AUTHORIZED", "PENDING_APPROVAL", "DENIED", "SIMULATED_ONLY", "FAILED", "CANCELLED"},
    "PENDING_APPROVAL": {"AUTHORIZED", "DENIED", "CANCELLED", "EXPIRED"},
    "AUTHORIZED": {"RESERVED", "EXECUTING", "DENIED", "CANCELLED", "EXPIRED", "PENDING_APPROVAL"},
    "RESERVED": {"EXECUTING", "CANCELLED", "EXPIRED", "PENDING_APPROVAL", "FAILED"},
    "EXECUTING": {"VERIFIED", "OUTCOME_UNKNOWN", "FAILED", "RESERVED", "AUTHORIZED", "MANUAL_RECONCILIATION_REQUIRED"},
    "OUTCOME_UNKNOWN": {"VERIFIED", "FAILED", "EXECUTING", "MANUAL_RECONCILIATION_REQUIRED"},
    "VERIFIED": {"COMMITTED"},
    "COMMITTED": {"COMPENSATING"},
    "COMPENSATING": {"COMPENSATED", "COMPENSATION_FAILED"},
    "COMPENSATION_FAILED": {"COMPENSATING", "MANUAL_RECONCILIATION_REQUIRED"},
    "MANUAL_RECONCILIATION_REQUIRED": {"VERIFIED", "FAILED"},
}


class InvalidTransition(RuntimeError):
    pass


class ConcurrentModification(RuntimeError):
    pass


def can_transition(src: str, dst: str) -> bool:
    return dst in ALLOWED.get(src, set())


def transition(db: Session, op: Operation, dst: str, reason: str, actor: str) -> Operation:
    """Validated, optimistic-concurrency state change. Journals every transition."""
    src = op.state
    if not can_transition(src, dst):
        raise InvalidTransition(f"{src} -> {dst} not allowed for operation {op.id}")
    res = db.execute(
        update(Operation)
        .where(Operation.id == op.id, Operation.version == op.version, Operation.state == src)
        .values(state=dst, version=Operation.version + 1)
        .execution_options(synchronize_session=False)
    )
    if res.rowcount != 1:
        raise ConcurrentModification(f"operation {op.id} changed concurrently (expected {src} v{op.version})")
    db.add(OperationTransition(tenant_id=op.tenant_id, operation_id=op.id, from_state=src, to_state=dst,
                               reason=reason, actor=actor))
    op.state = dst
    op.version += 1
    db.flush()
    return op
