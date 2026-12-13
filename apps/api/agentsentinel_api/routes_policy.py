"""Policy lifecycle (draft → validate → test → twin → publish → rollback) and the policy digital twin."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from agentsentinel_ai import draft_policy
from agentsentinel_core import ledger
from agentsentinel_core.canonical import digest
from agentsentinel_core.models import (
    HistoricalDataset,
    HistoricalTransaction,
    PolicyTestCase,
    PolicyVersion,
    Tenant,
    TwinRun,
)
from agentsentinel_core.settings import get_settings
from agentsentinel_policy import (
    PolicyCompileError,
    PolicyEngineUnavailable,
    ext_package_name,
    opa,
    sanitize_custom_rego,
    templates,
)
from agentsentinel_sim.twin import run_twin
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .deps import Principal, get_db, require
from .serial import dump

router = APIRouter(prefix="/api")

PARAM_TYPES: dict[str, type | tuple[type, ...]] = {
    "approval_threshold_minor": int, "max_refund_minor": int, "irreversible_requires_approval": bool,
    "risk_approval_score": int, "require_intent": bool, "deny_destination_changes": bool,
    "require_approval_on_uncertainty": bool, "tenant_daily_limit_minor": int, "blocked_actions": list,
    "vip_approval_threshold_minor": int, "allowed_refund_reasons": list,
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _opa():
    s = get_settings()
    return opa(s.opa_url, s.opa_timeout_s)


def _validate_params(params: dict[str, Any]) -> list[str]:
    errs = []
    for k, v in params.items():
        t = PARAM_TYPES.get(k)
        if t is None:
            errs.append(f"unknown parameter {k}")
        elif t is int and (isinstance(v, bool) or not isinstance(v, int)):
            errs.append(f"{k} must be an integer (minor units)")
        elif not isinstance(v, t):
            errs.append(f"{k} must be {t.__name__}")
        elif t is int and v < -1:
            errs.append(f"{k} must be >= 0")
    if isinstance(params.get("max_refund_minor"), int) and isinstance(params.get("approval_threshold_minor"), int) \
            and params["approval_threshold_minor"] > params["max_refund_minor"]:
        errs.append("approval_threshold_minor above max_refund_minor makes approval unreachable (warning)")
    return errs


def _policy_bundle(tenant: Tenant, pv: PolicyVersion | None) -> dict[str, Any]:
    if pv is None:
        return {"version": 0, "params": templates()["refund_controls_v1"]["params"], "ext_pkg": "", "digest": "template"}
    pkg = ""
    if pv.custom_rego:
        pkg = ext_package_name(str(tenant.id), pv.version)
        _opa().ensure_ext(pkg, sanitize_custom_rego(pv.custom_rego, pkg))
    return {"version": pv.version, "params": pv.params, "ext_pkg": pkg, "digest": pv.digest}


def _get_pv(db: Session, p: Principal, pv_id: uuid.UUID) -> PolicyVersion:
    pv = db.execute(select(PolicyVersion).where(PolicyVersion.id == pv_id, PolicyVersion.tenant_id == p.tenant.id)).scalar_one_or_none()
    if pv is None:
        raise HTTPException(404, {"code": "POLICY_VERSION_NOT_FOUND"})
    return pv


@router.get("/policies")
def list_policies(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    rows = db.execute(select(PolicyVersion).where(PolicyVersion.tenant_id == p.tenant.id)
                      .order_by(PolicyVersion.version.desc())).scalars().all()
    return {"active_version_id": str(p.tenant.active_policy_version_id) if p.tenant.active_policy_version_id else None,
            "versions": [dump(r) for r in rows], "templates": templates(),
            "parameters": {k: (v.__name__ if isinstance(v, type) else str(v)) for k, v in PARAM_TYPES.items()}}


class DraftIn(Strict):
    name: str = Field(min_length=2, max_length=120)
    template: str = "refund_controls_v1"
    params: dict[str, Any] | None = None
    custom_rego: str | None = Field(default=None, max_length=20000)
    notes: str | None = None
    base_version_id: uuid.UUID | None = None
    source: str = Field(default="manual", pattern="^(manual|template|ai_draft)$")


@router.post("/policies")
def create_draft(body: DraftIn, p: Principal = Depends(require("policies.draft")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if not (p.can("policies.draft") or p.can("policies.write")):
        raise HTTPException(403)
    tpl = templates().get(body.template)
    if tpl is None:
        raise HTTPException(400, {"code": "UNKNOWN_TEMPLATE"})
    base = _get_pv(db, p, body.base_version_id) if body.base_version_id else None
    params = {**(base.params if base else tpl["params"]), **(body.params or {})}
    nextv = (db.execute(select(func.coalesce(func.max(PolicyVersion.version), 0)).where(
        PolicyVersion.tenant_id == p.tenant.id)).scalar_one()) + 1
    pv = PolicyVersion(tenant_id=p.tenant.id, version=nextv, name=body.name, status="DRAFT", template=body.template,
                       params=params, custom_rego=body.custom_rego or (base.custom_rego if base else None),
                       digest=digest({"template": body.template, "params": params, "rego": body.custom_rego or ""}),
                       source=body.source, notes=body.notes, parent_version_id=base.id if base else None,
                       validation={}, created_by=p.actor)
    db.add(pv)
    db.flush()
    ledger.append(db, p.tenant.id, "policy.drafted", {"version": nextv, "digest": pv.digest, "source": body.source},
                  actor_type="user", actor_id=str(p.user.id))
    return dump(pv)


class AiDraftIn(Strict):
    text: str = Field(min_length=5, max_length=4000)


@router.post("/policies/ai-draft")
def ai_draft(body: AiDraftIn, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    from agentsentinel_txn.engine import active_policy

    _, params, _ = active_policy(db, p.tenant)
    return draft_policy(body.text, params)


@router.post("/policies/{pv_id}/validate")
def validate(pv_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    pv = _get_pv(db, p, pv_id)
    errors = _validate_params(pv.params)
    fatal = [e for e in errors if "(warning)" not in e]
    rego_status = "none"
    if pv.custom_rego:
        pkg = ext_package_name(str(p.tenant.id), pv.version)
        try:
            _opa().validate_ext(pkg, sanitize_custom_rego(pv.custom_rego, pkg))
            rego_status = "compiled"
        except PolicyCompileError as e:
            fatal.append(f"rego: {e}")
            rego_status = "error"
        except PolicyEngineUnavailable as e:
            raise HTTPException(503, {"code": "POLICY_ENGINE_UNAVAILABLE"}) from e
    tests = _run_tests(db, p.tenant, pv)
    ok = not fatal and tests["failed"] == 0
    pv.validation = {"ok": ok, "errors": errors, "rego": rego_status, "tests": tests,
                     "validated_at": datetime.now(UTC).isoformat()}
    if pv.status == "DRAFT" and ok:
        pv.status = "VALIDATED"
    return dump(pv)


def _run_tests(db: Session, tenant: Tenant, pv: PolicyVersion) -> dict[str, Any]:
    cases = db.execute(select(PolicyTestCase).where(PolicyTestCase.tenant_id == tenant.id)).scalars().all()
    bundle = _policy_bundle(tenant, pv) if not pv.custom_rego else {"params": pv.params, "ext_pkg": ""}
    results = []
    for c in cases:
        inp = {**c.input, "policy": {"params": bundle["params"], "ext_pkg": bundle.get("ext_pkg", "")}}
        try:
            res, _ = _opa().evaluate(inp)
            results.append({"name": c.name, "expected": c.expected_outcome, "actual": res["outcome"],
                            "passed": res["outcome"] == c.expected_outcome, "reasons": res["deny"] + res["approval"]})
        except PolicyEngineUnavailable:
            results.append({"name": c.name, "expected": c.expected_outcome, "actual": "ERROR", "passed": False})
    return {"total": len(results), "passed": sum(r["passed"] for r in results),
            "failed": sum(not r["passed"] for r in results), "results": results}


class TestCaseIn(Strict):
    name: str
    input: dict[str, Any]
    expected_outcome: str = Field(pattern="^(ALLOW|DENY|REQUIRE_APPROVAL|HOLD)$")


@router.get("/policy-tests")
def list_tests(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    return [dump(c) for c in db.execute(select(PolicyTestCase).where(PolicyTestCase.tenant_id == p.tenant.id)).scalars()]


@router.post("/policy-tests")
def add_test(body: TestCaseIn, p: Principal = Depends(require("policies.draft")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    c = PolicyTestCase(tenant_id=p.tenant.id, name=body.name, input=body.input, expected_outcome=body.expected_outcome)
    db.add(c)
    db.flush()
    return dump(c)


class PublishIn(Strict):
    note: str = Field(min_length=3, max_length=500)
    require_twin: bool = True


@router.post("/policies/{pv_id}/publish")
def publish(pv_id: uuid.UUID, body: PublishIn, p: Principal = Depends(require("policies.publish")),
            db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    pv = _get_pv(db, p, pv_id)
    if not (pv.validation or {}).get("ok"):
        raise HTTPException(409, {"code": "POLICY_NOT_VALIDATED"})
    if pv.created_by == p.actor and (p.tenant.settings or {}).get("sod_enforced", True) and p.role != "owner":
        raise HTTPException(403, {"code": "SELF_PUBLISH_FORBIDDEN", "detail": "A different security admin must publish."})
    if body.require_twin and pv.status != "ARCHIVED":
        has_twin = db.execute(select(func.count()).select_from(TwinRun).where(
            TwinRun.tenant_id == p.tenant.id, TwinRun.candidate_version_id == pv.id, TwinRun.status == "completed")).scalar_one()
        if not has_twin:
            raise HTTPException(409, {"code": "TWIN_RUN_REQUIRED", "detail": "Run a policy twin comparison first, or publish with require_twin=false and a note."})
    return _activate(db, p, pv, "policy.published", body.note)


def _activate(db: Session, p: Principal, pv: PolicyVersion, event: str, note: str) -> dict[str, Any]:
    tenant = db.execute(select(Tenant).where(Tenant.id == p.tenant.id).with_for_update()).scalar_one()
    prev_id = tenant.active_policy_version_id
    if prev_id and prev_id != pv.id:
        prev = db.get(PolicyVersion, prev_id)
        if prev:
            prev.status = "ARCHIVED"
    if pv.custom_rego:
        pkg = ext_package_name(str(tenant.id), pv.version)
        try:
            _opa().ensure_ext(pkg, sanitize_custom_rego(pv.custom_rego, pkg))
        except (PolicyCompileError, PolicyEngineUnavailable) as e:
            raise HTTPException(409, {"code": "POLICY_LOAD_FAILED", "detail": str(e)}) from e
    pv.status, pv.published_by, pv.published_at = "PUBLISHED", p.actor, datetime.now(UTC)
    tenant.active_policy_version_id = pv.id
    ledger.append(db, tenant.id, event, {"version": pv.version, "digest": pv.digest, "previous_version_id": str(prev_id) if prev_id else None,
                                         "note": note}, actor_type="user", actor_id=str(p.user.id))
    return {"active": dump(pv), "previous_version_id": str(prev_id) if prev_id else None,
            "note": "Pending approvals bound to the previous policy version will be re-evaluated before execution."}


class RollbackIn(Strict):
    to_version_id: uuid.UUID
    note: str = Field(min_length=3, max_length=500)


@router.post("/policies/rollback")
def rollback(body: RollbackIn, p: Principal = Depends(require("policies.publish")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    pv = _get_pv(db, p, body.to_version_id)
    if pv.status not in ("ARCHIVED", "PUBLISHED"):
        raise HTTPException(409, {"code": "ROLLBACK_TARGET_NEVER_PUBLISHED"})
    return _activate(db, p, pv, "policy.rolled_back", body.note)


# --------------------------------------------------------------------------- twin
@router.get("/twin/datasets")
def datasets(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    return [dump(d) for d in db.execute(select(HistoricalDataset).where(HistoricalDataset.tenant_id == p.tenant.id)
                                        .order_by(HistoricalDataset.created_at.desc())).scalars()]


class TwinIn(Strict):
    dataset_id: uuid.UUID
    candidate_version_id: uuid.UUID
    baseline_version_id: uuid.UUID | None = None
    approval_grant_rate: float = Field(default=1.0, ge=0, le=1)
    minutes_per_approval: float = Field(default=4.0, ge=0, le=240)


@router.post("/twin/runs")
def twin_run(body: TwinIn, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    if not (p.can("twin.run") or p.can("policies.write")):
        raise HTTPException(403, {"code": "FORBIDDEN"})
    ds = db.execute(select(HistoricalDataset).where(HistoricalDataset.id == body.dataset_id,
                                                    HistoricalDataset.tenant_id == p.tenant.id)).scalar_one_or_none()
    if ds is None:
        raise HTTPException(404, {"code": "DATASET_NOT_FOUND"})
    cand = _get_pv(db, p, body.candidate_version_id)
    base_id = body.baseline_version_id or p.tenant.active_policy_version_id
    base = _get_pv(db, p, base_id) if base_id else None
    rows = [{"ref": r.ref, "occurred_at": r.occurred_at.isoformat(), "payload": r.payload}
            for r in db.execute(select(HistoricalTransaction).where(HistoricalTransaction.dataset_id == ds.id,
                                                                    HistoricalTransaction.tenant_id == p.tenant.id)).scalars()]
    assumptions = {"approval_grant_rate": body.approval_grant_rate, "minutes_per_approval": body.minutes_per_approval}
    try:
        result = run_twin(_opa(), rows, _policy_bundle(p.tenant, base), _policy_bundle(p.tenant, cand), assumptions, ds.digest)
    except PolicyEngineUnavailable as e:
        raise HTTPException(503, {"code": "POLICY_ENGINE_UNAVAILABLE"}) from e
    result["dataset"] = {"id": str(ds.id), "name": ds.name, "rows": ds.row_count, "synthetic": ds.synthetic, "digest": ds.digest}
    run = TwinRun(tenant_id=p.tenant.id, dataset_id=ds.id, baseline_version_id=base.id if base else None,
                  candidate_version_id=cand.id, status="completed", assumptions={k: str(v) for k, v in assumptions.items()},
                  result=_floats_to_str(result), reproducibility_digest=result["reproducibility_digest"], created_by=p.actor)
    db.add(run)
    db.flush()
    ledger.append(db, p.tenant.id, "twin.completed", {"run_id": str(run.id), "candidate_version": cand.version,
                                                      "baseline_version": base.version if base else 0,
                                                      "changed": result["comparison"]["changed_decisions"],
                                                      "reproducibility_digest": result["reproducibility_digest"]},
                  actor_type="user", actor_id=str(p.user.id))
    return {"id": str(run.id), **result}


def _floats_to_str(o: Any) -> Any:
    """JSONB is fine with floats; ledger payloads are not. Keep run results as-is except NaN safety."""
    return o


@router.get("/twin/runs")
def twin_runs(p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> list[dict[str, Any]]:
    rows = db.execute(select(TwinRun).where(TwinRun.tenant_id == p.tenant.id).order_by(TwinRun.created_at.desc()).limit(50)).scalars()
    return [{**dump(r), "result": {"comparison": {k: v for k, v in r.result.get("comparison", {}).items() if k != "examples"}}}
            for r in rows]


@router.get("/twin/runs/{run_id}")
def twin_get(run_id: uuid.UUID, p: Principal = Depends(require("read")), db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    r = db.execute(select(TwinRun).where(TwinRun.id == run_id, TwinRun.tenant_id == p.tenant.id)).scalar_one_or_none()
    if r is None:
        raise HTTPException(404)
    return {**dump(r)}
