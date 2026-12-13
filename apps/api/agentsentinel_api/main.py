"""AgentSentinel control-plane API (console, gateway-internal, provider webhooks)."""
from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from typing import Any

from agentsentinel_core.db import get_engine
from agentsentinel_core.settings import get_settings
from agentsentinel_policy import opa
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from sqlalchemy import text

from . import routes_auth, routes_console, routes_internal, routes_org, routes_policy

REQS = Counter("as_api_requests_total", "API requests", ["route", "method", "status"])
LAT = Histogram("as_api_request_seconds", "API latency", ["route", "method"],
                buckets=(0.002, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        d: dict[str, Any] = {"ts": round(record.created, 3), "level": record.levelname, "logger": record.name,
                             "msg": record.getMessage()}
        for k in ("correlation_id", "route", "status", "ms", "method"):
            if hasattr(record, k):
                d[k] = getattr(record, k)
        if record.exc_info:
            d["exc"] = self.formatException(record.exc_info)
        return json.dumps(d)


def _logging() -> logging.Logger:
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(JsonFormatter())
    log = logging.getLogger("agentsentinel")
    log.handlers = [h]
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


def create_app() -> FastAPI:
    s = get_settings()
    s.assert_safe_for_production()
    log = _logging()
    app = FastAPI(title="AgentSentinel API", version="0.1.0", docs_url="/api/docs", openapi_url="/api/openapi.json",
                  redoc_url=None)

    @app.middleware("http")
    async def observe(request: Request, call_next):
        cid = request.headers.get("x-correlation-id") or str(uuid.uuid4())
        if len(cid) > 128:
            cid = str(uuid.uuid4())
        t0 = time.perf_counter()
        try:
            resp = await call_next(request)
        except Exception:
            log.exception("unhandled", extra={"correlation_id": cid})
            resp = JSONResponse({"code": "INTERNAL_ERROR", "correlation_id": cid}, status_code=500)
        route = request.scope.get("route")
        rpath = getattr(route, "path", "unmatched")
        dt = time.perf_counter() - t0
        REQS.labels(rpath, request.method, str(resp.status_code)).inc()
        LAT.labels(rpath, request.method).observe(dt)
        resp.headers["x-correlation-id"] = cid
        resp.headers["x-content-type-options"] = "nosniff"
        resp.headers["x-frame-options"] = "DENY"
        resp.headers["referrer-policy"] = "no-referrer"
        resp.headers["cache-control"] = "no-store"
        if rpath not in ("/healthz", "/metrics"):
            log.info("request", extra={"correlation_id": cid, "route": rpath, "method": request.method,
                                       "status": resp.status_code, "ms": round(dt * 1000, 2)})
        return resp

    @app.exception_handler(RequestValidationError)
    async def validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"code": "VALIDATION_ERROR",
                             "errors": [{"loc": e["loc"], "msg": e["msg"]} for e in exc.errors()][:20]}, status_code=422)

    @app.exception_handler(HTTPException)
    async def http_exc(_: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": str(exc.detail or "ERROR").upper().replace(" ", "_")}
        return JSONResponse(detail, status_code=exc.status_code, headers=exc.headers)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz() -> JSONResponse:
        checks = {}
        try:
            with get_engine().connect() as c:
                c.execute(text("select 1"))
            checks["database"] = "ok"
        except Exception as e:  # noqa: BLE001
            checks["database"] = f"error: {type(e).__name__}"
        checks["policy_engine"] = "ok" if opa(s.opa_url, s.opa_timeout_s).healthy() else "unavailable"
        ok = all(v == "ok" for v in checks.values())
        return JSONResponse({"ready": ok, "checks": checks,
                             "note": "Consequential actions fail closed while the policy engine is unavailable."},
                            status_code=200 if ok else 503)

    @app.get("/metrics")
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    for r in (routes_auth.router, routes_internal.router, routes_console.router, routes_policy.router, routes_org.router):
        app.include_router(r)
    return app


app = create_app()
