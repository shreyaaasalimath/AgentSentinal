"""Durable workflow worker.

* Claims jobs with ``FOR UPDATE SKIP LOCKED`` and a lease; a crashed worker's RUNNING jobs become claimable again
  when the lease expires (crash recovery).
* Bounded retries with exponential backoff; exhausted jobs are dead-lettered (status DEAD) and surfaced in the
  recovery queue — never silently dropped.
* Periodic: approval expiry, transactional-outbox dispatch.
* Graceful shutdown on SIGTERM/SIGINT: stop claiming, finish in-flight job.

Run: ``python -m agentsentinel_workflow.worker`` (env AS_WORKER_THREADS, default 4).
"""
from __future__ import annotations

import json
import logging
import os
import signal
import socket
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from agentsentinel_core.crypto import webhook_signature
from agentsentinel_core.db import session_scope
from agentsentinel_core.models import OutboxEvent, Tenant, WorkflowJob
from agentsentinel_core.settings import get_settings
from sqlalchemy import select, text

from .executor import Executor, Retry
from .saga import Saga

log = logging.getLogger("agentsentinel.worker")

CLAIM_SQL = text("""
UPDATE workflow_jobs SET status='RUNNING', lease_owner=:w, lease_expires_at=now() + make_interval(secs => :lease),
       attempts = attempts + 1, updated_at = now()
WHERE id = (
  SELECT id FROM workflow_jobs
  WHERE (status = 'QUEUED' AND run_at <= now()) OR (status = 'RUNNING' AND lease_expires_at < now())
  ORDER BY run_at
  LIMIT 1
  FOR UPDATE SKIP LOCKED)
RETURNING id, step, operation_id, workflow_id, attempts, max_attempts, payload
""")


