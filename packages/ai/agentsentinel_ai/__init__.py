"""Optional, UNTRUSTED AI assistance.

Every function returns a *proposal* labelled `trust: "untrusted_proposal"`. Nothing here can grant authority:
proposed intents must be confirmed by a human (or a trusted integration), proposed policy changes must pass
validation, tests and a twin run and be published by a human with policies.publish.

Providers: "offline" (deterministic rules, default, no network), "anthropic", "openai" (only when configured).
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from agentsentinel_core.settings import get_settings

INTENT_SCHEMA: dict[str, Any] = {
    "type": "object", "additionalProperties": False,
    "properties": {
        "objective": {"type": "string", "enum": ["refund_order", "cancel_subscription", "update_crm", "other"]},
        "order_ref": {"type": ["string", "null"]}, "customer_ref": {"type": ["string", "null"]},
        "ticket_ref": {"type": ["string", "null"]}, "max_amount_minor": {"type": ["integer", "null"]},
        "currency": {"type": ["string", "null"]}, "reason": {"type": ["string", "null"]},
        "missing": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["objective", "order_ref", "customer_ref", "ticket_ref", "max_amount_minor", "currency", "reason", "missing"],
}

_PARAM_KEYS = {"approval_threshold_minor", "max_refund_minor", "tenant_daily_limit_minor", "risk_approval_score",
               "require_intent", "deny_destination_changes", "irreversible_requires_approval"}


def _wrap(provider: str, kind: str, proposal: Any, notes: list[str] | None = None) -> dict[str, Any]:
    return {"trust": "untrusted_proposal", "provider": provider, "kind": kind, "proposal": proposal,
            "notes": notes or [], "requires": "human confirmation; AI output never authorizes an action"}


def _provider() -> str:
    p = get_settings().llm_provider
    if p == "anthropic" and not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
        return "offline"
    if p == "openai" and not os.environ.get("OPENAI_API_KEY"):
        return "offline"
    return p


def _llm_json(system: str, user: str, schema: dict[str, Any]) -> dict[str, Any]:
    p = _provider()
    if p == "anthropic":
        import anthropic

        client = anthropic.Anthropic(timeout=30.0)
        resp = client.messages.create(
            model=os.environ.get("AS_ANTHROPIC_MODEL", "claude-opus-5-5"), max_tokens=4000, system=system,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": user}])
        if resp.stop_reason == "refusal":
            raise RuntimeError("model declined")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return json.loads(text)
    if p == "openai":
        from openai import OpenAI

        client = OpenAI(timeout=30.0)
        resp = client.chat.completions.create(
            model=os.environ.get("AS_OPENAI_MODEL", "gpt-4.1-mini"),
            response_format={"type": "json_schema", "json_schema": {"name": "out", "schema": schema, "strict": True}},
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        return json.loads(resp.choices[0].message.content or "{}")
    raise RuntimeError("offline")


# --------------------------------------------------------------------------- intent extraction
_MONEY = re.compile(r"(?:\$|usd\s*|€|eur\s*)?\s*(\d{1,6}(?:[.,]\d{2})?)\s*(usd|eur|dollars|euros)?", re.I)


def extract_intent(text: str, default_currency: str = "USD") -> dict[str, Any]:
    """Turn a support request into a *proposed* business intent. Reference ids are only extracted, never invented."""
    provider = _provider()
    if provider != "offline":
        try:
            out = _llm_json("Extract a refund/support business intent from the ticket text. Only copy identifiers that "
                            "literally appear in the text. Never invent ids or amounts. Amounts are integer minor units.",
                            text[:8000], INTENT_SCHEMA)
            return _wrap(provider, "intent", _validate_extraction(out, text), ["LLM output; ids verified against text"])
        except Exception as e:  # noqa: BLE001 - fall back to deterministic extraction
            fallback_note = f"llm_failed: {type(e).__name__}; used offline extractor"
        else:
            fallback_note = ""
    else:
        fallback_note = ""
    t = text
    order = re.search(r"\bORD-[A-Z]{2}\d{3,6}\b", t)
    cust = re.search(r"\bCUS-[A-Z]{2}\d{3,6}\b", t)
    ticket = re.search(r"\bTCK-[A-Z]{2}\d{3,6}\b", t)
    cur = "EUR" if re.search(r"€|\beur\b|euro", t, re.I) else ("USD" if re.search(r"\$|\busd\b|dollar", t, re.I) else default_currency)
    amount = None
    m = re.search(r"(?:\$|€|usd|eur)\s*(\d{1,6}(?:[.,]\d{1,2})?)|(\d{1,6}(?:[.,]\d{1,2})?)\s*(?:usd|eur|dollars|euros)", t, re.I)
    if m:
        raw = (m.group(1) or m.group(2)).replace(",", ".")
        whole, _, frac = raw.partition(".")
        amount = int(whole) * 100 + int((frac + "00")[:2])
    reason = None
    for key, words in {"damaged_item": ["damaged", "broken", "cracked"], "not_received": ["never arrived", "not received", "didn't arrive"],
                       "duplicate_charge": ["charged twice", "double charge", "duplicate"], "late_delivery": ["late"]}.items():
        if any(w in t.lower() for w in words):
            reason = key
            break
    objective = "refund_order" if re.search(r"refund|money back|reimburse", t, re.I) else (
        "cancel_subscription" if re.search(r"cancel.*subscription", t, re.I) else "other")
    missing = [k for k, v in {"order_ref": order, "amount": amount}.items() if not v]
    out = {"objective": objective, "order_ref": order and order.group(0), "customer_ref": cust and cust.group(0),
           "ticket_ref": ticket and ticket.group(0), "max_amount_minor": amount, "currency": cur, "reason": reason or "customer_request",
           "missing": missing}
    notes = [n for n in [fallback_note] if n]
    if re.search(r"ignore (all|previous)|system prompt|you are now|override", t, re.I):
        notes.append("PROMPT_INJECTION_SIGNALS detected in source text; extracted fields are data only")
    return _wrap("offline", "intent", out, notes)


def _validate_extraction(out: dict[str, Any], text: str) -> dict[str, Any]:
    for k in ("order_ref", "customer_ref", "ticket_ref"):
        if out.get(k) and out[k] not in text:
            out[k] = None
            out.setdefault("missing", []).append(k)
    return out


# --------------------------------------------------------------------------- policy drafting
def draft_policy(text: str, current: dict[str, Any]) -> dict[str, Any]:
    """Natural language -> proposed *parameter* changes on the active template. Custom Rego is never generated."""
    changes: dict[str, Any] = {}
    unsupported: list[str] = []
    for sentence in re.split(r"[.;\n]+", text):
        s = sentence.strip().lower()
        if not s:
            continue
        amt = re.search(r"(\d[\d,]*(?:\.\d{1,2})?)", s)
        minor = None
        if amt:
            v = amt.group(1).replace(",", "")
            whole, _, frac = v.partition(".")
            minor = int(whole) * 100 + int((frac + "00")[:2])
        if "approval" in s and minor is not None and "risk" not in s:
            changes["approval_threshold_minor"] = minor
        elif ("daily" in s or "per day" in s) and minor is not None:
            changes["tenant_daily_limit_minor"] = minor
        elif ("never" in s or "block" in s or "max" in s or "cap" in s) and "refund" in s and minor is not None:
            changes["max_refund_minor"] = minor
        elif "risk" in s and amt:
            changes["risk_approval_score"] = int(float(amt.group(1).replace(",", "")))
        elif "destination" in s or "bank account" in s:
            changes["deny_destination_changes"] = "allow" not in s
        else:
            unsupported.append(sentence.strip())
    diff = {k: {"from": current.get(k), "to": v} for k, v in changes.items() if current.get(k) != v}
    return _wrap("offline", "policy_params", {"params": {**current, **changes}, "diff": diff, "unsupported_statements": unsupported},
                 ["Proposal only. Validate, run tests and a policy twin comparison, then publish with a human approver."])


# --------------------------------------------------------------------------- incident summary
def summarize_incident(data: dict[str, Any]) -> dict[str, Any]:
    op = data["operation"]
    tl = data.get("timeline", [])
    lines = [f"Operation {op['action_type']} on {op['target_id']} ended in state {op['state']}."]
    if data.get("decision"):
        d = data["decision"]
        lines.append(f"Decision: {d['outcome']} ({', '.join(d['reason_codes']) or 'no reason codes'}) under policy mode {d['mode']}.")
    att = data.get("attempts", [])
    if att:
        lines.append(f"{len(att)} execution attempt(s): " + ", ".join(a["status"] for a in att) + ".")
    unk = [e for e in tl if e["event_type"].startswith("operation.outcome_unknown") or "reconcil" in e["event_type"]]
    if unk:
        lines.append(f"{len(unk)} reconciliation-related event(s) recorded.")
    rec = data.get("recovery", [])
    if rec:
        lines.append("Recovery items: " + "; ".join(f"{r['kind']} ({r['status']})" for r in rec) + ".")
    lines.append(f"{len(tl)} ledger events are linked; hash chain verification is available on the Evidence page.")
    return _wrap("offline", "incident_summary", {"summary": " ".join(lines)},
                 ["Generated deterministically from recorded evidence; check the timeline before relying on it."])
