"""Business dependency graph on PostgreSQL (nodes/edges + recursive CTE traversal).

Node types: agent, intent, workflow, operation, customer, order, payment, refund, journal_entry, crm_record, ticket,
policy, connector, message, subscription, invoice.
"""
from __future__ import annotations

import uuid
from typing import Any

from agentsentinel_core.models import GraphEdge, GraphNode
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session


def node(db: Session, tenant_id: uuid.UUID, node_type: str, key: str, label: str | None = None,
         attrs: dict[str, Any] | None = None) -> uuid.UUID:
    stmt = pg_insert(GraphNode).values(id=uuid.uuid4(), tenant_id=tenant_id, node_type=node_type, external_key=key,
                                       label=label or key, attrs=attrs or {})
    stmt = stmt.on_conflict_do_update(constraint="uq_graph_node",
                                      set_={"label": stmt.excluded.label,
                                            "attrs": GraphNode.attrs.op("||")(stmt.excluded.attrs)})
    db.execute(stmt)
    return db.execute(select(GraphNode.id).where(GraphNode.tenant_id == tenant_id, GraphNode.node_type == node_type,
                                                 GraphNode.external_key == key)).scalar_one()


def edge(db: Session, tenant_id: uuid.UUID, src: uuid.UUID, dst: uuid.UUID, relation: str) -> None:
    db.execute(pg_insert(GraphEdge).values(id=uuid.uuid4(), tenant_id=tenant_id, src_id=src, dst_id=dst,
                                           relation=relation).on_conflict_do_nothing(constraint="uq_graph_edge"))


def link_operation(db: Session, tenant_id: uuid.UUID, *, agent_id: str, agent_name: str, intent_id: str | None,
                   operation_id: str, action_type: str, state: str, params: dict[str, Any],
                   customer_id: str | None = None, workflow_id: str | None = None,
                   policy_label: str | None = None) -> None:
    a = node(db, tenant_id, "agent", agent_id, agent_name)
    o = node(db, tenant_id, "operation", operation_id, action_type, {"state": state, "action_type": action_type})
    edge(db, tenant_id, a, o, "proposed")
    if intent_id:
        i = node(db, tenant_id, "intent", intent_id, "intent")
        edge(db, tenant_id, a, i, "delegated")
        edge(db, tenant_id, i, o, "authorizes")
    if workflow_id:
        w = node(db, tenant_id, "workflow", workflow_id, "refund workflow")
        edge(db, tenant_id, w, o, "contains")
    if policy_label:
        p = node(db, tenant_id, "policy", policy_label, policy_label)
        edge(db, tenant_id, p, o, "governs")
    conn = node(db, tenant_id, "connector", action_type.split(".")[0], action_type.split(".")[0])
    edge(db, tenant_id, o, conn, "executes_via")
    if "payment_id" in params:
        pay = node(db, tenant_id, "payment", params["payment_id"], params["payment_id"])
        edge(db, tenant_id, o, pay, "targets")
        if "order_id" in params:
            od = node(db, tenant_id, "order", params["order_id"], params["order_id"])
            edge(db, tenant_id, od, pay, "paid_by")
            if customer_id:
                c = node(db, tenant_id, "customer", customer_id, customer_id)
                edge(db, tenant_id, c, od, "placed")
    for key, typ in (("customer_id", "customer"), ("ticket_id", "ticket"), ("subscription_id", "subscription")):
        if key in params:
            n = node(db, tenant_id, typ, params[key], params[key])
            edge(db, tenant_id, o, n, "targets")


def traverse(db: Session, tenant_id: uuid.UUID, start: uuid.UUID, direction: str = "both", depth: int = 4) -> dict[str, Any]:
    depth = max(1, min(depth, 8))
    if direction == "down":
        step = "e.src_id = w.id"
        nxt = "e.dst_id"
    elif direction == "up":
        step = "e.dst_id = w.id"
        nxt = "e.src_id"
    else:
        step = "(e.src_id = w.id OR e.dst_id = w.id)"
        nxt = "CASE WHEN e.src_id = w.id THEN e.dst_id ELSE e.src_id END"
    sql = text(f"""
        WITH RECURSIVE walk(id, d, path) AS (
            SELECT CAST(:start AS uuid), 0, ARRAY[CAST(:start AS uuid)]
          UNION ALL
            SELECT {nxt}, w.d + 1, w.path || {nxt}
            FROM walk w JOIN graph_edges e ON {step} AND e.tenant_id = :tid
            WHERE w.d < :depth AND NOT ({nxt} = ANY(w.path))
        )
        SELECT id, MIN(d) AS d FROM walk GROUP BY id LIMIT 500
    """)
    rows = db.execute(sql, {"start": str(start), "tid": str(tenant_id), "depth": depth}).all()
    ids = [r.id for r in rows]
    nodes = db.execute(select(GraphNode).where(GraphNode.tenant_id == tenant_id, GraphNode.id.in_(ids))).scalars().all()
    edges = db.execute(select(GraphEdge).where(GraphEdge.tenant_id == tenant_id, GraphEdge.src_id.in_(ids),
                                               GraphEdge.dst_id.in_(ids))).scalars().all()
    dist = {r.id: r.d for r in rows}
    return {
        "nodes": [{"id": str(n.id), "type": n.node_type, "key": n.external_key, "label": n.label, "attrs": n.attrs,
                   "distance": dist.get(n.id, 0)} for n in nodes],
        "edges": [{"id": str(e.id), "source": str(e.src_id), "target": str(e.dst_id), "relation": e.relation}
                  for e in edges],
    }
