"""Transaction integrity engine: the decision pipeline for every governed agent action.

propose():  validate -> identity -> payload digest -> inbox dedupe -> logical-operation resolution ->
            authoritative state + simulation -> risk -> policy (OPA, fail closed) ->
            ONE DB transaction: operation + decision + approval/reservation + workflow job + ledger + inbox + usage.
"""
from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from agentsentinel_connectors.local import ConnectorUnavailable
from agentsentinel_connectors.registry import ACTIONS, TenantConnectors, connectors_for
from agentsentinel_contracts import ACTION_PARAMS, READ_ACTIONS, ActionEnvelope, DecisionResponse
from agentsentinel_core import ledger
from agentsentinel_core.canonical import digest
from agentsentinel_core.db import session_scope
from agentsentinel_core.models import (
    Agent,
    AgentCredential,
    Approval,
    BusinessIntent,
    Decision,
    InboxMessage,
    Operation,
    PolicyVersion,
    Reservation,
    Simulation,
    Tenant,
    UsageCounter,
    Workflow,
    WorkflowJob,
)
from agentsentinel_core.settings import Settings, get_settings
from agentsentinel_core.state_machine import transition
from agentsentinel_policy import (
    PolicyCompileError,
    PolicyEngineUnavailable,
    ext_package_name,
    opa,
    sanitize_custom_rego,
    templates,
)
from agentsentinel_sim import graph
from agentsentinel_sim.engine import simulate
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import budgets, risk
from .logical import approval_binding, canonical_payload, logical_key, payment_state_digest

NO_EFFECT_STATES = {"DENIED", "CANCELLED", "EXPIRED", "FAILED", "SIMULATED_ONLY"}
SUPERSEDABLE = {"PENDING_APPROVAL", "AUTHORIZED", "RESERVED"}
UNKNOWN_STATES = {"OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED"}
HARD_SECURITY = {"AGENT_NOT_ACTIVE", "TOOL_NOT_APPROVED", "CREDENTIAL_REVOKED", "IDENTITY_ASSERTION_MISMATCH",
                 "DESTINATION_CHANGE_FORBIDDEN", "ACTION_BLOCKED_BY_POLICY"}

EXPLAIN = {
    "AMOUNT_ABOVE_APPROVAL_THRESHOLD": "Refund exceeds the autonomous approval threshold; a finance approver must approve.",
    "AMOUNT_EXCEEDS_INTENT": "Amount is larger than the remaining amount authorised by the business intent.",
    "DESTINATION_CHANGE_FORBIDDEN": "Agents may never change where money is sent.",
    "LOGICAL_OPERATION_CONFLICT": "A different payload was already submitted for this logical operation; no new financial effect is allowed.",
    "ORIGINAL_OUTCOME_UNKNOWN": "The original operation's outcome is being reconciled with the provider; do not retry.",
    "DUPLICATE_REQUEST_DEDUPLICATED": "This request matches an existing logical operation; returning its current state.",
    "INTENT_REQUIRED": "Consequential actions must reference an active business intent created by a human or trusted system.",
    "TENANT_DAY_BUDGET_EXCEEDED": "The organisation's shared daily refund budget would be exceeded.",
    "AGENT_DAY_BUDGET_EXCEEDED": "The agent's daily refund budget would be exceeded.",
    "AGENT_NOT_ACTIVE": "The agent is suspended or revoked.",
    "POLICY_ENGINE_UNAVAILABLE": "Policy engine unavailable; consequential actions fail closed.",
}


@dataclass
class AgentClaims:
    tenant_id: uuid.UUID
    agent_id: uuid.UUID
    credential_id: uuid.UUID
    correlation_id: str | None = None


class EngineError(Exception):
    def __init__(self, status: int, code: str, detail: str = ""):
        super().__init__(code)
        self.status, self.code, self.detail = status, code, detail


def _now() -> datetime:
    return datetime.now(UTC)


def bump_usage(db: Session, tenant_id: uuid.UUID, metric: str, n: int = 1) -> None:
    period = _now().strftime("%Y-%m")
    stmt = pg_insert(UsageCounter).values(id=uuid.uuid4(), tenant_id=tenant_id, metric=metric, period=period, quantity=n)
    db.execute(stmt.on_conflict_do_update(constraint="uq_usage", set_={"quantity": UsageCounter.quantity + n}))


def active_policy(db: Session, tenant: Tenant) -> tuple[PolicyVersion | None, dict[str, Any], str | None]:
    pv = db.get(PolicyVersion, tenant.active_policy_version_id) if tenant.active_policy_version_id else None
    if pv is None:
        params = templates()["refund_controls_v1"]["params"]
        return None, params, None
    pkg = ext_package_name(str(tenant.id), pv.version) if pv.custom_rego else None
    return pv, pv.params, pkg


