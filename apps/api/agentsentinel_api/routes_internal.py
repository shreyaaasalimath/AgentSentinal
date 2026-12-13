"""Internal API consumed ONLY by the execution gateway (HMAC-authenticated). Agents never call this directly."""
from __future__ import annotations

import uuid
from typing import Any

from agentsentinel_connectors.registry import ACTIONS
from agentsentinel_contracts import ACTION_PARAMS, READ_ACTIONS, ActionEnvelope
from agentsentinel_core.db import session_scope
from agentsentinel_core.models import Agent
from agentsentinel_txn.engine import AgentClaims, Engine, EngineError
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .deps import gateway_claims

router = APIRouter(prefix="/internal/v1")
_engine: Engine | None = None


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = Engine()
    return _engine


@router.post("/actions")
def propose(body: dict[str, Any], claims: AgentClaims = Depends(gateway_claims)) -> JSONResponse:
    try:
        env = ActionEnvelope.model_validate(body)
    except ValidationError as e:
        return JSONResponse({"outcome": "DENY", "reason_codes": ["INVALID_ENVELOPE"],
                             "errors": e.errors(include_url=False, include_context=False)[:10]}, status_code=422)
    if claims.correlation_id and not env.correlation_id:
        env.correlation_id = claims.correlation_id
    try:
        status, resp = engine().propose(claims, env)
    except EngineError as e:
        return JSONResponse({"outcome": "DENY", "reason_codes": [e.code]}, status_code=e.status)
    return JSONResponse(resp.model_dump(mode="json"), status_code=status)


@router.get("/operations/{op_id}")
def op_status(op_id: uuid.UUID, claims: AgentClaims = Depends(gateway_claims)) -> dict[str, Any]:
    try:
        return engine().operation_status(claims, op_id).model_dump(mode="json")
    except EngineError as e:
        raise HTTPException(e.status, {"code": e.code}) from e


@router.get("/tools")
def tools(claims: AgentClaims = Depends(gateway_claims)) -> dict[str, Any]:
    """Connector discovery for the authenticated agent: only tools it is approved for, with typed schemas."""
    with session_scope() as db:
        a = db.get(Agent, claims.agent_id)
        approved = set(a.approved_tools) if a else set()
        status = a.status if a else "unknown"
    out = []
    for action, (conn, decl) in ACTIONS.items():
        if action not in approved or not decl.agent_exposed:
            continue
        schema = ACTION_PARAMS[action].model_json_schema() if action in ACTION_PARAMS else {
            "type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}
        out.append({"name": action, "connector": conn, "description": decl.description, "consequential": decl.consequential,
                    "financial": decl.financial, "reversibility": decl.reversibility, "read_only": action in READ_ACTIONS,
                    "params_schema": schema})
    return {"agent_status": status, "tools": out, "governed": True,
            "note": "Only actions routed through this gateway are governed by AgentSentinel."}
