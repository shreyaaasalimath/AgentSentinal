"""Connector development interface.

A connector wraps one enterprise system. It must declare, for every action it supports, what it reads and writes,
its expected effects, financial effect, dependencies, reversibility, compensation, and how fresh evidence must be.
The transaction engine and simulator rely ONLY on these declarations plus the methods below.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field


class VerificationLevel(StrEnum):
    LOCAL_SIMULATOR = "local_simulator"
    IMPLEMENTED_EXTERNALLY_UNTESTED = "implemented_externally_untested"
    SANDBOX_VERIFIED = "sandbox_verified"
    PRODUCTION_VALIDATED = "production_validated"


Reversibility = Literal["reversible", "compensatable", "irreversible", "unknown"]


class ActionDeclaration(BaseModel):
    action_type: str
    description: str
    target_type: str
    consequential: bool = True
    financial: bool = False
    reads: list[str] = Field(default_factory=list)
    writes: list[str] = Field(default_factory=list)
    preconditions: list[str] = Field(default_factory=list)
    expected_effects: list[str] = Field(default_factory=list)
    financial_effect: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    reversibility: Reversibility = "unknown"
    compensation_action: str | None = None
    evidence_max_age_s: int = 30
    idempotent_by: str | None = None
    agent_exposed: bool = True


class ConnectorDeclaration(BaseModel):
    key: str
    name: str
    system: str
    version: str
    verification_level: VerificationLevel
    auth: str
    actions: list[ActionDeclaration]
    notes: str = ""


class Outcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"  # definitively not applied
    UNKNOWN = "UNKNOWN"  # may or may not have been applied


@dataclass
class ExecResult:
    outcome: Outcome
    provider_ref: str | None = None
    response: dict[str, Any] = field(default_factory=dict)
    error_class: str | None = None
    retryable: bool = False
    latency_ms: int = 0
    pending: bool = False


@dataclass
class VerifyResult:
    verified: bool
    observed: dict[str, Any]
    mismatches: list[str] = field(default_factory=list)
    pending: bool = False


@dataclass
class ReconcileResult:
    found: bool
    status: str | None = None
    provider_ref: str | None = None
    observed: dict[str, Any] = field(default_factory=dict)
    authoritative: bool = True


@dataclass
class StateSnapshot:
    resource: str
    data: dict[str, Any]
    observed_at: float
    source: str

    def age_s(self) -> float:
        return time.time() - self.observed_at


class CircuitBreaker:
    """Consecutive-failure breaker. Open circuits fail fast with a NOT-SENT failure (safe to retry later)."""

    def __init__(self, threshold: int = 5, reset_after_s: float = 10.0):
        self.threshold = threshold
        self.reset_after_s = reset_after_s
        self.failures = 0
        self.opened_at: float | None = None
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            if self.opened_at is None:
                return True
            if time.time() - self.opened_at >= self.reset_after_s:
                return True  # half-open
            return False

    def record(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self.failures = 0
                self.opened_at = None
            else:
                self.failures += 1
                if self.failures >= self.threshold:
                    self.opened_at = time.time()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "half_open" if time.time() - self.opened_at >= self.reset_after_s else "open"


class Connector:
    declaration: ConnectorDeclaration

    def health(self) -> dict[str, Any]:  # pragma: no cover - interface
        raise NotImplementedError

    def action(self, action_type: str) -> ActionDeclaration:
        for a in self.declaration.actions:
            if a.action_type == action_type:
                return a
        raise KeyError(action_type)

    def read_state(self, resource: str, ident: str) -> StateSnapshot:
        raise NotImplementedError

    def execute(self, action_type: str, params: dict[str, Any], *, idempotency_key: str,
                metadata: dict[str, str]) -> ExecResult:
        raise NotImplementedError

    def verify(self, action_type: str, result: ExecResult, expected: dict[str, Any]) -> VerifyResult:
        raise NotImplementedError

    def reconcile(self, action_type: str, *, operation_id: str, params: dict[str, Any]) -> ReconcileResult:
        raise NotImplementedError

    def compensate(self, action_type: str, receipt: dict[str, Any], *, idempotency_key: str) -> ExecResult:
        raise NotImplementedError(f"{action_type} has no compensation")