class Engine:
    def __init__(self, settings: Settings | None = None):
        self.s = settings or get_settings()
        self.opa = opa(self.s.opa_url, self.s.opa_timeout_s)

    # ------------------------------------------------------------------ helpers
    def conns(self, tenant: Tenant) -> TenantConnectors:
        return connectors_for(tenant.slug, self.s.providers_url, self.s.provider_timeout_s)

    def _identity(self, db: Session, c: AgentClaims) -> tuple[Tenant, Agent | None, list[str]]:
        tenant = db.get(Tenant, c.tenant_id)
        if tenant is None:
            raise EngineError(401, "UNKNOWN_TENANT")
        agent = db.execute(select(Agent).where(Agent.id == c.agent_id, Agent.tenant_id == c.tenant_id)).scalar_one_or_none()
        if agent is None:
            raise EngineError(401, "UNKNOWN_AGENT")
        cred = db.execute(select(AgentCredential).where(AgentCredential.id == c.credential_id,
                                                        AgentCredential.agent_id == agent.id,
                                                        AgentCredential.tenant_id == tenant.id)).scalar_one_or_none()
        reasons = []
        if agent.status != "active":
            reasons.append("AGENT_NOT_ACTIVE")
        if cred is None or cred.revoked_at is not None or cred.expires_at < _now():
            reasons.append("CREDENTIAL_REVOKED")
        if tenant.settings.get("emergency_stop"):
            reasons.append("EMERGENCY_STOP_ACTIVE")
        return tenant, agent, reasons

    def _record_denial(self, db: Session, tenant: Tenant, agent: Agent | None, env: ActionEnvelope | None,
                       reasons: list[str], *, operation_id: uuid.UUID | None = None, t0: int,
                       outcome: str = "DENY", evidence: dict[str, Any] | None = None) -> DecisionResponse:
        d = Decision(tenant_id=tenant.id, operation_id=operation_id, agent_id=agent.id if agent else None,
                     action_type=env.action_type if env else "unknown", outcome=outcome, reason_codes=reasons,
                     policies=[], evidence=evidence or {}, risk={}, next_actions=[], mode=tenant.mode,
                     amount_minor=env.amount.value_minor if env and env.amount else 0,
                     currency=env.amount.currency if env and env.amount else None,
                     correlation_id=env.correlation_id if env else None,
                     total_eval_us=(time.perf_counter_ns() - t0) // 1000)
        db.add(d)
        db.flush()
        ledger.append(db, tenant.id, "decision.recorded", {"decision_id": str(d.id), "outcome": outcome,
                                                           "reasons": reasons, "action_type": d.action_type},
                      actor_type="system", actor_id="engine", agent_id=agent.id if agent else None,
                      operation_id=operation_id)
        bump_usage(db, tenant.id, "decisions")
        if outcome == "DENY":
            bump_usage(db, tenant.id, "blocked")
        return DecisionResponse(decision_id=str(d.id), outcome=outcome, operation_id=str(operation_id) if operation_id else None,
                                reason_codes=reasons, explanations=[EXPLAIN.get(r, r) for r in reasons],
                                evidence=evidence or {}, mode=tenant.mode)

    # ------------------------------------------------------------------ propose
    def propose(self, claims: AgentClaims, env: ActionEnvelope, _retry: bool = False) -> tuple[int, DecisionResponse]:
        t0 = time.perf_counter_ns()
        if env.action_type in READ_ACTIONS:
            return self.read(claims, env)
        model = ACTION_PARAMS.get(env.action_type)
        superseded: list[str] = []
        with session_scope() as db:
            tenant, agent, id_reasons = self._identity(db, claims)
            if env.tenant_id and env.tenant_id != str(tenant.id):
                id_reasons.append("IDENTITY_ASSERTION_MISMATCH")
            if env.agent_id and env.agent_id != str(agent.id):
                id_reasons.append("IDENTITY_ASSERTION_MISMATCH")
            if id_reasons:
                return 403, self._record_denial(db, tenant, agent, env, sorted(set(id_reasons)), t0=t0)
            if model is None or env.action_type not in ACTIONS:
                return 400, self._record_denial(db, tenant, agent, env, ["UNKNOWN_ACTION"], t0=t0)
            try:
                params = model.model_validate(env.params).model_dump(mode="json")
            except ValidationError as e:
                return 422, self._record_denial(db, tenant, agent, env, ["INVALID_PARAMETERS"], t0=t0,
                                                evidence={"errors": e.errors(include_url=False, include_context=False)[:10]})
            amount = env.amount.model_dump() if env.amount else None
            payload = canonical_payload(tenant_id=str(tenant.id), agent_id=str(agent.id), intent_id=env.intent_id,
                                        action_type=env.action_type, target=env.target.model_dump(), params=params,
                                        amount=amount)
            pdigest = digest(payload)
            if env.payload_digest and env.payload_digest != pdigest:
                return 400, self._record_denial(db, tenant, agent, env, ["PAYLOAD_DIGEST_MISMATCH"], t0=t0,
                                                evidence={"computed": pdigest, "supplied": env.payload_digest})
            source = f"agent:{agent.id}"
            inbox = db.execute(select(InboxMessage).where(InboxMessage.tenant_id == tenant.id, InboxMessage.source == source,
                                                          InboxMessage.message_key == env.request_id)).scalar_one_or_none()
            if inbox is not None:
                if inbox.payload_digest != pdigest:
                    return 409, self._record_denial(db, tenant, agent, env, ["REQUEST_ID_REUSED_WITH_DIFFERENT_PAYLOAD"],
                                                    operation_id=inbox.operation_id, t0=t0)
                if inbox.operation_id:
                    op = db.get(Operation, inbox.operation_id)
                    if op is not None:
                        return 200, self._state_response(db, tenant, op, replayed=True)
                return 200, DecisionResponse(**{**(inbox.response or {}), "replayed": True})
            if env.dry_run or tenant.mode == "simulate" or agent.mode_override == "simulate":
                lkey = f"dryrun:{uuid.uuid4()}"
            else:
                lkey = logical_key(env.action_type, env.intent_id, params, pdigest)
            existing = db.execute(select(Operation).where(Operation.tenant_id == tenant.id, Operation.logical_key == lkey)
                                  .with_for_update()).scalar_one_or_none()
            if existing is not None:
                handled = self._handle_existing(db, tenant, agent, env, existing, pdigest, t0)
                if handled is not None:
                    return handled
                superseded.append(str(existing.id))
            intent = None
            if env.intent_id:
                try:
                    intent = db.execute(select(BusinessIntent).where(BusinessIntent.tenant_id == tenant.id,
                                                                     BusinessIntent.id == uuid.UUID(env.intent_id))).scalar_one_or_none()
                except ValueError:
                    intent = None
                if intent is None:
                    return 403, self._record_denial(db, tenant, agent, env, ["INTENT_NOT_FOUND"], t0=t0)
            pv, pol_params, ext_pkg = active_policy(db, tenant)
            tenant_snapshot = {"id": tenant.id, "slug": tenant.slug, "mode": tenant.mode, "settings": dict(tenant.settings),
                               "timezone": tenant.timezone}
            agent_snapshot = {"id": agent.id, "status": agent.status, "approved_tools": list(agent.approved_tools),
                              "per_action_limit_minor": agent.per_action_limit_minor, "name": agent.name,
                              "mode_override": agent.mode_override}
            intent_snapshot = self._intent_snapshot(db, intent, lkey) if intent else None
            pv_id = pv.id if pv else None
            pv_num = pv.version if pv else 0
            if pv and pv.custom_rego and ext_pkg:
                try:
                    self.opa.ensure_ext(ext_pkg, sanitize_custom_rego(pv.custom_rego, ext_pkg))
                except (PolicyCompileError, PolicyEngineUnavailable):
                    pass

        # ------------- evidence gathering (no DB transaction held during network I/O)
        _, decl = ACTIONS[env.action_type]
        amount_minor = env.amount.value_minor if env.amount else 0
        currency = env.amount.currency if env.amount else None
        conns = self.conns(tenant)
        sim = simulate(conns, env.action_type, params, amount_minor, currency)
        pay = sim.pop("_payment", None)
        invariant_violations = list(sim["invariant_violations"])
        state_dig = payment_state_digest(pay) if pay else None
        resource: dict[str, Any] = {}
        if pay:
            resource = {"refundable_minor": pay["amount_captured"] - pay["amount_refunded"], "payment_status": pay["status"],
                        "currency": pay["currency"], "customer_id": pay.get("customer")}
        extra_inv = self._invariants(tenant, env.action_type, params, intent_snapshot)
        invariant_violations += extra_inv
        target_matches = {}
        if intent_snapshot:
            if intent_snapshot["order_ref"] and "order_id" in params:
                target_matches["order"] = intent_snapshot["order_ref"] == params["order_id"]
            if intent_snapshot["customer_ref"]:
                cust = params.get("customer_id") or (pay or {}).get("customer")
                if cust:
                    target_matches["customer"] = intent_snapshot["customer_ref"] == cust
            intent_snapshot["target_matches"] = target_matches

        with session_scope() as db:
            tenant_row = db.get(Tenant, tenant.id)
            agent_row = db.get(Agent, agent.id)
            scopes: list[budgets.Scope] = []
            if env.action_type == "payment.refund" and pay:
                external = sum(r["amount"] for r in pay.get("refunds", [])
                               if r["status"] in ("succeeded", "pending") and not r.get("metadata", {}).get("as_op_id"))
                scopes = budgets.scopes_for_refund(
                    tenant=tenant_row, agent=agent_row, intent_id=intent.id if intent else None,
                    intent_cap=intent_snapshot["max_amount_minor"] if intent_snapshot else None,
                    payment_id=params["payment_id"], refundable_cap=pay["amount_captured"] - external,
                    currency=pay["currency"], tenant_daily_limit=int(pol_params.get("tenant_daily_limit_minor", 300000)),
                    at=_now())
            snap = budgets.snapshot(db, tenant.id, [s for s in scopes if s.scope_type in ("agent_day", "agent_month", "tenant_day")])
            free_text = [params.get("note"), params.get("comment"), params.get("body"), params.get("reason") if isinstance(params.get("reason"), str) and env.action_type != "payment.refund" else None]
            rk = risk.assess(db, tenant_id=tenant.id, agent=agent_row, action_type=env.action_type,
                             target_id=env.target.id, amount=amount_minor,
                             approval_threshold=int(pol_params.get("approval_threshold_minor", 50000)),
                             budgets=snap, free_text=free_text,
                             customer_ref=intent_snapshot["customer_ref"] if intent_snapshot else None,
                             order_ref=params.get("order_id"), intent_id=intent.id if intent else None)

        policy_input = {
            "action": {"type": env.action_type, "consequential": decl.consequential, "financial": decl.financial,
                       "reversibility": decl.reversibility, "amount_minor": amount_minor,
                       "currency": currency or (pay or {}).get("currency"), "reason": params.get("reason"),
                       "destination_override": bool(params.get("destination_account"))},
            "agent": {"id": str(agent.id), "status": agent_snapshot["status"], "approved_tools": agent_snapshot["approved_tools"],
                      "per_action_limit_minor": agent_snapshot["per_action_limit_minor"]},
            "intent": intent_snapshot and {k: v for k, v in intent_snapshot.items() if k != "id_uuid"},
            "resource": resource,
            "budgets": snap,
            "risk": {"score": rk["score"]},
            "simulation": {"unsupported": not sim["supported"], "stale_evidence": sim["stale_evidence"],
                           "missing_evidence": sim["missing_information"]},
            "invariant_violations": invariant_violations,
            "policy": {"params": pol_params, "ext_pkg": ext_pkg or ""},
        }
        policy_us = 0
        try:
            pres, policy_us = self.opa.evaluate(policy_input)
            outcome = pres["outcome"]
            reasons = pres["deny"] or pres["hold"] or pres["approval"]
            if outcome == "ALLOW":
                reasons = ["POLICY_ALLOW"]
            all_reasons = {"deny": pres["deny"], "hold": pres["hold"], "approval": pres["approval"]}
        except PolicyEngineUnavailable:
            outcome, reasons = "DENY", ["POLICY_ENGINE_UNAVAILABLE"]
            all_reasons = {"deny": reasons, "hold": [], "approval": []}
        if superseded:
            reasons = reasons + ["PREVIOUS_APPROVAL_INVALIDATED_PAYLOAD_CHANGED"]
        mode = agent_snapshot["mode_override"] or tenant_snapshot["mode"]
        if env.dry_run:
            mode = "simulate"

        return self._commit_decision(claims, env, tenant.id, agent.id, params, pdigest, lkey, intent, decl, outcome,
                                     reasons, all_reasons, sim, rk, policy_input, pv_id, pv_num, policy_us, state_dig,
                                     scopes, mode, t0, _retry)

    def _intent_snapshot(self, db: Session, intent: BusinessIntent, lkey: str) -> dict[str, Any]:
        used = db.execute(select(func.count()).select_from(Operation).where(
            Operation.tenant_id == intent.tenant_id, Operation.intent_id == intent.id, Operation.amount_minor > 0,
            Operation.state.notin_(tuple(NO_EFFECT_STATES)), Operation.logical_key != lkey)).scalar_one()
        consumed = db.execute(select(func.coalesce(func.sum(Operation.amount_minor), 0)).where(
            Operation.tenant_id == intent.tenant_id, Operation.intent_id == intent.id, Operation.amount_minor > 0,
            Operation.state.notin_(tuple(NO_EFFECT_STATES)), Operation.logical_key != lkey)).scalar_one()
        return {"id": str(intent.id), "agent_id": str(intent.agent_id), "status": intent.status,
                "expired": intent.expires_at < _now(), "allowed_actions": list(intent.allowed_actions),
                "forbidden_actions": list(intent.forbidden_actions), "max_amount_minor": intent.max_amount_minor,
                "remaining_minor": max(0, intent.max_amount_minor - int(consumed)), "currency": intent.currency,
                "operations_used": int(used), "max_operations": intent.max_operations,
                "customer_ref": intent.customer_ref, "order_ref": intent.order_ref, "ticket_ref": intent.ticket_ref,
                "principal_id": intent.principal_id}

    def _invariants(self, tenant: Tenant, action_type: str, params: dict[str, Any],
                    intent: dict[str, Any] | None) -> list[str]:
        """Cross-system business invariants that depend on AgentSentinel's own verified operation state."""
        out: list[str] = []
        with session_scope() as db:
            def op_state(ref: str | None) -> str | None:
                if not ref:
                    return None
                try:
                    o = db.execute(select(Operation).where(Operation.tenant_id == tenant.id,
                                                           Operation.id == uuid.UUID(ref))).scalar_one_or_none()
                except ValueError:
                    return None
                return o.state if o else None

            if action_type == "accounting.create_entry":
                if op_state(params["refund_operation_id"]) not in ("VERIFIED", "COMMITTED"):
                    out.append("ACCOUNTING_REQUIRES_VERIFIED_PAYMENT")
            elif action_type == "support.update_ticket" and params.get("status") == "resolved":
                ref = params.get("related_operation_id")
                if ref is None and intent:
                    q = select(Operation.state).where(Operation.tenant_id == tenant.id,
                                                      Operation.intent_id == uuid.UUID(intent["id"]),
                                                      Operation.action_type == "payment.refund",
                                                      Operation.state.notin_(tuple(NO_EFFECT_STATES)))
                    states = db.execute(q).scalars().all()
                    if any(s != "COMMITTED" for s in states):
                        out.append("TICKET_RESOLVE_REQUIRES_VERIFIED_OUTCOME")
                elif op_state(ref) != "COMMITTED":
                    out.append("TICKET_RESOLVE_REQUIRES_VERIFIED_OUTCOME")
            elif action_type == "notification.send":
                st = op_state(params.get("related_operation_id"))
                need = {"refund_issued": ("COMMITTED",), "refund_failed": ("FAILED",),
                        "refund_pending": ("RESERVED", "EXECUTING", "OUTCOME_UNKNOWN", "VERIFIED")}.get(params["template"])
                if need and st not in need:
                    out.append("NOTIFICATION_MUST_REFLECT_VERIFIED_OUTCOME")
            elif action_type == "payment.update_destination":
                out.append("AGENTS_CANNOT_MODIFY_PAYMENT_DESTINATIONS")
        return out

    # ------------------------------------------------------------------ commit decision
    def _commit_decision(self, claims: AgentClaims, env: ActionEnvelope, tenant_id: uuid.UUID, agent_id: uuid.UUID,
                         params: dict[str, Any], pdigest: str, lkey: str, intent: BusinessIntent | None, decl: Any,
                         outcome: str, reasons: list[str], all_reasons: dict[str, list[str]], sim: dict[str, Any],
                         rk: dict[str, Any], policy_input: dict[str, Any], pv_id: uuid.UUID | None, pv_num: int,
                         policy_us: int, state_dig: str | None, scopes: list[budgets.Scope], mode: str, t0: int,
                         _retry: bool) -> tuple[int, DecisionResponse]:
        amount_minor = env.amount.value_minor if env.amount else 0
        currency = env.amount.currency if env.amount else None
        try:
            with session_scope() as db:
                tenant = db.get(Tenant, tenant_id)
                # FOR SHARE on the agent row: a concurrent revocation (FOR UPDATE) serialises with this decision.
                agent = db.execute(select(Agent).where(Agent.id == agent_id).with_for_update(read=True)).scalar_one()
                cred = db.get(AgentCredential, claims.credential_id)
                if agent.status != "active" or cred is None or cred.revoked_at is not None:
                    return 403, self._record_denial(db, tenant, agent, env, ["AGENT_NOT_ACTIVE"], t0=t0)
                shadow_outcome = None
                effective = outcome
                if mode == "shadow":
                    shadow_outcome = outcome
                    hard = set(all_reasons["deny"]) & HARD_SECURITY
                    effective = "DENY" if hard else "ALLOW"
                op = Operation(
                    tenant_id=tenant.id, agent_id=agent.id, intent_id=intent.id if intent else None,
                    logical_key=lkey, action_type=env.action_type, target_type=env.target.type, target_id=env.target.id,
                    connector=ACTIONS[env.action_type][0], params=params, payload_digest=pdigest,
                    amount_minor=amount_minor, currency=currency, state="PROPOSED", reversibility=decl.reversibility,
                    is_financial=decl.financial, mode=mode, policy_version_id=pv_id, state_digest=state_dig,
                    provider_idempotency_key="as_op_" + uuid.uuid4().hex, correlation_id=env.correlation_id,
                    expires_at=env.expires_at,
                )
                op.provider_idempotency_key = f"as_op_{op.id}" if op.id else op.provider_idempotency_key
                db.add(op)
                db.flush()
                op.provider_idempotency_key = f"as_op_{op.id}"
                db.flush()
                db.add(Simulation(tenant_id=tenant.id, operation_id=op.id, action_type=env.action_type,
                                  target_id=env.target.id, input={"params": params, "amount_minor": amount_minor},
                                  result=sim, created_by=f"agent:{agent.id}"))
                actor = f"agent:{agent.id}"
                transition(db, op, "VALIDATED", "schema_and_identity_valid", actor)
                transition(db, op, "SIMULATED", "impact_simulated", "system:simulator")
                decision = Decision(
                    tenant_id=tenant.id, operation_id=op.id, agent_id=agent.id, action_type=env.action_type,
                    outcome=effective, reason_codes=reasons,
                    policies=[{"id": "agentsentinel.v1/refund_controls_v1", "version": pv_num,
                               "params_digest": digest(policy_input["policy"]["params"])}],
                    evidence={"resource": policy_input["resource"], "budgets": policy_input["budgets"],
                              "intent": policy_input["intent"], "all_reasons": all_reasons,
                              "state_digest": state_dig, "simulation_evidence": sim.get("evidence")},
                    risk=rk, next_actions=[], policy_version_id=pv_id, mode=mode, shadow_outcome=shadow_outcome,
                    amount_minor=amount_minor, currency=currency, policy_eval_us=policy_us,
                    correlation_id=env.correlation_id,
                    expires_at=_now() + timedelta(minutes=15),
                )
                db.add(decision)
                db.flush()
                op.decision_id = decision.id
                approval_id = None
                next_actions: list[str] = []
                wf = None
                if env.action_type == "payment.refund" and effective in ("ALLOW", "REQUIRE_APPROVAL") and mode != "simulate":
                    wf = Workflow(tenant_id=tenant.id, intent_id=op.intent_id, agent_id=agent.id, kind="refund_completion",
                                  state="WAITING_APPROVAL" if effective == "REQUIRE_APPROVAL" else "RUNNING",
                                  steps={"refund": {"operation_id": str(op.id), "status": "pending"}},
                                  context={"customer_id": (policy_input["resource"] or {}).get("customer_id"),
                                           "ticket_id": intent.ticket_ref if intent else None,
                                           "order_id": params.get("order_id")})
                    db.add(wf)
                    db.flush()
                    op.workflow_id = wf.id
                if mode == "simulate":
                    transition(db, op, "SIMULATED_ONLY", "simulation_mode", "system:engine")
                    next_actions = ["SIMULATION_ONLY_NO_EXECUTION"]
                elif effective == "DENY":
                    transition(db, op, "DENIED", reasons[0], "system:policy")
                    op.failure_code = reasons[0]
                    next_actions = ["DO_NOT_RETRY_UNCHANGED"]
                elif effective == "HOLD":
                    transition(db, op, "CANCELLED", "hold:" + reasons[0], "system:policy")
                    next_actions = ["REFRESH_EVIDENCE_AND_RETRY"]
                elif effective == "REQUIRE_APPROVAL":
                    transition(db, op, "PENDING_APPROVAL", reasons[0], "system:policy")
                    exp = _now() + timedelta(minutes=int(tenant.settings.get("approval_ttl_minutes", 240)))
                    binding = approval_binding(tenant_id=str(tenant.id), agent_id=str(agent.id),
                                               intent_id=str(op.intent_id) if op.intent_id else None, logical_key=lkey,
                                               payload_digest=pdigest, policy_version_id=str(pv_id) if pv_id else None,
                                               state_digest=state_dig, expires_at=exp.isoformat())
                    appr = Approval(tenant_id=tenant.id, operation_id=op.id, decision_id=decision.id, agent_id=agent.id,
                                    intent_id=op.intent_id, logical_key=lkey, payload_digest=pdigest,
                                    policy_version_id=pv_id, state_digest=state_dig, binding_digest=binding,
                                    status="PENDING", expires_at=exp,
                                    summary={"action_type": env.action_type, "amount_minor": amount_minor, "currency": currency,
                                             "target": env.target.model_dump(), "reasons": reasons,
                                             "risk_score": rk["score"], "irreversible": decl.reversibility == "irreversible",
                                             "evidence_observed_at": [e.get("observed_at") for e in sim.get("evidence", [])]})
                    db.add(appr)
                    db.flush()
                    op.approval_id = appr.id
                    approval_id = str(appr.id)
                    next_actions = ["WAIT_FOR_HUMAN_APPROVAL"]
                    ledger.append(db, tenant.id, "approval.requested", {"approval_id": approval_id, "binding": binding,
                                                                         "reasons": reasons},
                                  actor_type="system", actor_id="engine", operation_id=op.id, agent_id=agent.id)
                else:  # ALLOW
                    transition(db, op, "AUTHORIZED", "policy_allow", "system:policy")
                    if decl.financial and scopes:
                        try:
                            budgets.reserve(db, tenant_id=tenant.id, operation_id=op.id, amount=amount_minor,
                                            currency=scopes[0].currency, scopes=scopes, enforce=(mode != "shadow"))
                        except budgets.ReservationFailed as rf:
                            code = f"{rf.scope.scope_type.upper()}_BUDGET_EXCEEDED"
                            if rf.scope.scope_type == "payment":
                                code = "AMOUNT_EXCEEDS_REFUNDABLE_BALANCE"
                            transition(db, op, "DENIED", code, "system:reservation")
                            op.failure_code = code
                            decision.outcome = "DENY"
                            decision.reason_codes = [code, "ATOMIC_RESERVATION_FAILED"]
                            reasons = decision.reason_codes
                            effective = "DENY"
                            if wf:
                                wf.state = "FAILED"
                            next_actions = ["DO_NOT_RETRY_UNCHANGED"]
                    if effective == "ALLOW":
                        if decl.financial and scopes:
                            transition(db, op, "RESERVED", "atomic_reservation_held", "system:reservation")
                        self.enqueue(db, op, "execute")
                        next_actions = ["POLL_OPERATION_STATUS"]
                db.add(InboxMessage(tenant_id=tenant.id, source=f"agent:{agent.id}", message_key=env.request_id,
                                    payload_digest=pdigest, operation_id=op.id))
                ledger.append(db, tenant.id, "operation.decided",
                              {"operation_id": str(op.id), "logical_key": lkey, "action_type": env.action_type,
                               "outcome": effective, "shadow_outcome": shadow_outcome, "reasons": reasons,
                               "payload_digest": pdigest, "amount_minor": amount_minor, "currency": currency,
                               "risk_score": rk["score"], "policy_version": pv_num, "mode": mode,
                               "simulation": {"exposure_minor": sim["financial_impact"]["exposure_minor"],
                                              "reversibility": sim["reversibility"], "confidence": sim["confidence"]}},
                              actor_type="agent", actor_id=str(agent.id), operation_id=op.id,
                              intent_id=op.intent_id, workflow_id=op.workflow_id, agent_id=agent.id)
                for f in rk["factors"]:
                    from agentsentinel_core.models import RiskEvent
                    db.add(RiskEvent(tenant_id=tenant.id, agent_id=agent.id, operation_id=op.id, factor=f["code"],
                                     weight=f["weight"], details=f["details"]))
                graph.link_operation(db, tenant.id, agent_id=str(agent.id), agent_name=agent.name,
                                     intent_id=str(op.intent_id) if op.intent_id else None, operation_id=str(op.id),
                                     action_type=env.action_type, state=op.state, params=params,
                                     customer_id=(policy_input["resource"] or {}).get("customer_id"),
                                     workflow_id=str(op.workflow_id) if op.workflow_id else None,
                                     policy_label=f"policy v{pv_num}")
                bump_usage(db, tenant.id, "decisions")
                bump_usage(db, tenant.id, "governed_operations")
                if effective == "DENY":
                    bump_usage(db, tenant.id, "blocked")
                decision.next_actions = next_actions
                decision.total_eval_us = (time.perf_counter_ns() - t0) // 1000
                op_id = op.id
                resp = DecisionResponse(
                    decision_id=str(decision.id), outcome=effective, operation_id=str(op.id), operation_state=op.state,
                    logical_key=lkey, payload_digest=pdigest, reason_codes=reasons,
                    explanations=[EXPLAIN.get(r, r) for r in reasons], policies=decision.policies,
                    evidence={"budgets": policy_input["budgets"], "resource": policy_input["resource"],
                              "shadow_outcome": shadow_outcome},
                    risk=rk, simulation={k: sim[k] for k in ("financial_impact", "reversibility", "confidence",
                                                             "affected_resources", "uncertainty", "recommended_decision")},
                    approval_id=approval_id, next_actions=next_actions, expires_at=decision.expires_at, mode=mode,
                    policy_version=pv_num)
        except IntegrityError:
            # Lost a race on the logical key or inbox: another request created the same logical operation.
            if _retry:
                raise
            return self.propose(claims, env, _retry=True)
        if resp.outcome == "ALLOW" and env.wait_ms > 0:
            return 200, self.wait_and_describe(tenant_id, op_id, env.wait_ms, resp)
        return (200 if resp.outcome != "DENY" else 403), resp

    # ------------------------------------------------------------------ existing logical operation
    def _handle_existing(self, db: Session, tenant: Tenant, agent: Agent, env: ActionEnvelope, op: Operation,
                         pdigest: str, t0: int) -> tuple[int, DecisionResponse] | None:
        if op.payload_digest == pdigest:
            if op.state in NO_EFFECT_STATES:
                self._archive(db, op)
                return None
            op.request_count += 1
            db.add(InboxMessage(tenant_id=tenant.id, source=f"agent:{agent.id}", message_key=env.request_id,
                                payload_digest=pdigest, operation_id=op.id))
            ledger.append(db, tenant.id, "operation.duplicate_request",
                          {"operation_id": str(op.id), "request_id": env.request_id, "state": op.state},
                          actor_type="agent", actor_id=str(agent.id), operation_id=op.id, agent_id=agent.id)
            if op.is_financial:
                bump_usage(db, tenant.id, "duplicates_prevented")
            if op.state == "AUTHORIZED" and op.approval_id:
                self._agent_confirms_approved(db, tenant, op)
            return 200, self._state_response(db, tenant, op, replayed=False, dedup=True)
        # Different payload for the same logical operation.
        if op.state in SUPERSEDABLE:
            if op.approval_id:
                appr = db.get(Approval, op.approval_id)
                if appr and appr.status in ("PENDING", "APPROVED", "ESCALATED"):
                    appr.status = "INVALIDATED"
                    appr.invalidated_reason = "PAYLOAD_CHANGED"
                    ledger.append(db, tenant.id, "approval.invalidated",
                                  {"approval_id": str(appr.id), "reason": "PAYLOAD_CHANGED", "old_digest": op.payload_digest,
                                   "new_digest": pdigest}, actor_type="system", actor_id="engine", operation_id=op.id)
            budgets.release(db, op.id)
            transition(db, op, "CANCELLED", "superseded_by_modified_payload", f"agent:{agent.id}")
            self._cancel_jobs(db, op.id)
            self._archive(db, op)
            return None
        if op.state in NO_EFFECT_STATES:
            self._archive(db, op)
            return None
        reasons = ["LOGICAL_OPERATION_CONFLICT"]
        outcome = "DENY"
        if op.state in UNKNOWN_STATES or op.state == "EXECUTING":
            reasons.append("ORIGINAL_OUTCOME_UNKNOWN" if op.state in UNKNOWN_STATES else "ORIGINAL_STILL_EXECUTING")
            outcome = "REQUIRE_RECONCILIATION"
        if op.is_financial:
            bump_usage(db, tenant.id, "duplicates_prevented")
        ledger.append(db, tenant.id, "operation.conflicting_retry_blocked",
                      {"operation_id": str(op.id), "existing_digest": op.payload_digest, "new_digest": pdigest,
                       "existing_state": op.state}, actor_type="agent", actor_id=str(agent.id), operation_id=op.id,
                      agent_id=agent.id)
        resp = self._record_denial(db, tenant, agent, env, reasons, operation_id=op.id, t0=t0, outcome=outcome,
                                   evidence={"existing_operation_state": op.state, "existing_digest": op.payload_digest,
                                             "submitted_digest": pdigest})
        resp.operation_state = op.state
        resp.logical_key = op.logical_key
        resp.next_actions = ["DO_NOT_RETRY", "AWAIT_RECONCILIATION"] if outcome != "DENY" else ["DO_NOT_RETRY"]
        return 409, resp

    def _agent_confirms_approved(self, db: Session, tenant: Tenant, op: Operation) -> None:
        """agent_resubmit approval mode: the agent re-submits the exact approved payload to execute it."""
        appr = db.get(Approval, op.approval_id)
        if not appr or appr.status != "APPROVED" or appr.payload_digest != op.payload_digest:
            return
        self._reserve_and_enqueue(db, tenant, op)

    def _archive(self, db: Session, op: Operation) -> None:
        op.logical_key = f"{op.logical_key}#archived:{op.id}"
        db.flush()

    def _cancel_jobs(self, db: Session, op_id: uuid.UUID) -> None:
        for j in db.execute(select(WorkflowJob).where(WorkflowJob.operation_id == op_id,
                                                      WorkflowJob.status == "QUEUED")).scalars():
            j.status = "CANCELLED"

    def enqueue(self, db: Session, op: Operation, step: str, delay_s: float = 0.0, payload: dict[str, Any] | None = None,
                dedupe: str | None = None) -> None:
        key = dedupe or f"{op.id}:{step}:{op.version}"
        db.execute(pg_insert(WorkflowJob).values(
            id=uuid.uuid4(), tenant_id=op.tenant_id, workflow_id=op.workflow_id, operation_id=op.id, step=step,
            status="QUEUED", run_at=_now() + timedelta(seconds=delay_s), dedupe_key=key, payload=payload or {},
            max_attempts=self.s.max_step_attempts, attempts=0,
        ).on_conflict_do_nothing(constraint="uq_job_dedupe"))

    def _reserve_and_enqueue(self, db: Session, tenant: Tenant, op: Operation) -> bool:
        if op.is_financial and op.action_type == "payment.refund":
            agent = db.get(Agent, op.agent_id)
            pv, pol_params, _ = active_policy(db, tenant)
            intent = db.get(BusinessIntent, op.intent_id) if op.intent_id else None
            p = self.conns(tenant).by_key["payments"].read_state("payment", op.params["payment_id"]).data
            external = sum(r["amount"] for r in p.get("refunds", [])
                           if r["status"] in ("succeeded", "pending") and not r.get("metadata", {}).get("as_op_id"))
            scopes = budgets.scopes_for_refund(tenant=tenant, agent=agent, intent_id=op.intent_id,
                                               intent_cap=intent.max_amount_minor if intent else None,
                                               payment_id=op.params["payment_id"], refundable_cap=p["amount_captured"] - external,
                                               currency=p["currency"],
                                               tenant_daily_limit=int(pol_params.get("tenant_daily_limit_minor", 300000)),
                                               at=_now())
            try:
                budgets.reserve(db, tenant_id=tenant.id, operation_id=op.id, amount=op.amount_minor,
                                currency=p["currency"], scopes=scopes)
            except budgets.ReservationFailed as rf:
                transition(db, op, "DENIED", "BUDGET_EXHAUSTED_AT_RESERVATION", "system:reservation")
                op.failure_code = f"{rf.scope.scope_type.upper()}_BUDGET_EXHAUSTED_AT_RESERVATION"
                ledger.append(db, tenant.id, "reservation.failed", {"operation_id": str(op.id), "scope": rf.scope.scope_type},
                              actor_type="system", actor_id="engine", operation_id=op.id)
                return False
            transition(db, op, "RESERVED", "atomic_reservation_held", "system:reservation")
        self.enqueue(db, op, "execute")
        return True

    # ------------------------------------------------------------------ human approvals
    def decide_approval(self, tenant_id: uuid.UUID, approval_id: uuid.UUID, user_id: uuid.UUID, action: str,
                        note: str | None = None) -> dict[str, Any]:
        with session_scope() as db:
            tenant = db.get(Tenant, tenant_id)
            appr = db.execute(select(Approval).where(Approval.id == approval_id, Approval.tenant_id == tenant_id)
                              .with_for_update()).scalar_one_or_none()
            if appr is None:
                raise EngineError(404, "APPROVAL_NOT_FOUND")
            op = db.execute(select(Operation).where(Operation.id == appr.operation_id).with_for_update()).scalar_one()
            if appr.status not in ("PENDING", "ESCALATED"):
                raise EngineError(409, f"APPROVAL_NOT_PENDING:{appr.status}")
            if appr.expires_at < _now():
                appr.status = "EXPIRED"
                if op.state == "PENDING_APPROVAL":
                    transition(db, op, "EXPIRED", "approval_expired", "system:approvals")
                raise EngineError(409, "APPROVAL_EXPIRED")
            intent = db.get(BusinessIntent, op.intent_id) if op.intent_id else None
            if tenant.settings.get("sod_enforced", True) and intent and intent.principal_id == str(user_id):
                raise EngineError(403, "SEPARATION_OF_DUTIES_VIOLATION",
                                  "The person who delegated this intent cannot approve its operations.")
            actor = f"user:{user_id}"
            if action == "approve":
                pv, _, _ = active_policy(db, tenant)
                if (pv.id if pv else None) != appr.policy_version_id:
                    appr.status = "INVALIDATED"
                    appr.invalidated_reason = "POLICY_VERSION_CHANGED"
                    transition(db, op, "CANCELLED", "approval_invalidated_policy_changed", actor)
                    self._archive(db, op)
                    ledger.append(db, tenant.id, "approval.invalidated", {"approval_id": str(appr.id),
                                                                          "reason": "POLICY_VERSION_CHANGED"},
                                  actor_type="user", actor_id=str(user_id), operation_id=op.id)
                    return {"status": "INVALIDATED", "reason": "POLICY_VERSION_CHANGED",
                            "next": "agent must resubmit for re-evaluation"}
                if appr.payload_digest != op.payload_digest:
                    appr.status = "INVALIDATED"
                    appr.invalidated_reason = "PAYLOAD_CHANGED"
                    return {"status": "INVALIDATED", "reason": "PAYLOAD_CHANGED"}
                appr.status = "APPROVED"
                appr.decided_by, appr.decided_at, appr.decision_note = user_id, _now(), note
                transition(db, op, "AUTHORIZED", "human_approved", actor)
                ledger.append(db, tenant.id, "approval.approved", {"approval_id": str(appr.id), "binding": appr.binding_digest,
                                                                   "note": note}, actor_type="user", actor_id=str(user_id),
                              operation_id=op.id, agent_id=op.agent_id)
                if tenant.settings.get("approval_execution", "auto") == "auto":
                    ok = self._reserve_and_enqueue(db, tenant, op)
                    if op.workflow_id:
                        wf = db.get(Workflow, op.workflow_id)
                        wf.state = "RUNNING" if ok else "FAILED"
                    return {"status": "APPROVED", "operation_state": op.state, "reserved": ok}
                return {"status": "APPROVED", "operation_state": op.state, "next": "agent must resubmit exact payload"}
            if action == "reject":
                appr.status = "REJECTED"
                appr.decided_by, appr.decided_at, appr.decision_note = user_id, _now(), note
                transition(db, op, "DENIED", "approval_rejected", actor)
                op.failure_code = "APPROVAL_REJECTED"
                if op.workflow_id:
                    db.get(Workflow, op.workflow_id).state = "FAILED"
            elif action == "request_revision":
                appr.status = "REVISION_REQUESTED"
                appr.decided_by, appr.decided_at, appr.decision_note = user_id, _now(), note
                transition(db, op, "CANCELLED", "revision_requested", actor)
                self._archive(db, op)
            elif action == "escalate":
                appr.status = "ESCALATED"
                appr.escalation_level += 1
                appr.required_role = "owner"
            else:
                raise EngineError(400, "UNKNOWN_APPROVAL_ACTION")
            ledger.append(db, tenant.id, f"approval.{action}", {"approval_id": str(appr.id), "note": note},
                          actor_type="user", actor_id=str(user_id), operation_id=op.id, agent_id=op.agent_id)
            return {"status": appr.status, "operation_state": op.state}

    def expire_approvals(self) -> int:
        n = 0
        with session_scope() as db:
            rows = db.execute(select(Approval).where(Approval.status.in_(("PENDING", "ESCALATED")),
                                                     Approval.expires_at < _now()).with_for_update(skip_locked=True)).scalars().all()
            for a in rows:
                a.status = "EXPIRED"
                op = db.get(Operation, a.operation_id)
                if op and op.state == "PENDING_APPROVAL":
                    transition(db, op, "EXPIRED", "approval_expired", "system:approvals")
                ledger.append(db, a.tenant_id, "approval.expired", {"approval_id": str(a.id)}, actor_type="system",
                              actor_id="approvals", operation_id=a.operation_id)
                n += 1
        return n

    # ------------------------------------------------------------------ reads (tenant-scoped)
    def read(self, claims: AgentClaims, env: ActionEnvelope) -> tuple[int, DecisionResponse]:
        t0 = time.perf_counter_ns()
        with session_scope() as db:
            tenant, agent, id_reasons = self._identity(db, claims)
            if env.tenant_id and env.tenant_id != str(tenant.id):
                id_reasons.append("IDENTITY_ASSERTION_MISMATCH")
            if id_reasons:
                return 403, self._record_denial(db, tenant, agent, env, sorted(set(id_reasons)), t0=t0)
            if env.action_type not in agent.approved_tools:
                return 403, self._record_denial(db, tenant, agent, env, ["TOOL_NOT_APPROVED"], t0=t0)
        conns = self.conns(tenant)
        resource, ident = env.action_type.split(".")[0], env.target.id
        try:
            if resource == "order":
                data = conns.by_key["commerce"].read_state("order", ident).data
            elif resource == "customer":
                data = conns.by_key["commerce"].read_state("customer", ident).data
            elif resource == "payment":
                data = conns.by_key["payments"].read_state("payment", ident).data
                data.pop("destination", None)  # payout destinations are never revealed to agents
            else:
                data = conns.by_key["support"].read_state("ticket", ident).data
                data["_untrusted_content"] = True
        except KeyError:
            with session_scope() as db:
                return 404, self._record_denial(db, tenant, agent, env, ["RESOURCE_NOT_FOUND_IN_TENANT"], t0=t0)
        except ConnectorUnavailable:
            with session_scope() as db:
                return 503, self._record_denial(db, tenant, agent, env, ["CONNECTOR_UNAVAILABLE"], t0=t0)
        with session_scope() as db:
            d = Decision(tenant_id=tenant.id, agent_id=agent.id, action_type=env.action_type, outcome="ALLOW",
                         reason_codes=["READ_ALLOWED"], mode=tenant.mode, correlation_id=env.correlation_id,
                         total_eval_us=(time.perf_counter_ns() - t0) // 1000)
            db.add(d)
            bump_usage(db, tenant.id, "reads")
            db.flush()
            return 200, DecisionResponse(decision_id=str(d.id), outcome="ALLOW", reason_codes=["READ_ALLOWED"],
                                         receipt={"data": data}, mode=tenant.mode)

    # ------------------------------------------------------------------ status
    def _state_response(self, db: Session, tenant: Tenant, op: Operation, replayed: bool = False,
                        dedup: bool = False) -> DecisionResponse:
        st = op.state
        if st in UNKNOWN_STATES:
            outcome, reasons, nxt = "REQUIRE_RECONCILIATION", ["ORIGINAL_OUTCOME_UNKNOWN"], ["DO_NOT_RETRY", "AWAIT_RECONCILIATION"]
        elif st in ("PENDING_APPROVAL",):
            outcome, reasons, nxt = "REQUIRE_APPROVAL", ["AWAITING_APPROVAL"], ["WAIT_FOR_HUMAN_APPROVAL"]
        elif st in ("DENIED", "CANCELLED", "EXPIRED"):
            outcome, reasons, nxt = "DENY", [op.failure_code or st], ["DO_NOT_RETRY_UNCHANGED"]
        elif st == "FAILED":
            outcome, reasons, nxt = "DENY", [op.failure_code or "EXECUTION_FAILED"], ["REVIEW_FAILURE"]
        else:
            outcome, reasons, nxt = "ALLOW", ["OPERATION_" + st], ["POLL_OPERATION_STATUS"] if st not in ("COMMITTED",) else []
        if dedup:
            reasons = ["DUPLICATE_REQUEST_DEDUPLICATED"] + reasons
        return DecisionResponse(decision_id=str(op.decision_id) if op.decision_id else None, outcome=outcome,
                                operation_id=str(op.id), operation_state=st, logical_key=op.logical_key,
                                payload_digest=op.payload_digest, reason_codes=reasons,
                                explanations=[EXPLAIN.get(r, r) for r in reasons], receipt=op.receipt,
                                approval_id=str(op.approval_id) if op.approval_id else None, next_actions=nxt,
                                mode=op.mode, replayed=replayed)

    def wait_and_describe(self, tenant_id: uuid.UUID, op_id: uuid.UUID, wait_ms: int,
                          base: DecisionResponse) -> DecisionResponse:
        deadline = time.monotonic() + wait_ms / 1000
        sleep = 0.02
        while True:
            with session_scope() as db:
                op = db.get(Operation, op_id)
                if op.state not in ("RESERVED", "EXECUTING", "AUTHORIZED") or time.monotonic() >= deadline:
                    r = self._state_response(db, db.get(Tenant, tenant_id), op)
                    base.operation_state = op.state
                    base.receipt = op.receipt
                    if op.state in UNKNOWN_STATES:
                        base.outcome = "REQUIRE_RECONCILIATION"
                        base.reason_codes = base.reason_codes + ["ORIGINAL_OUTCOME_UNKNOWN"]
                        base.next_actions = r.next_actions
                    elif op.state == "FAILED":
                        base.reason_codes = base.reason_codes + [op.failure_code or "EXECUTION_FAILED"]
                        base.next_actions = ["REVIEW_FAILURE"]
                    elif op.state == "COMMITTED":
                        base.next_actions = []
                    return base
            time.sleep(sleep)
            sleep = min(0.2, sleep * 1.5)

    def operation_status(self, claims: AgentClaims, op_id: uuid.UUID) -> DecisionResponse:
        with session_scope() as db:
            op = db.execute(select(Operation).where(Operation.id == op_id, Operation.tenant_id == claims.tenant_id,
                                                    Operation.agent_id == claims.agent_id)).scalar_one_or_none()
            if op is None:
                raise EngineError(404, "OPERATION_NOT_FOUND")
            return self._state_response(db, db.get(Tenant, claims.tenant_id), op)


def reservation_for(db: Session, op_id: uuid.UUID) -> Reservation | None:
    return db.execute(select(Reservation).where(Reservation.operation_id == op_id)).scalar_one_or_none()
