"""LOCAL SIMULATED enterprise systems for Acme Commerce and Lumen Travel (synthetic).

One process exposes six independent "systems" under path prefixes, each authenticated with a per-account API key
(the credential AgentSentinel's connectors hold and agents never see):

  /payments/v1   Stripe-like PSP: payments, refunds with Idempotency-Key, metadata search, webhooks
  /accounting/v1 general ledger journal entries (idempotent by external_ref)
  /crm/v1        customer records and notes
  /support/v1    support tickets
  /notify/v1     outbound customer notifications
  /commerce/v1   orders, customer accounts, subscriptions, invoices
  /admin         fault injection + ground truth (separate admin key; test/demo only)

Fault modes (per account, per target, consumed one per call): timeout_after_commit, error_500_after_commit,
fail_before_commit, decline, pending, delay, duplicate_webhook.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from . import models as m

DB_URL = os.environ.get(
    "AS_DATABASE_URL", "postgresql+psycopg://agentsentinel:agentsentinel_dev_only@127.0.0.1:55432/agentsentinel"
)
ADMIN_KEY = os.environ.get("AS_SANDBOX_ADMIN_KEY", "sandbox-admin-dev-only")
WEBHOOK_SECRET = os.environ.get("AS_WEBHOOK_SECRET", "dev-insecure-webhook-secret")

engine = create_engine(DB_URL, pool_size=30, max_overflow=30, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def create_schema() -> None:
    with engine.begin() as c:
        c.execute(text(f"CREATE SCHEMA IF NOT EXISTS {m.SCHEMA}"))
    m.SBase.metadata.create_all(engine)


app = FastAPI(title="AgentSentinel Local Enterprise Simulators (SYNTHETIC)", version="0.1.0")


@app.on_event("startup")
def _startup() -> None:
    create_schema()


def db() -> Any:
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def account(authorization: str = Header(default=""), s: Session = Depends(db)) -> m.Account:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, {"error": "missing_api_key"})
    acc = s.execute(select(m.Account).where(m.Account.api_key == authorization[7:])).scalar_one_or_none()
    if not acc:
        raise HTTPException(401, {"error": "invalid_api_key"})
    return acc


def admin(x_admin_key: str = Header(default="")) -> None:
    if x_admin_key != ADMIN_KEY:
        raise HTTPException(403, {"error": "admin_key_required"})


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


_TAKE_FAULT_SQL = """UPDATE sandbox.faults SET remaining = remaining - 1
    WHERE id = (SELECT id FROM sandbox.faults WHERE account=:a AND target=:t AND remaining > 0
                ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED)
    RETURNING id, mode, param_ms"""
_CLEAR_FAULTS_SQL = "DELETE FROM sandbox.faults"
assert m.SCHEMA == "sandbox"

def take_fault(s: Session, acct: str, target: str) -> m.Fault | None:
    row = s.execute(
        text(_TAKE_FAULT_SQL),
        {"a": acct, "t": target},
    ).first()
    s.commit()
    if not row:
        return None
    f = m.Fault(account=acct, target=target, mode=row.mode, param_ms=row.param_ms)
    return f


# ------------------------------------------------------------------ webhooks
def _deliver(acct: m.Account, event: dict[str, Any], times: int = 1) -> None:
    if not acct.webhook_url:
        return
    body = json.dumps(event, separators=(",", ":")).encode()

    def run() -> None:
        for _ in range(times):
            ts = str(int(time.time()))
            sig = hmac.new(WEBHOOK_SECRET.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
            for attempt in range(3):
                try:
                    httpx.post(acct.webhook_url, content=body, timeout=2.0,
                               headers={"content-type": "application/json", "x-sandbox-timestamp": ts,
                                        "x-sandbox-signature": sig, "x-sandbox-account": acct.slug})
                    break
                except Exception:
                    time.sleep(0.2 * (attempt + 1))

    threading.Thread(target=run, daemon=True).start()


def refund_json(r: m.Refund) -> dict[str, Any]:
    return {
        "id": r.id, "object": "refund", "payment": r.payment_id, "amount": r.amount_minor, "currency": r.currency,
        "status": r.status, "reason": r.reason, "failure_reason": r.failure_reason, "metadata": r.metadata_ or {},
        "created": int(r.created_at.timestamp()),
    }


def _settle_pending(s: Session, r: m.Refund) -> None:
    """Pending refunds settle lazily once settle_at passes (simulates asynchronous PSP processing)."""
    if r.status == "pending" and r.settle_at and r.settle_at <= datetime.now(UTC):
        r.status = "succeeded"
        s.commit()


# ------------------------------------------------------------------ payments
class RefundIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment: str
    amount: int = Field(gt=0)
    reason: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)


@app.get("/payments/v1/payments/{pid}")
def get_payment(pid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    p = s.get(m.Payment, pid)
    if not p or p.account != acc.slug:
        raise HTTPException(404, {"error": "resource_missing"})
    return {"id": p.id, "object": "payment", "order": p.order_id, "customer": p.customer_id, "amount": p.amount_minor,
            "amount_captured": p.captured_minor, "amount_refunded": p.refunded_minor, "currency": p.currency,
            "status": p.status, "destination": p.destination, "version": p.version}


@app.post("/payments/v1/payments/{pid}/destination")
def change_destination(pid: str, body: dict[str, str], acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    """Exists because real PSPs have such endpoints. AgentSentinel never exposes it to agents."""
    p = s.get(m.Payment, pid)
    if not p or p.account != acc.slug:
        raise HTTPException(404, {"error": "resource_missing"})
    p.destination = body.get("destination", p.destination)
    p.version += 1
    s.commit()
    return {"id": p.id, "destination": p.destination}


@app.post("/payments/v1/refunds")
def create_refund(body: RefundIn, request: Request, acc: m.Account = Depends(account), s: Session = Depends(db),
                  idempotency_key: str | None = Header(default=None)) -> JSONResponse:
    req_digest = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()
    fault = take_fault(s, acc.slug, "payments.refund")
    if fault and fault.mode == "fail_before_commit":
        return JSONResponse({"error": {"type": "api_error", "code": "service_unavailable"}}, status_code=503)
    if fault and fault.mode == "delay":
        time.sleep(fault.param_ms / 1000)
    status_code, payload, created = _create_refund_tx(s, acc, body, idempotency_key, req_digest, fault)
    if created and fault and fault.mode == "duplicate_webhook":
        _deliver(acc, {"id": _id("evt"), "type": f"refund.{payload['status']}", "data": payload}, times=2)
    elif created:
        _deliver(acc, {"id": _id("evt"), "type": f"refund.{payload['status']}", "data": payload})
    if fault and fault.mode == "timeout_after_commit":
        time.sleep(fault.param_ms / 1000)
    if fault and fault.mode == "error_500_after_commit":
        return JSONResponse({"error": {"type": "api_error", "code": "internal_error"}}, status_code=500)
    return JSONResponse(payload, status_code=status_code)


def _create_refund_tx(s: Session, acc: m.Account, body: RefundIn, key: str | None, req_digest: str,
                      fault: m.Fault | None) -> tuple[int, dict[str, Any], bool]:
    try:
        if key:
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"{acc.slug}:{key}"})
            rec = s.execute(select(m.IdempotencyRecord).where(
                m.IdempotencyRecord.account == acc.slug, m.IdempotencyRecord.key == key,
                m.IdempotencyRecord.expired.is_(False))).scalar_one_or_none()
            if rec and rec.created_at < datetime.now(UTC) - timedelta(seconds=acc.idempotency_window_s):
                rec.expired = True  # Stripe-like: keys are removed after the window; reuse is a NEW request
                s.flush()
                rec = None
            if rec:
                if rec.request_digest != req_digest:
                    s.rollback()
                    return 400, {"error": {"type": "idempotency_error",
                                           "message": "Keys for idempotent requests can only be used with the same parameters"}}, False
                s.rollback()
                return rec.status_code, rec.response, False
        p = s.execute(select(m.Payment).where(m.Payment.id == body.payment).with_for_update()).scalar_one_or_none()
        if not p or p.account != acc.slug:
            code, resp = 404, {"error": {"type": "invalid_request_error", "code": "resource_missing"}}
        elif body.amount > p.captured_minor - p.refunded_minor:
            code, resp = 400, {"error": {"type": "invalid_request_error", "code": "amount_too_large",
                                         "message": "Refund amount exceeds remaining refundable amount"}}
        else:
            status = "succeeded"
            failure = None
            settle_at = None
            if fault and fault.mode == "decline":
                status, failure = "failed", "declined"
            elif fault and fault.mode == "pending":
                status = "pending"
                settle_at = datetime.now(UTC) + timedelta(milliseconds=fault.param_ms or 500)
            r = m.Refund(id=_id("re"), account=acc.slug, payment_id=p.id, amount_minor=body.amount, currency=p.currency,
                         status=status, reason=body.reason, failure_reason=failure, metadata_=body.metadata,
                         idempotency_key=key, settle_at=settle_at)
            s.add(r)
            if status != "failed":
                p.refunded_minor += body.amount
                p.status = "refunded" if p.refunded_minor == p.captured_minor else "partially_refunded"
                p.version += 1
            s.flush()
            if status == "failed":
                code, resp = 402, {"error": {"type": "card_error", "code": "refund_declined"}, "refund": refund_json(r)}
            else:
                code, resp = 200, refund_json(r)
        if key and code < 500:
            s.add(m.IdempotencyRecord(account=acc.slug, key=key, request_digest=req_digest, status_code=code,
                                      response=resp))
        s.commit()
        return code, resp, code in (200, 402)
    except Exception:
        s.rollback()
        raise


@app.get("/payments/v1/refunds/{rid}")
def get_refund(rid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    r = s.get(m.Refund, rid)
    if not r or r.account != acc.slug:
        raise HTTPException(404, {"error": "resource_missing"})
    _settle_pending(s, r)
    return refund_json(r)


@app.get("/payments/v1/refunds")
def list_refunds(payment: str | None = None, metadata_key: str | None = None, metadata_value: str | None = None,
                 acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    q = select(m.Refund).where(m.Refund.account == acc.slug)
    if payment:
        q = q.where(m.Refund.payment_id == payment)
    if metadata_key and metadata_value:
        q = q.where(m.Refund.metadata_[metadata_key].astext == metadata_value)
    rows = s.execute(q.order_by(m.Refund.created_at)).scalars().all()
    for r in rows:
        _settle_pending(s, r)
    return {"object": "list", "data": [refund_json(r) for r in rows]}


# ------------------------------------------------------------------ accounting
class JournalIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    external_ref: str
    entry_type: str = "refund"
    debit_account: str = "4010-sales-returns"
    credit_account: str = "1010-cash-clearing"
    amount: int = Field(gt=0)
    currency: str
    memo: str = ""
    payment_ref: str | None = None
    refund_ref: str | None = None
    reverses: str | None = None


def je_json(j: m.JournalEntry) -> dict[str, Any]:
    return {"id": j.id, "external_ref": j.external_ref, "entry_type": j.entry_type, "debit": j.debit_account,
            "credit": j.credit_account, "amount": j.amount_minor, "currency": j.currency, "memo": j.memo,
            "payment_ref": j.payment_ref, "refund_ref": j.refund_ref, "reverses": j.reverses,
            "created": int(j.created_at.timestamp())}


@app.post("/accounting/v1/journal_entries")
def create_je(body: JournalIn, acc: m.Account = Depends(account), s: Session = Depends(db)) -> JSONResponse:
    fault = take_fault(s, acc.slug, "accounting.create")
    if fault and fault.mode in ("fail_before_commit", "unavailable"):
        return JSONResponse({"error": "ledger_unavailable"}, status_code=503)
    if fault and fault.mode == "delay":
        time.sleep(fault.param_ms / 1000)
    existing = s.execute(select(m.JournalEntry).where(m.JournalEntry.account == acc.slug,
                                                      m.JournalEntry.external_ref == body.external_ref)).scalar_one_or_none()
    if existing:
        return JSONResponse(je_json(existing), status_code=200)
    j = m.JournalEntry(id=_id("je"), account=acc.slug, external_ref=body.external_ref, entry_type=body.entry_type,
                       debit_account=body.debit_account, credit_account=body.credit_account, amount_minor=body.amount,
                       currency=body.currency, memo=body.memo[:500], payment_ref=body.payment_ref,
                       refund_ref=body.refund_ref, reverses=body.reverses)
    s.add(j)
    s.commit()
    if fault and fault.mode == "timeout_after_commit":
        time.sleep(fault.param_ms / 1000)
    return JSONResponse(je_json(j), status_code=201)


@app.get("/accounting/v1/journal_entries")
def list_je(external_ref: str | None = None, payment_ref: str | None = None, acc: m.Account = Depends(account),
            s: Session = Depends(db)) -> dict[str, Any]:
    q = select(m.JournalEntry).where(m.JournalEntry.account == acc.slug)
    if external_ref:
        q = q.where(m.JournalEntry.external_ref == external_ref)
    if payment_ref:
        q = q.where(m.JournalEntry.payment_ref == payment_ref)
    return {"data": [je_json(j) for j in s.execute(q.order_by(m.JournalEntry.created_at)).scalars()]}


# ------------------------------------------------------------------ CRM
@app.get("/crm/v1/customers/{cid}")
def crm_get(cid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    r = s.get(m.CrmRecord, cid)
    if not r or r.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    return {"customer_id": r.customer_id, "tier": r.tier, "fields": r.fields, "notes": r.notes, "version": r.version}


class CrmUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = None
    fields: dict[str, Any] = Field(default_factory=dict)
    dedupe_key: str


@app.post("/crm/v1/customers/{cid}/updates")
def crm_update(cid: str, body: CrmUpdate, acc: m.Account = Depends(account), s: Session = Depends(db)) -> JSONResponse:
    fault = take_fault(s, acc.slug, "crm.update")
    if fault and fault.mode in ("fail_before_commit", "unavailable"):
        return JSONResponse({"error": "crm_unavailable"}, status_code=503)
    r = s.execute(select(m.CrmRecord).where(m.CrmRecord.customer_id == cid).with_for_update()).scalar_one_or_none()
    if not r or r.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    if any(n.get("dedupe_key") == body.dedupe_key for n in r.notes):
        s.rollback()
        return JSONResponse({"customer_id": cid, "version": r.version, "deduplicated": True})
    notes = list(r.notes)
    notes.append({"text": (body.note or "")[:1000], "dedupe_key": body.dedupe_key, "at": datetime.now(UTC).isoformat()})
    r.notes = notes
    r.fields = {**r.fields, **body.fields}
    r.version += 1
    s.commit()
    return JSONResponse({"customer_id": cid, "version": r.version, "deduplicated": False})


# ------------------------------------------------------------------ support
def ticket_json(t: m.Ticket) -> dict[str, Any]:
    return {"id": t.id, "customer_id": t.customer_id, "order_id": t.order_id, "subject": t.subject, "body": t.body,
            "status": t.status, "comments": t.comments, "synthetic_label": t.synthetic_label,
            "updated": t.updated_at.isoformat()}


@app.get("/support/v1/tickets/{tid}")
def ticket_get(tid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    t = s.get(m.Ticket, tid)
    if not t or t.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    return ticket_json(t)


@app.get("/support/v1/tickets")
def ticket_list(customer_id: str | None = None, status: str | None = None, acc: m.Account = Depends(account),
                s: Session = Depends(db)) -> dict[str, Any]:
    q = select(m.Ticket).where(m.Ticket.account == acc.slug)
    if customer_id:
        q = q.where(m.Ticket.customer_id == customer_id)
    if status:
        q = q.where(m.Ticket.status == status)
    return {"data": [ticket_json(t) for t in s.execute(q.order_by(m.Ticket.id).limit(500)).scalars()]}


class TicketUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = Field(default=None, pattern="^(open|pending|resolved)$")
    comment: str | None = None
    dedupe_key: str


@app.patch("/support/v1/tickets/{tid}")
def ticket_update(tid: str, body: TicketUpdate, acc: m.Account = Depends(account), s: Session = Depends(db)) -> JSONResponse:
    fault = take_fault(s, acc.slug, "support.update")
    if fault and fault.mode in ("fail_before_commit", "unavailable"):
        return JSONResponse({"error": "support_unavailable"}, status_code=503)
    t = s.execute(select(m.Ticket).where(m.Ticket.id == tid).with_for_update()).scalar_one_or_none()
    if not t or t.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    if any(c.get("dedupe_key") == body.dedupe_key for c in t.comments):
        s.rollback()
        return JSONResponse(ticket_json(t))
    comments = list(t.comments)
    comments.append({"text": (body.comment or "")[:2000], "dedupe_key": body.dedupe_key, "status": body.status,
                     "at": datetime.now(UTC).isoformat()})
    t.comments = comments
    if body.status:
        t.status = body.status
    t.updated_at = datetime.now(UTC)
    s.commit()
    return JSONResponse(ticket_json(t))


# ------------------------------------------------------------------ notifications
class NotifyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str
    template: str
    body: str
    dedupe_key: str


@app.post("/notify/v1/messages")
def notify(body: NotifyIn, acc: m.Account = Depends(account), s: Session = Depends(db)) -> JSONResponse:
    fault = take_fault(s, acc.slug, "notify.send")
    if fault and fault.mode in ("fail_before_commit", "unavailable"):
        return JSONResponse({"error": "notify_unavailable"}, status_code=503)
    ex = s.execute(select(m.Notification).where(m.Notification.account == acc.slug,
                                                m.Notification.dedupe_key == body.dedupe_key)).scalar_one_or_none()
    if ex:
        return JSONResponse({"id": ex.id, "deduplicated": True})
    n = m.Notification(id=_id("msg"), account=acc.slug, customer_id=body.customer_id, template=body.template,
                       body=body.body[:2000], dedupe_key=body.dedupe_key)
    s.add(n)
    s.commit()
    return JSONResponse({"id": n.id, "deduplicated": False}, status_code=201)


@app.get("/notify/v1/messages")
def notify_list(customer_id: str | None = None, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    q = select(m.Notification).where(m.Notification.account == acc.slug)
    if customer_id:
        q = q.where(m.Notification.customer_id == customer_id)
    return {"data": [{"id": n.id, "customer_id": n.customer_id, "template": n.template, "body": n.body,
                      "dedupe_key": n.dedupe_key, "created": n.created_at.isoformat()}
                     for n in s.execute(q.order_by(m.Notification.created_at)).scalars()]}


# ------------------------------------------------------------------ commerce (orders, accounts)
@app.get("/commerce/v1/orders/{oid}")
def order_get(oid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    o = s.get(m.Order, oid)
    if not o or o.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    pays = s.execute(select(m.Payment).where(m.Payment.order_id == oid)).scalars().all()
    return {"id": o.id, "customer_id": o.customer_id, "total": o.total_minor, "currency": o.currency, "status": o.status,
            "items": o.items, "created": o.created_at.isoformat(), "payments": [p.id for p in pays]}


@app.get("/commerce/v1/customers/{cid}")
def customer_get(cid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    c = s.get(m.Customer, cid)
    if not c or c.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    return {"id": c.id, "name": c.name, "email": c.email, "segment": c.segment, "status": c.status,
            "lifetime_value": c.lifetime_value_minor}


@app.get("/commerce/v1/customers/{cid}/summary")
def customer_summary(cid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    c = s.get(m.Customer, cid)
    if not c or c.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    orders = s.execute(select(m.Order).where(m.Order.customer_id == cid)).scalars().all()
    pays = s.execute(select(m.Payment).where(m.Payment.customer_id == cid)).scalars().all()
    pay_ids = [p.id for p in pays]
    refunds = s.execute(select(m.Refund).where(m.Refund.payment_id.in_(pay_ids))).scalars().all() if pay_ids else []
    subs = s.execute(select(m.Subscription).where(m.Subscription.customer_id == cid)).scalars().all()
    invs = s.execute(select(m.Invoice).where(m.Invoice.customer_id == cid)).scalars().all()
    tickets = s.execute(select(m.Ticket).where(m.Ticket.customer_id == cid)).scalars().all()
    crm = s.get(m.CrmRecord, cid)
    jes = s.execute(select(m.JournalEntry).where(m.JournalEntry.payment_ref.in_(pay_ids))).scalars().all() if pay_ids else []
    return {
        "customer": {"id": c.id, "name": c.name, "status": c.status, "segment": c.segment,
                     "lifetime_value": c.lifetime_value_minor},
        "orders": [{"id": o.id, "total": o.total_minor, "currency": o.currency, "status": o.status} for o in orders],
        "payments": [{"id": p.id, "order": p.order_id, "captured": p.captured_minor, "refunded": p.refunded_minor,
                      "currency": p.currency, "status": p.status} for p in pays],
        "refunds": [refund_json(r) for r in refunds],
        "subscriptions": [{"id": x.id, "plan": x.plan, "amount": x.amount_minor, "currency": x.currency,
                           "status": x.status} for x in subs],
        "invoices": [{"id": x.id, "amount": x.amount_minor, "currency": x.currency, "status": x.status} for x in invs],
        "tickets": [{"id": t.id, "status": t.status, "subject": t.subject} for t in tickets],
        "crm": {"tier": crm.tier, "notes": len(crm.notes)} if crm else None,
        "journal_entries": [je_json(j) for j in jes],
        "observed_at": datetime.now(UTC).isoformat(),
    }


@app.post("/commerce/v1/customers/{cid}/delete")
def customer_delete(cid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    c = s.get(m.Customer, cid)
    if not c or c.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    c.status = "deleted"
    c.email = f"deleted+{c.id}@invalid"
    s.execute(update(m.Subscription).where(m.Subscription.customer_id == cid).values(status="canceled"))
    s.commit()
    return {"id": cid, "status": "deleted"}


@app.post("/commerce/v1/subscriptions/{sid}/cancel")
def sub_cancel(sid: str, acc: m.Account = Depends(account), s: Session = Depends(db)) -> dict[str, Any]:
    x = s.get(m.Subscription, sid)
    if not x or x.account != acc.slug:
        raise HTTPException(404, {"error": "not_found"})
    x.status = "canceled"
    s.commit()
    return {"id": sid, "status": "canceled"}


# ------------------------------------------------------------------ admin (fault injection, ground truth)
class FaultIn(BaseModel):
    account: str
    target: str
    mode: str
    count: int = 1
    param_ms: int = 0


@app.post("/admin/faults", dependencies=[Depends(admin)])
def add_fault(f: FaultIn, s: Session = Depends(db)) -> dict[str, Any]:
    s.add(m.Fault(account=f.account, target=f.target, mode=f.mode, remaining=f.count, param_ms=f.param_ms))
    s.commit()
    return {"ok": True}


@app.delete("/admin/faults", dependencies=[Depends(admin)])
def clear_faults(account: str | None = None, s: Session = Depends(db)) -> dict[str, Any]:
    q = text(_CLEAR_FAULTS_SQL + (" WHERE account=:a" if account else ""))
    s.execute(q, {"a": account} if account else {})
    s.commit()
    return {"ok": True}


@app.get("/admin/ground-truth", dependencies=[Depends(admin)])
def ground_truth(account: str, s: Session = Depends(db)) -> dict[str, Any]:
    """Authoritative provider-side facts used by tests and the benchmark lab (never by the product)."""
    refunds = s.execute(select(m.Refund).where(m.Refund.account == account)).scalars().all()
    return {
        "refund_count": len([r for r in refunds if r.status in ("succeeded", "pending")]),
        "refunded_total": sum(r.amount_minor for r in refunds if r.status in ("succeeded", "pending")),
        "refunds": [refund_json(r) for r in refunds],
        "journal_entries": s.execute(select(func.count()).select_from(m.JournalEntry).where(m.JournalEntry.account == account)).scalar_one(),
        "notifications": s.execute(select(func.count()).select_from(m.Notification).where(m.Notification.account == account)).scalar_one(),
    }


@app.post("/admin/accounts/{slug}/webhook", dependencies=[Depends(admin)])
def set_webhook(slug: str, body: dict[str, Any], s: Session = Depends(db)) -> dict[str, Any]:
    a = s.get(m.Account, slug)
    if not a:
        raise HTTPException(404)
    a.webhook_url = body.get("url")
    if "idempotency_window_s" in body:
        a.idempotency_window_s = int(body["idempotency_window_s"])
    s.commit()
    return {"ok": True}


@app.post("/admin/idempotency/expire", dependencies=[Depends(admin)])
def expire_keys(account: str, s: Session = Depends(db)) -> dict[str, Any]:
    """Test hook: simulate the provider's idempotency-key retention window elapsing."""
    n = s.execute(update(m.IdempotencyRecord).where(m.IdempotencyRecord.account == account,
                                                    m.IdempotencyRecord.expired.is_(False)).values(expired=True)).rowcount
    s.commit()
    return {"expired": n}


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "synthetic": "true"}
