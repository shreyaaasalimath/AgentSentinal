"""AgentSentinel relational model.

Conventions
* Every tenant-owned table has ``tenant_id``. Parents expose ``UNIQUE (tenant_id, id)`` and children reference
  them with composite foreign keys so a row can never point at another tenant's parent.
* Money: BIGINT minor units + 3-letter currency. No floats.
* Timestamps: timestamptz, UTC.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSONB, list[Any]: JSONB}


def pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def tenant_fk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), index=True, nullable=False)


def ts(**kw: Any) -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, **kw)


def opt_ts() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=True)


# --------------------------------------------------------------------------- tenancy / users
class Tenant(Base):
    __tablename__ = "tenants"
    id: Mapped[uuid.UUID] = pk()
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plan: Mapped[str] = mapped_column(String(32), default="developer", nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="enforce", nullable=False)
    default_currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC", nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    active_policy_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    retention_days: Mapped[int] = mapped_column(Integer, default=365, nullable=False)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (CheckConstraint("mode in ('enforce','shadow','simulate')", name="ck_tenant_mode"),)


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = pk()
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = ts()


ROLES = (
    "owner",
    "security_admin",
    "finance_approver",
    "developer",
    "incident_investigator",
    "auditor",
    "viewer",
)


class Membership(Base):
    __tablename__ = "memberships"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id"),
        CheckConstraint(f"role in {ROLES}", name="ck_membership_role"),
    )


class Invitation(Base):
    __tablename__ = "invitations"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    invited_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = opt_ts()
    created_at: Mapped[datetime] = ts()


class UserSession(Base):
    __tablename__ = "user_sessions"
    id: Mapped[uuid.UUID] = pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = opt_ts()
    created_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------- agents
class Agent(Base):
    __tablename__ = "agents"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    owner_service: Mapped[str | None] = mapped_column(String(200), nullable=True)
    environment: Mapped[str] = mapped_column(String(32), default="production", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_tools: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    resource_restrictions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    per_action_limit_minor: Mapped[int] = mapped_column(BigInteger, default=50_000, nullable=False)
    daily_limit_minor: Mapped[int] = mapped_column(BigInteger, default=300_000, nullable=False)
    monthly_limit_minor: Mapped[int] = mapped_column(BigInteger, default=3_000_000, nullable=False)
    parent_agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    delegation_depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    risk_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mode_override: Mapped[str | None] = mapped_column(String(16), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_agents_tenant_id"),
        UniqueConstraint("tenant_id", "name", name="uq_agents_tenant_name"),
        CheckConstraint("status in ('active','suspended','revoked')", name="ck_agent_status"),
        CheckConstraint("environment in ('production','staging','sandbox')", name="ck_agent_env"),
        CheckConstraint("per_action_limit_minor >= 0 and daily_limit_minor >= 0 and monthly_limit_minor >= 0"),
        CheckConstraint("delegation_depth between 0 and 3", name="ck_agent_delegation_depth"),
    )


class AgentCredential(Base):
    __tablename__ = "agent_credentials"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    secret_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = opt_ts()
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    last_used_at: Mapped[datetime | None] = opt_ts()
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "agent_id"], ["agents.tenant_id", "agents.id"], ondelete="CASCADE"),
    )


# --------------------------------------------------------------------------- intents & workflows
class BusinessIntent(Base):
    __tablename__ = "business_intents"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    principal_type: Mapped[str] = mapped_column(String(16), nullable=False)  # user | system
    principal_id: Mapped[str] = mapped_column(String(200), nullable=False)
    objective: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    customer_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    order_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ticket_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    max_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    allowed_actions: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    forbidden_actions: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    max_operations: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    required_approvals: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    policy_refs: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    completion_conditions: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    source_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = ts()
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_intents_tenant_id"),
        ForeignKeyConstraint(["tenant_id", "agent_id"], ["agents.tenant_id", "agents.id"]),
        CheckConstraint("max_amount_minor >= 0"),
        CheckConstraint("status in ('draft','active','completed','expired','cancelled')", name="ck_intent_status"),
        CheckConstraint("principal_type in ('user','system')", name="ck_intent_principal"),
    )


class Workflow(Base):
    __tablename__ = "workflows"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(32), default="RUNNING", nullable=False)
    steps: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    paused: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    completed_at: Mapped[datetime | None] = opt_ts()
    __table_args__ = (UniqueConstraint("tenant_id", "id", name="uq_workflows_tenant_id"),)


# --------------------------------------------------------------------------- operations
OP_STATES = (
    "PROPOSED", "VALIDATED", "SIMULATED", "PENDING_APPROVAL", "AUTHORIZED", "RESERVED", "EXECUTING",
    "OUTCOME_UNKNOWN", "VERIFIED", "COMMITTED", "FAILED", "DENIED", "CANCELLED", "EXPIRED", "COMPENSATING",
    "COMPENSATED", "COMPENSATION_FAILED", "MANUAL_RECONCILIATION_REQUIRED", "SIMULATED_ONLY",
)


class Operation(Base):
    """A logical business operation (e.g. one refund). Unique per tenant by ``logical_key``."""

    __tablename__ = "operations"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    parent_operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    logical_key: Mapped[str] = mapped_column(String(300), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    connector: Mapped[str] = mapped_column(String(64), nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(80), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    state: Mapped[str] = mapped_column(String(40), default="PROPOSED", nullable=False)
    reversibility: Mapped[str] = mapped_column(String(16), default="unknown", nullable=False)
    is_financial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="enforce", nullable=False)
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    decision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    approval_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    state_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    provider_idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    receipt: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    failure_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    request_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    expires_at: Mapped[datetime | None] = opt_ts()
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "logical_key", name="uq_operations_logical_key"),
        UniqueConstraint("tenant_id", "id", name="uq_operations_tenant_id"),
        UniqueConstraint("provider_idempotency_key", name="uq_operations_provider_idem"),
        ForeignKeyConstraint(["tenant_id", "agent_id"], ["agents.tenant_id", "agents.id"]),
        CheckConstraint(f"state in {OP_STATES}", name="ck_operation_state"),
        CheckConstraint("amount_minor >= 0", name="ck_operation_amount"),
        CheckConstraint("reversibility in ('reversible','compensatable','irreversible','unknown')"),
        Index("ix_operations_tenant_state", "tenant_id", "state"),
        Index("ix_operations_tenant_created", "tenant_id", "created_at"),
    )


class OperationTransition(Base):
    __tablename__ = "operation_transitions"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    from_state: Mapped[str | None] = mapped_column(String(40), nullable=True)
    to_state: Mapped[str] = mapped_column(String(40), nullable=False)
    reason: Mapped[str] = mapped_column(String(128), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "operation_id"], ["operations.tenant_id", "operations.id"], ondelete="CASCADE"),
    )


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_codes: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    policies: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    risk: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    simulation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    next_actions: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    shadow_outcome: Mapped[str | None] = mapped_column(String(32), nullable=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    policy_eval_us: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_eval_us: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    correlation_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expires_at: Mapped[datetime | None] = opt_ts()
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        CheckConstraint(
            "outcome in ('ALLOW','DENY','REQUIRE_APPROVAL','HOLD','REQUIRE_RECONCILIATION')", name="ck_decision_outcome"
        ),
        Index("ix_decisions_tenant_created", "tenant_id", "created_at"),
    )


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    decision_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    agent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    logical_key: Mapped[str] = mapped_column(String(300), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(80), nullable=False)
    policy_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    state_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    binding_digest: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    required_role: Mapped[str] = mapped_column(String(32), default="finance_approver", nullable=False)
    escalation_level: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    decided_at: Mapped[datetime | None] = opt_ts()
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    invalidated_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    used_at: Mapped[datetime | None] = opt_ts()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "operation_id"], ["operations.tenant_id", "operations.id"], ondelete="CASCADE"),
        CheckConstraint(
            "status in ('PENDING','APPROVED','REJECTED','REVISION_REQUESTED','EXPIRED','ESCALATED','INVALIDATED','USED')",
            name="ck_approval_status",
        ),
    )


# --------------------------------------------------------------------------- money: budgets & reservations
class BudgetCounter(Base):
    """Atomic exposure counter.

    scope_type: intent | agent_day | agent_month | tenant_day | payment (refundable balance) | intent_ops
    The CHECK constraints make over-commit impossible even if application code is wrong.
    """

    __tablename__ = "budget_counters"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_id: Mapped[str] = mapped_column(String(160), nullable=False)
    window_key: Mapped[str] = mapped_column(String(32), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    limit_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reserved_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    committed_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "scope_type", "scope_id", "window_key", "currency", name="uq_budget_scope"),
        CheckConstraint("reserved_minor >= 0", name="ck_budget_reserved_nonneg"),
        CheckConstraint("committed_minor >= 0", name="ck_budget_committed_nonneg"),
        CheckConstraint("reserved_minor + committed_minor <= limit_minor", name="ck_budget_within_limit"),
    )


class Reservation(Base):
    __tablename__ = "reservations"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, unique=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="HELD", nullable=False)
    counters: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "operation_id"], ["operations.tenant_id", "operations.id"], ondelete="CASCADE"),
        CheckConstraint("status in ('HELD','COMMITTED','RELEASED')", name="ck_reservation_status"),
        CheckConstraint("amount_minor > 0"),
    )


class ExecutionAttempt(Base):
    __tablename__ = "execution_attempts"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), default="execute", nullable=False)  # execute|reconcile|compensate
    connector: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="STARTED", nullable=False)
    error_class: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    started_at: Mapped[datetime] = ts()
    finished_at: Mapped[datetime | None] = opt_ts()
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    __table_args__ = (
        UniqueConstraint("operation_id", "kind", "attempt_no"),
        CheckConstraint("status in ('STARTED','SUCCEEDED','FAILED','UNKNOWN','NOT_FOUND')", name="ck_attempt_status"),
    )


# --------------------------------------------------------------------------- durable processing
class InboxMessage(Base):
    __tablename__ = "inbox_messages"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    source: Mapped[str] = mapped_column(String(128), nullable=False)
    message_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload_digest: Mapped[str] = mapped_column(String(80), nullable=False)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("tenant_id", "source", "message_key", name="uq_inbox"),)


class OutboxEvent(Base):
    __tablename__ = "outbox_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    topic: Mapped[str] = mapped_column(String(64), nullable=False)
    key: Mapped[str] = mapped_column(String(160), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = ts()
    available_at: Mapped[datetime] = ts()
    processed_at: Mapped[datetime | None] = opt_ts()
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    dead_lettered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        Index("ix_outbox_pending", "available_at", postgresql_where=text("processed_at IS NULL AND NOT dead_lettered")),
    )


class WorkflowJob(Base):
    __tablename__ = "workflow_jobs"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    step: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="QUEUED", nullable=False)
    run_at: Mapped[datetime] = ts()
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = opt_ts()
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=6, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "dedupe_key", name="uq_job_dedupe"),
        CheckConstraint("status in ('QUEUED','RUNNING','DONE','FAILED','DEAD','CANCELLED')", name="ck_job_status"),
        Index("ix_jobs_ready", "run_at", postgresql_where=text("status in ('QUEUED','RUNNING')")),
    )
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)


class RecoveryItem(Base):
    __tablename__ = "recovery_items"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="OPEN", nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    resolution: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = ts()
    resolved_at: Mapped[datetime | None] = opt_ts()
    __table_args__ = (CheckConstraint("status in ('OPEN','IN_PROGRESS','RESOLVED')", name="ck_recovery_status"),)


# --------------------------------------------------------------------------- evidence ledger
class LedgerHead(Base):
    __tablename__ = "ledger_heads"
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    last_seq: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    last_hash: Mapped[str] = mapped_column(String(80), nullable=False)


class LedgerEvent(Base):
    __tablename__ = "ledger_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    payload_digest: Mapped[str] = mapped_column(String(80), nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(80), nullable=False)
    hash: Mapped[str] = mapped_column(String(80), nullable=False)
    redacted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        UniqueConstraint("tenant_id", "seq", name="uq_ledger_seq"),
        Index("ix_ledger_tenant_type", "tenant_id", "event_type"),
    )


# --------------------------------------------------------------------------- policy
class PolicyVersion(Base):
    __tablename__ = "policy_versions"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="DRAFT", nullable=False)
    template: Mapped[str] = mapped_column(String(64), default="refund_controls_v1", nullable=False)
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    custom_rego: Mapped[str | None] = mapped_column(Text, nullable=True)
    digest: Mapped[str] = mapped_column(String(80), nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_version_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    validation: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    published_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    published_at: Mapped[datetime | None] = opt_ts()
    created_at: Mapped[datetime] = ts()
    __table_args__ = (
        UniqueConstraint("tenant_id", "version", name="uq_policy_version"),
        CheckConstraint("status in ('DRAFT','VALIDATED','PUBLISHED','ARCHIVED','REJECTED')", name="ck_policy_status"),
    )


class PolicyTestCase(Base):
    __tablename__ = "policy_test_cases"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    expected_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = ts()


class HistoricalDataset(Base):
    __tablename__ = "historical_datasets"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    digest: Mapped[str] = mapped_column(String(80), nullable=False)
    synthetic: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("tenant_id", "name", "version"),)


class HistoricalTransaction(Base):
    __tablename__ = "historical_transactions"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("historical_datasets.id", ondelete="CASCADE"), index=True, nullable=False
    )
    ref: Mapped[str] = mapped_column(String(64), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class TwinRun(Base):
    __tablename__ = "twin_runs"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    dataset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    baseline_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    candidate_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="COMPLETED", nullable=False)
    assumptions: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    reproducibility_digest: Mapped[str] = mapped_column(String(80), nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------- simulation & graph & risk
class Simulation(Base):
    __tablename__ = "simulations"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_id: Mapped[str] = mapped_column(String(128), nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = ts()


class GraphNode(Base):
    __tablename__ = "graph_nodes"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    node_type: Mapped[str] = mapped_column(String(32), nullable=False)
    external_key: Mapped[str] = mapped_column(String(160), nullable=False)
    label: Mapped[str] = mapped_column(String(200), nullable=False)
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "node_type", "external_key", name="uq_graph_node"),)


class GraphEdge(Base):
    __tablename__ = "graph_edges"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    src_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    dst_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("graph_nodes.id", ondelete="CASCADE"), index=True)
    relation: Mapped[str] = mapped_column(String(48), nullable=False)
    attrs: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    __table_args__ = (UniqueConstraint("tenant_id", "src_id", "dst_id", "relation", name="uq_graph_edge"),)


class RiskEvent(Base):
    __tablename__ = "risk_events"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    factor: Mapped[str] = mapped_column(String(64), nullable=False)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = ts()


# --------------------------------------------------------------------------- commercial
class UsageCounter(Base):
    __tablename__ = "usage_counters"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    period: Mapped[str] = mapped_column(String(7), nullable=False)  # YYYY-MM
    quantity: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    __table_args__ = (UniqueConstraint("tenant_id", "metric", "period", name="uq_usage"),)


class Subscription(Base):
    __tablename__ = "subscriptions"
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    plan: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    billing_provider: Mapped[str] = mapped_column(String(32), default="test_mode", nullable=False)
    external_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    current_period_start: Mapped[datetime] = ts()
    updated_at: Mapped[datetime] = ts(onupdate=utcnow)


class Invoice(Base):
    __tablename__ = "invoices"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="USD", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="draft", nullable=False)
    line_items: Mapped[list[Any]] = mapped_column(JSONB, default=list, nullable=False)
    test_mode: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("tenant_id", "period", name="uq_invoice_period"),)


class ConnectorConfig(Base):
    __tablename__ = "connector_configs"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    connector_key: Mapped[str] = mapped_column(String(64), nullable=False)
    implementation: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    config: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    secret_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = ts()
    __table_args__ = (UniqueConstraint("tenant_id", "connector_key", name="uq_connector_cfg"),)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="medium", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    agent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    ai_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = ts()
    resolved_at: Mapped[datetime | None] = opt_ts()


class AuditExport(Base):
    __tablename__ = "data_requests"
    id: Mapped[uuid.UUID] = pk()
    tenant_id: Mapped[uuid.UUID] = tenant_fk()
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # export | deletion
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    requested_by: Mapped[str] = mapped_column(String(128), nullable=False)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = ts()