class Worker:
    def __init__(self, worker_id: str | None = None, threads: int | None = None):
        self.s = get_settings()
        self.id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
        self.threads = threads or int(os.environ.get("AS_WORKER_THREADS", "4"))
        self.executor = Executor(self.s, self.id)
        self.saga = Saga(self.executor.engine)
        self.stop = threading.Event()
        self.processed = 0

    def claim(self) -> Any:
        with session_scope() as db:
            return db.execute(CLAIM_SQL, {"w": self.id, "lease": self.s.worker_lease_s}).first()

    def finish(self, job_id: uuid.UUID, status: str, error: str | None = None, delay_s: float = 0.0) -> None:
        with session_scope() as db:
            j = db.get(WorkflowJob, job_id)
            if j is None:
                return
            j.status = status
            j.last_error = error
            j.lease_owner, j.lease_expires_at = None, None
            if status == "QUEUED":
                j.run_at = datetime.now(UTC) + timedelta(seconds=delay_s)

    def handle(self, job: Any) -> None:
        step, op_id = job.step, job.operation_id
        if step == "execute":
            self.executor.execute(op_id)
        elif step == "reconcile":
            self.executor.reconcile(op_id)
        elif step == "verify_pending":
            self.executor.verify_pending(op_id)
        elif step == "saga_advance":
            wf_id = job.workflow_id
            if wf_id is None and op_id is not None:
                from agentsentinel_core.models import Operation

                with session_scope() as db:
                    wf_id = db.get(Operation, op_id).workflow_id
            if wf_id:
                self.saga.advance(wf_id)
        else:
            raise ValueError(f"unknown step {step}")
        # After any child step finishes, nudge its workflow forward.
        if step in ("execute", "reconcile", "verify_pending") and op_id is not None:
            from agentsentinel_core.models import Operation

            with session_scope() as db:
                op = db.get(Operation, op_id)
                if op and op.workflow_id and op.parent_operation_id and op.state in ("COMMITTED", "FAILED",
                                                                                     "MANUAL_RECONCILIATION_REQUIRED"):
                    self.executor.engine.enqueue(db, op, "saga_advance",
                                                 dedupe=f"{op.workflow_id}:advance:{op.id}:{op.version}")

    def run_one(self) -> bool:
        job = self.claim()
        if job is None:
            return False
        try:
            self.handle(job)
            self.finish(job.id, "DONE")
        except Retry as r:
            if job.attempts >= job.max_attempts:
                self.dead(job, str(r))
            else:
                delay = min(30.0, r.delay_s * (2 ** (job.attempts - 1)))
                self.finish(job.id, "QUEUED", str(r), delay)
        except Exception as e:  # noqa: BLE001 - every failure is recorded, nothing is dropped
            log.exception("job %s (%s) failed", job.id, job.step)
            if job.attempts >= job.max_attempts:
                self.dead(job, repr(e))
            else:
                self.finish(job.id, "QUEUED", repr(e)[:500], min(30.0, 0.5 * (2 ** (job.attempts - 1))))
        self.processed += 1
        return True

    def dead(self, job: Any, err: str) -> None:
        self.finish(job.id, "DEAD", err[:500])
        if job.operation_id is not None and job.step == "execute":
            self.saga.mark_step_dead(job.operation_id, err)

    # ------------------------------------------------------------------ periodic
    def periodic(self) -> None:
        last_exp = 0.0
        while not self.stop.is_set():
            try:
                if time.time() - last_exp > 5:
                    self.executor.engine.expire_approvals()
                    last_exp = time.time()
                self.dispatch_outbox()
            except Exception:  # noqa: BLE001
                log.exception("periodic task failed")
            self.stop.wait(1.0)

    def dispatch_outbox(self, limit: int = 100) -> int:
        n = 0
        with session_scope() as db:
            rows = db.execute(select(OutboxEvent).where(OutboxEvent.processed_at.is_(None),
                                                        OutboxEvent.dead_lettered.is_(False),
                                                        OutboxEvent.available_at <= datetime.now(UTC))
                              .order_by(OutboxEvent.id).limit(limit).with_for_update(skip_locked=True)).scalars().all()
            for ev in rows:
                tenant = db.get(Tenant, ev.tenant_id)
                url = (tenant.settings or {}).get("webhook_url")
                if not url:
                    ev.processed_at, ev.last_error = datetime.now(UTC), "no_subscriber"
                    n += 1
                    continue
                body = json.dumps({"id": ev.id, "topic": ev.topic, "payload": ev.payload}, separators=(",", ":")).encode()
                ts = str(int(time.time()))
                try:
                    r = httpx.post(url, content=body, timeout=2.0,
                                   headers={"x-agentsentinel-timestamp": ts,
                                            "x-agentsentinel-signature": webhook_signature(body, ts),
                                            "content-type": "application/json"})
                    ok = r.status_code < 300
                    err = None if ok else f"http_{r.status_code}"
                except httpx.HTTPError as e:
                    ok, err = False, type(e).__name__
                ev.attempts += 1
                if ok:
                    ev.processed_at = datetime.now(UTC)
                elif ev.attempts >= 8:
                    ev.dead_lettered, ev.last_error = True, err
                else:
                    ev.last_error = err
                    ev.available_at = datetime.now(UTC) + timedelta(seconds=min(300, 2 ** ev.attempts))
                n += 1
        return n

    # ------------------------------------------------------------------ loop
    def loop(self) -> None:
        while not self.stop.is_set():
            if not self.run_one():
                self.stop.wait(self.s.worker_poll_s)

    def run(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: self.stop.set())
        signal.signal(signal.SIGINT, lambda *_: self.stop.set())
        ts = [threading.Thread(target=self.loop, name=f"job-{i}", daemon=True) for i in range(self.threads)]
        ts.append(threading.Thread(target=self.periodic, name="periodic", daemon=True))
        for t in ts:
            t.start()
        log.info("worker %s started with %d threads", self.id, self.threads)
        while not self.stop.is_set():
            time.sleep(0.2)
        for t in ts:
            t.join(timeout=self.s.worker_lease_s)
        log.info("worker %s stopped after %d jobs", self.id, self.processed)

    def drain(self, timeout_s: float = 30.0) -> int:
        """Test helper: process jobs synchronously until the queue is idle."""
        deadline = time.time() + timeout_s
        n = 0
        idle_since = None
        while time.time() < deadline:
            if self.run_one():
                n += 1
                idle_since = None
                continue
            with session_scope() as db:
                pending = db.execute(text("SELECT min(run_at) FROM workflow_jobs WHERE status='QUEUED' OR "
                                          "(status='RUNNING' AND lease_expires_at < now() + interval '30 seconds')")).scalar()
            if pending is None:
                if idle_since is None:
                    idle_since = time.time()
                if time.time() - idle_since > 0.05:
                    break
            time.sleep(0.02)
        self.dispatch_outbox()
        return n


def main() -> None:
    logging.basicConfig(level=os.environ.get("AS_LOG_LEVEL", "INFO"),
                        format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
    Worker().run()


if __name__ == "__main__":
    main()
