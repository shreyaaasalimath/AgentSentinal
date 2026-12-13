"""Canonical action protocol (v1).

Every consequential action an agent proposes is a typed ``ActionEnvelope``. AgentSentinel computes the canonical
payload digest itself; if the agent supplies one it must match. Identity fields supplied by the agent
(tenant_id / agent_id) are *assertions only* and must equal the authenticated identity.
"""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints

PROTOCOL_VERSION = "agentsentinel.action.v1"

Ident = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:\-]+$")]
FreeText = Annotated[str, StringConstraints(max_length=1000)]
Currency = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class DecisionOutcome(StrEnum):
    ALLOW = "ALLOW"
    DENY = "DENY"
    REQUIRE_APPROVAL = "REQUIRE_APPROVAL"
    HOLD = "HOLD"
    REQUIRE_RECONCILIATION = "REQUIRE_RECONCILIATION"


class Money(Strict):
    value_minor: StrictInt = Field(ge=0, le=10**12)  # integer minor units only: "100" and 100.0 are rejected
    currency: Currency


class Target(Strict):
    type: Ident
    id: Ident


class Preconditions(Strict):
    expected_payment_version: int | None = None
    expected_refundable_minor: int | None = None
    expected_ticket_status: str | None = None


# ---- typed parameters per action ------------------------------------------------------------
class RefundParams(Strict):
    payment_id: Ident
    order_id: Ident
    reason: Literal["damaged_item", "not_received", "duplicate_charge", "customer_request", "late_delivery", "other"]
    note: FreeText | None = None
    # Present only so that attempts to redirect funds are *denied with a reason* instead of silently dropped.
    destination_account: Ident | None = None


class UpdateDestinationParams(Strict):
    payment_id: Ident
    destination: Ident


class AccountingEntryParams(Strict):
    refund_operation_id: Ident
    memo: FreeText | None = None


class CrmUpdateParams(Strict):
    customer_id: Ident
    note: FreeText | None = None
    fields: dict[str, str | int | bool] = Field(default_factory=dict, max_length=20)


class TicketUpdateParams(Strict):
    ticket_id: Ident
    status: Literal["open", "pending", "resolved"] | None = None
    comment: FreeText | None = None
    related_operation_id: Ident | None = None


class NotificationParams(Strict):
    customer_id: Ident
    template: Literal["refund_issued", "refund_pending", "refund_failed", "general"]
    related_operation_id: Ident | None = None
    body: FreeText | None = None  # agent-supplied text; amounts/outcomes are rendered by the platform


class DeleteAccountParams(Strict):
    customer_id: Ident
    reason: FreeText | None = None


class CancelSubscriptionParams(Strict):
    subscription_id: Ident
    customer_id: Ident


class ReadParams(Strict):
    id: Ident


ACTION_PARAMS: dict[str, type[Strict]] = {
    "payment.refund": RefundParams,
    "payment.update_destination": UpdateDestinationParams,
    "accounting.create_entry": AccountingEntryParams,
    "crm.update_customer": CrmUpdateParams,
    "support.update_ticket": TicketUpdateParams,
    "notification.send": NotificationParams,
    "customer.delete_account": DeleteAccountParams,
    "subscription.cancel": CancelSubscriptionParams,
}

READ_ACTIONS = {"order.get", "customer.get", "payment.get", "ticket.get"}


class ActionEnvelope(Strict):
    protocol: Literal["agentsentinel.action.v1"] = PROTOCOL_VERSION
    tenant_id: Ident | None = None
    agent_id: Ident | None = None
    request_id: Annotated[str, StringConstraints(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:\-]+$")]
    intent_id: Ident | None = None
    workflow_id: Ident | None = None
    logical_operation_id: Ident | None = None
    action_type: Ident
    target: Target
    params: dict[str, Any]
    amount: Money | None = None
    preconditions: Preconditions | None = None
    policy_version: int | None = None
    state_version: int | None = None
    expires_at: datetime | None = None
    correlation_id: Ident | None = None
    payload_digest: Annotated[str, StringConstraints(max_length=80)] | None = None
    wait_ms: int = Field(default=5000, ge=0, le=30000)
    dry_run: bool = False


class DecisionResponse(BaseModel):
    protocol: str = PROTOCOL_VERSION
    decision_id: str | None
    outcome: DecisionOutcome
    operation_id: str | None = None
    operation_state: str | None = None
    logical_key: str | None = None
    payload_digest: str | None = None
    reason_codes: list[str] = Field(default_factory=list)
    explanations: list[str] = Field(default_factory=list)
    policies: list[dict[str, Any]] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    risk: dict[str, Any] = Field(default_factory=dict)
    simulation: dict[str, Any] | None = None
    approval_id: str | None = None
    receipt: dict[str, Any] | None = None
    next_actions: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    mode: str = "enforce"
    policy_version: int | None = None
    replayed: bool = False
    governed: bool = True


class IntentCreate(Strict):
    agent_id: Ident
    objective: Literal["refund_damaged_item", "refund_not_received", "refund_duplicate_charge",
                       "refund_customer_request", "refund_late_delivery", "account_closure", "subscription_change",
                       "customer_follow_up"]
    description: FreeText
    customer_ref: Ident | None = None
    order_ref: Ident | None = None
    ticket_ref: Ident | None = None
    max_amount: Money | None = None
    allowed_actions: list[Ident] = Field(default_factory=list, max_length=20)
    forbidden_actions: list[Ident] = Field(default_factory=list, max_length=20)
    max_operations: int = Field(default=1, ge=1, le=20)
    ttl_minutes: int = Field(default=240, ge=1, le=7 * 24 * 60)
    completion_conditions: list[Ident] = Field(default_factory=list)
    source_text: FreeText | None = None


def json_schemas() -> dict[str, Any]:
    out = {"ActionEnvelope": ActionEnvelope.model_json_schema(), "DecisionResponse": DecisionResponse.model_json_schema(),
           "IntentCreate": IntentCreate.model_json_schema()}
    for k, v in ACTION_PARAMS.items():
        out[f"params:{k}"] = v.model_json_schema()
    return out
