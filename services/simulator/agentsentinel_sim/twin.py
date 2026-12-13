"""Policy digital twin: replay a historical (synthetic) dataset against a baseline and a candidate policy.

Pure computation. It never calls a provider connector and never writes operational state, so a twin run cannot
cause an external side effect. Results are deterministic for (dataset digest, policy digests, assumptions).

Method
1. Build one OPA input per historical row (same input shape the live engine uses).
2. Evaluate all rows for each policy with OPA batch (budgets omitted).
3. Walk rows chronologically and apply cumulative budget accounting in Python using exactly the rule the Rego core
   uses (used + amount > limit). Rows the policy would allow or send to approval consume budget
   (assumption: approval_grant_rate of approvals are granted).
Limitation: custom tenant Rego that reads `input.budgets` is evaluated with empty budgets in step 2.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from datetime import UTC, datetime
from typing import Any

from agentsentinel_core.canonical import digest

TWIN_ENGINE_VERSION = "twin-1.0"


def row_input(row: dict[str, Any], params: dict[str, Any], ext_pkg: str) -> dict[str, Any]:
    p = row["payload"]
    return {
        "action": {"type": "payment.refund", "consequential": True, "financial": True, "reversibility": "irreversible",
                   "amount_minor": p["amount_minor"], "currency": p["currency"], "reason": p.get("reason", "other"),
                   "destination_override": bool(p.get("destination_override"))},
        "agent": {"id": p["agent_ref"], "status": "active", "approved_tools": ["payment.refund"],
                  "per_action_limit_minor": p.get("agent_per_action_limit_minor", 10**12)},
        "intent": {"status": "active", "expired": False, "agent_id": p["agent_ref"], "allowed_actions": ["payment.refund"],
                   "forbidden_actions": [], "operations_used": 0, "max_operations": 1,
                   "remaining_minor": p.get("intent_max_minor", p["amount_minor"]), "currency": p["currency"],
                   "target_matches": {}},
        "resource": {"refundable_minor": p["refundable_minor"], "payment_status": p.get("payment_status", "captured"),
                     "currency": p["currency"]},
        "budgets": {},
        "risk": {"score": p.get("risk_score", 0)},
        "simulation": {"unsupported": False, "stale_evidence": False, "missing_evidence": []},
        "invariant_violations": [],
        "policy": {"params": params, "ext_pkg": ext_pkg},
    }


def _apply_budgets(rows: list[dict[str, Any]], decisions: list[dict[str, Any]], params: dict[str, Any],
                   grant_rate: float) -> list[dict[str, Any]]:
    tenant_day: dict[str, int] = defaultdict(int)
    agent_day: dict[tuple[str, str], int] = defaultdict(int)
    tlimit = int(params.get("tenant_daily_limit_minor", 300000))
    out = []
    for row, d in zip(rows, decisions, strict=True):
        p = row["payload"]
        day = row["occurred_at"][:10]
        amt = p["amount_minor"]
        alimit = int(p.get("agent_daily_limit_minor", 10**12))
        outcome, reasons = d["outcome"], list(d["deny"]) if d["outcome"] == "DENY" else list(d.get("approval", [])) + list(d.get("hold", []))
        if outcome in ("ALLOW", "REQUIRE_APPROVAL"):
            over = []
            if tenant_day[day] + amt > tlimit:
                over.append("TENANT_DAY_BUDGET_EXCEEDED")
            if agent_day[(p["agent_ref"], day)] + amt > alimit:
                over.append("AGENT_DAY_BUDGET_EXCEEDED")
            if over:
                outcome, reasons = "DENY", over
            else:
                # deterministic grant: hash of ref decides whether an approval was granted (grant_rate assumption)
                granted = outcome == "ALLOW" or (int(hashlib.sha256(row["ref"].encode()).hexdigest()[:8], 16) / 0xFFFFFFFF) < grant_rate
                if granted:
                    tenant_day[day] += amt
                    agent_day[(p["agent_ref"], day)] += amt
        out.append({"ref": row["ref"], "outcome": outcome, "reasons": sorted(reasons)})
    return out


def _metrics(rows: list[dict[str, Any]], res: list[dict[str, Any]], minutes_per_approval: float) -> dict[str, Any]:
    c = Counter(r["outcome"] for r in res)
    amt = Counter()
    fraud_allowed = fraud_blocked = legit_blocked = legit_total = fraud_total = 0
    fraud_loss = 0
    reasons = Counter()
    for row, r in zip(rows, res, strict=True):
        p = row["payload"]
        amt[r["outcome"]] += p["amount_minor"]
        for x in r["reasons"]:
            reasons[x] += 1
        bad = p.get("label") in ("abuse", "fraud", "duplicate", "over_refund")
        if bad:
            fraud_total += 1
            if r["outcome"] == "ALLOW":
                fraud_allowed += 1
                fraud_loss += p["amount_minor"]
            elif r["outcome"] == "DENY":
                fraud_blocked += 1
        else:
            legit_total += 1
            if r["outcome"] == "DENY":
                legit_blocked += 1
    return {
        "rows": len(rows), "outcomes": dict(c), "amount_by_outcome_minor": dict(amt),
        "approval_queue_items": c.get("REQUIRE_APPROVAL", 0),
        "approval_workload_hours": round(c.get("REQUIRE_APPROVAL", 0) * minutes_per_approval / 60, 1),
        "labelled_bad_rows": fraud_total, "labelled_bad_allowed_without_review": fraud_allowed,
        "labelled_bad_blocked": fraud_blocked, "labelled_bad_exposure_allowed_minor": fraud_loss,
        "legitimate_rows": legit_total, "legitimate_blocked": legit_blocked,
        "false_positive_rate": round(legit_blocked / legit_total, 4) if legit_total else None,
        "top_reasons": reasons.most_common(10),
    }


def run_twin(opa_client: Any, rows: list[dict[str, Any]], baseline: dict[str, Any], candidate: dict[str, Any],
             assumptions: dict[str, Any], dataset_digest: str) -> dict[str, Any]:
    rows = sorted(rows, key=lambda r: (r["occurred_at"], r["ref"]))
    grant = float(assumptions.get("approval_grant_rate", 1.0))
    mpa = float(assumptions.get("minutes_per_approval", 4.0))
    out: dict[str, Any] = {}
    per: dict[str, list[dict[str, Any]]] = {}
    for name, pol in (("baseline", baseline), ("candidate", candidate)):
        inputs = [row_input(r, pol["params"], pol.get("ext_pkg", "")) for r in rows]
        decisions = opa_client.batch(inputs)
        per[name] = _apply_budgets(rows, decisions, pol["params"], grant)
        out[name] = {"policy": {"version": pol.get("version"), "digest": pol.get("digest")}, "metrics": _metrics(rows, per[name], mpa)}
    changed = [{"ref": b["ref"], "from": b["outcome"], "to": c["outcome"], "reasons": c["reasons"],
                "amount_minor": r["payload"]["amount_minor"], "label": r["payload"].get("label")}
               for r, b, c in zip(rows, per["baseline"], per["candidate"], strict=True) if b["outcome"] != c["outcome"]]
    transitions = Counter(f"{x['from']}->{x['to']}" for x in changed)
    bm, cm = out["baseline"]["metrics"], out["candidate"]["metrics"]
    out["comparison"] = {
        "changed_decisions": len(changed), "transitions": dict(transitions), "examples": changed[:50],
        "delta": {
            "allowed": cm["outcomes"].get("ALLOW", 0) - bm["outcomes"].get("ALLOW", 0),
            "denied": cm["outcomes"].get("DENY", 0) - bm["outcomes"].get("DENY", 0),
            "approval_queue_items": cm["approval_queue_items"] - bm["approval_queue_items"],
            "approval_workload_hours": round(cm["approval_workload_hours"] - bm["approval_workload_hours"], 1),
            "labelled_bad_exposure_allowed_minor": cm["labelled_bad_exposure_allowed_minor"] - bm["labelled_bad_exposure_allowed_minor"],
            "legitimate_blocked": cm["legitimate_blocked"] - bm["legitimate_blocked"],
        },
        "interpretation": ("Figures describe how the candidate policy would have decided the same synthetic historical "
                           "requests. They are estimates under the listed assumptions, not realised savings."),
    }
    out["assumptions"] = {"approval_grant_rate": grant, "minutes_per_approval": mpa,
                          "budget_model": "tenant_day and agent_day cumulative; approvals consume budget when granted",
                          "custom_rego_budget_inputs": "evaluated with empty budgets"}
    out["reproducibility_digest"] = digest({"dataset": dataset_digest, "baseline": baseline.get("digest"),
                                           "candidate": candidate.get("digest"), "assumptions": {k: str(v) for k, v in out["assumptions"].items()},
                                           "engine": TWIN_ENGINE_VERSION})
    out["engine_version"] = TWIN_ENGINE_VERSION
    out["generated_at"] = datetime.now(UTC).replace(microsecond=0).isoformat()
    return out
