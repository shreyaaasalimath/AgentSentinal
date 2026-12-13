"""Versioned connector capability registry + per-tenant connector instances.

Connector credentials are resolved here from environment / secret references. They are never returned by any
API and never reach the gateway or agents.
"""
from __future__ import annotations

import os
import threading
from typing import Any

from .base import ActionDeclaration, Connector, ConnectorDeclaration
from .local import (
    LocalAccountingConnector,
    LocalCommerceConnector,
    LocalCrmConnector,
    LocalNotificationsConnector,
    LocalPaymentsConnector,
    LocalSupportConnector,
)

LOCAL_IMPLEMENTATIONS: dict[str, type[Connector]] = {
    "payments": LocalPaymentsConnector,
    "accounting": LocalAccountingConnector,
    "crm": LocalCrmConnector,
    "support": LocalSupportConnector,
    "notifications": LocalNotificationsConnector,
    "commerce": LocalCommerceConnector,
}

# Default dev mapping: tenant slug -> sandbox account + secret env var.
DEFAULT_SECRET_REFS = {"acme": ("AS_SANDBOX_ACME_KEY", "sk_test_acme_local_synthetic"),
                       "lumen": ("AS_SANDBOX_LUMEN_KEY", "sk_test_lumen_local_synthetic")}


def all_declarations() -> list[ConnectorDeclaration]:
    from .external import EXTERNAL_DECLARATIONS

    return [c.declaration for c in LOCAL_IMPLEMENTATIONS.values()] + EXTERNAL_DECLARATIONS


def action_index() -> dict[str, tuple[str, ActionDeclaration]]:
    idx: dict[str, tuple[str, ActionDeclaration]] = {}
    for key, cls in LOCAL_IMPLEMENTATIONS.items():
        for a in cls.declaration.actions:
            idx[a.action_type] = (key, a)
    return idx


ACTIONS = action_index()


def resolve_secret(secret_ref: str | None, tenant_slug: str) -> str:
    if secret_ref and secret_ref in os.environ:
        return os.environ[secret_ref]
    env, default = DEFAULT_SECRET_REFS.get(tenant_slug, (secret_ref or "", ""))
    return os.environ.get(env, default)


class TenantConnectors:
    def __init__(self, tenant_slug: str, base_url: str, timeout_s: float, secret_ref: str | None = None):
        key = resolve_secret(secret_ref, tenant_slug)
        self.by_key: dict[str, Connector] = {k: cls(base_url, key, timeout_s) for k, cls in LOCAL_IMPLEMENTATIONS.items()}

    def for_action(self, action_type: str) -> tuple[Connector, ActionDeclaration]:
        key, decl = ACTIONS[action_type]
        return self.by_key[key], decl

    def health(self) -> list[dict[str, Any]]:
        return [c.health() for c in self.by_key.values()]


_cache: dict[tuple[str, str, float], TenantConnectors] = {}
_lock = threading.Lock()


def connectors_for(tenant_slug: str, base_url: str, timeout_s: float) -> TenantConnectors:
    k = (tenant_slug, base_url, timeout_s)
    with _lock:
        if k not in _cache:
            _cache[k] = TenantConnectors(tenant_slug, base_url, timeout_s)
        return _cache[k]
