"""OPA client + policy template library."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

import httpx

REGO_DIR = Path(__file__).resolve().parent.parent / "rego"
TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates"
CORE_MODULE_ID = "agentsentinel_v1"
_PKG_RE = re.compile(r"^\s*package\s+[A-Za-z0-9_.]+\s*$", re.MULTILINE)
_FORBIDDEN_REGO = ("http.send", "net.lookup_ip_addr", "opa.runtime", "io.jwt.encode", "time.sleep")


class PolicyEngineUnavailable(RuntimeError):
    pass


class PolicyCompileError(ValueError):
    pass


def core_rego() -> str:
    return (REGO_DIR / "agentsentinel.rego").read_text()


def templates() -> dict[str, dict[str, Any]]:
    return {p.stem: json.loads(p.read_text()) for p in sorted(TEMPLATE_DIR.glob("*.json"))}


def ext_package_name(tenant_id: str, version: int) -> str:
    return f"t_{tenant_id.replace('-', '')[:16]}_v{version}"


def sanitize_custom_rego(src: str, pkg: str) -> str:
    """Force tenant custom rules into an isolated package and refuse network/runtime builtins."""
    for bad in _FORBIDDEN_REGO:
        if bad in src:
            raise PolicyCompileError(f"builtin {bad} is not allowed in custom policy modules")
    if "import data." in src and "import data.agentsentinel.ext" not in src:
        raise PolicyCompileError("custom modules may not import other data documents")
    body = _PKG_RE.sub("", src)
    return f"package agentsentinel.ext.{pkg}\n\nimport rego.v1\n" + body.replace("import rego.v1", "")


class OpaClient:
    def __init__(self, url: str, timeout_s: float = 2.0):
        self.url = url.rstrip("/")
        self._client = httpx.Client(timeout=timeout_s, limits=httpx.Limits(max_connections=200,
                                                                            max_keepalive_connections=100))
        self._loaded_ext: set[str] = set()
        self._core_loaded = False
        self._lock = threading.Lock()

    def ensure_core(self) -> None:
        if self._core_loaded:
            return
        with self._lock:
            self.put_module(CORE_MODULE_ID, core_rego())
            self._core_loaded = True

    def put_module(self, module_id: str, rego: str) -> None:
        try:
            r = self._client.put(f"{self.url}/v1/policies/{module_id}", content=rego.encode(),
                                 headers={"content-type": "text/plain"})
        except httpx.HTTPError as e:
            raise PolicyEngineUnavailable(str(e)) from e
        if r.status_code >= 400:
            raise PolicyCompileError(r.json().get("message", r.text) if r.headers.get("content-type", "").startswith("application/json") else r.text)

    def delete_module(self, module_id: str) -> None:
        try:
            self._client.delete(f"{self.url}/v1/policies/{module_id}")
        except httpx.HTTPError:
            pass

    def ensure_ext(self, pkg: str, rego: str) -> None:
        if pkg in self._loaded_ext:
            return
        self.put_module(f"ext_{pkg}", rego)
        self._loaded_ext.add(pkg)

    def validate_ext(self, pkg: str, rego: str) -> None:
        """Compile-check a draft module in OPA under a scratch id, then remove it."""
        scratch = f"validate_{pkg}_{int(time.time() * 1000)}"
        try:
            self.put_module(scratch, rego)
        finally:
            self.delete_module(scratch)

    def evaluate(self, inp: dict[str, Any]) -> tuple[dict[str, Any], int]:
        self.ensure_core()
        t0 = time.perf_counter_ns()
        try:
            r = self._client.post(f"{self.url}/v1/data/agentsentinel/v1/decision", json={"input": inp})
        except httpx.HTTPError as e:
            raise PolicyEngineUnavailable(str(e)) from e
        us = (time.perf_counter_ns() - t0) // 1000
        if r.status_code != 200 or "result" not in r.json():
            raise PolicyEngineUnavailable(f"opa returned {r.status_code}: {r.text[:200]}")
        return r.json()["result"], us

    def batch(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.ensure_core()
        out: list[dict[str, Any]] = []
        for i in range(0, len(items), 500):
            try:
                r = self._client.post(f"{self.url}/v1/data/agentsentinel/v1/batch", json={"input": {"items": items[i:i + 500]}}, timeout=60.0)
            except httpx.HTTPError as e:
                raise PolicyEngineUnavailable(str(e)) from e
            if r.status_code != 200:
                raise PolicyEngineUnavailable(r.text[:200])
            out.extend(r.json().get("result", []))
        return out

    def healthy(self) -> bool:
        try:
            return self._client.get(f"{self.url}/health", timeout=1.0).status_code == 200
        except httpx.HTTPError:
            return False


_clients: dict[str, OpaClient] = {}


def opa(url: str, timeout_s: float = 2.0) -> OpaClient:
    if url not in _clients:
        _clients[url] = OpaClient(url, timeout_s)
    return _clients[url]
