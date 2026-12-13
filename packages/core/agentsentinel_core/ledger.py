"""Append-only, hash-chained evidence ledger (per tenant).

hash_n = sha256( prev_hash | seq | event_type | actor | payload_digest | created_at )
Redaction replaces ``payload`` with NULL but keeps ``payload_digest`` so the chain still verifies.
A DB trigger (see migrations) rejects UPDATE/DELETE other than redaction.
Threat model: protects against application-level tampering and accidental edits. It does NOT protect against a
database superuser who can disable triggers and recompute the whole chain; external anchoring is roadmap.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .canonical import digest, sha256_hex
from .models import LedgerEvent, LedgerHead

GENESIS = "sha256:" + "0" * 64


def _link(prev_hash: str, seq: int, event_type: str, actor: str, payload_digest: str, created_at: str) -> str:
    return "sha256:" + sha256_hex("|".join([prev_hash, str(seq), event_type, actor, payload_digest, created_at]))


def append(
    db: Session,
    tenant_id: uuid.UUID,
    event_type: str,
    payload: dict[str, Any],
    *,
    actor_type: str,
    actor_id: str,
    operation_id: uuid.UUID | None = None,
    intent_id: uuid.UUID | None = None,
    workflow_id: uuid.UUID | None = None,
    agent_id: uuid.UUID | None = None,
) -> LedgerEvent:
    # Serialize appends per tenant by locking the chain head row.
    db.execute(
        pg_insert(LedgerHead).values(tenant_id=tenant_id, last_seq=0, last_hash=GENESIS).on_conflict_do_nothing()
    )
    head = db.execute(select(LedgerHead).where(LedgerHead.tenant_id == tenant_id).with_for_update()).scalar_one()
    seq = head.last_seq + 1
    now = datetime.now(UTC)
    created_at = now.replace(microsecond=(now.microsecond // 1000) * 1000)
    pd = digest(payload)
    actor = f"{actor_type}:{actor_id}"
    h = _link(head.last_hash, seq, event_type, actor, pd, created_at.isoformat())
    ev = LedgerEvent(
        tenant_id=tenant_id, seq=seq, event_type=event_type, actor_type=actor_type, actor_id=actor_id,
        operation_id=operation_id, intent_id=intent_id, workflow_id=workflow_id, agent_id=agent_id,
        payload=payload, payload_digest=pd, prev_hash=head.last_hash, hash=h, created_at=created_at,
    )
    db.add(ev)
    head.last_seq = seq
    head.last_hash = h
    db.flush()
    return ev


def verify_chain(db: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    prev = GENESIS
    expected_seq = 1
    count = 0
    rows = db.execute(
        select(LedgerEvent).where(LedgerEvent.tenant_id == tenant_id).order_by(LedgerEvent.seq)
    ).scalars()
    for ev in rows:
        count += 1
        if ev.seq != expected_seq:
            return {"valid": False, "checked": count, "error": "sequence_gap", "at_seq": ev.seq}
        if ev.prev_hash != prev:
            return {"valid": False, "checked": count, "error": "prev_hash_mismatch", "at_seq": ev.seq}
        if not ev.redacted and ev.payload is not None and digest(ev.payload) != ev.payload_digest:
            return {"valid": False, "checked": count, "error": "payload_digest_mismatch", "at_seq": ev.seq}
        h = _link(prev, ev.seq, ev.event_type, f"{ev.actor_type}:{ev.actor_id}", ev.payload_digest,
                  ev.created_at.astimezone(UTC).isoformat())
        if h != ev.hash:
            return {"valid": False, "checked": count, "error": "hash_mismatch", "at_seq": ev.seq}
        prev = ev.hash
        expected_seq += 1
    head = db.get(LedgerHead, tenant_id)
    if head and count and head.last_hash != prev:
        return {"valid": False, "checked": count, "error": "head_mismatch"}
    return {"valid": True, "checked": count, "head": prev}
