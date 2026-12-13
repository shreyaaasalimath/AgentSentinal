"use client";
import { useMemo, useState } from "react";
import { Background, Controls, ReactFlow, type Edge, type Node } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useApi } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Field, Loading, PageHeader, Table, inputCls } from "@/components/ui";

const COLORS: Record<string, string> = { customer: "#0ea5e9", order: "#6366f1", payment: "#059669", refund: "#d97706", operation: "#64748b", ticket: "#db2777", journal_entry: "#7c3aed", agent: "#0f172a", notification: "#14b8a6", intent: "#ca8a04" };

function layout(nodes: any[], edges: any[]): { n: Node[]; e: Edge[] } {
  const byDist: Record<number, any[]> = {};
  nodes.forEach((x) => { const d = x.distance ?? 0; (byDist[d] ||= []).push(x); });
  const n: Node[] = [];
  // Lay out by distance from the focus node; wrap each distance band into columns of at most ROWS nodes.
  const ROWS = 7;
  let col = 0;
  Object.keys(byDist).map(Number).sort((a, b) => a - b).forEach((d) => {
    const xs = byDist[d].slice().sort((a, b) => String(a.type).localeCompare(String(b.type)));
    const cols = Math.max(1, Math.ceil(xs.length / ROWS));
    const rows = Math.ceil(xs.length / cols);
    xs.forEach((x, i) => n.push({
    id: x.id, position: { x: (col + Math.floor(i / rows)) * 220, y: (i % rows) * 80 }, data: { label: `${x.type}\n${x.label}` },
    style: { border: `2px solid ${COLORS[x.type] || "#94a3b8"}`, fontSize: 11, width: 180, whiteSpace: "pre-line" as const, borderRadius: 6 },
  }));
    col += cols + 0.4;
  });
  const e: Edge[] = edges.map((x) => ({ id: x.id, source: x.source, target: x.target, label: x.relation, labelStyle: { fontSize: 9 } }));
  return { n, e };
}

export default function Graph() {
  const [q, setQ] = useState({ node_type: "", key: "", depth: "3" });
  const [path, setPath] = useState("/api/graph?depth=3");
  const { data, error } = useApi<any>(path);
  const g = useMemo(() => (data ? layout(data.nodes, data.edges) : null), [data]);
  return (
    <div className="space-y-4">
      <PageHeader title="Business dependency graph" subtitle="Customers, orders, payments, refunds, journal entries, tickets and the agents and operations that touched them. Pick a node to see its blast radius." />
      <Card>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Node type"><select className={inputCls} value={q.node_type} onChange={(e) => setQ({ ...q, node_type: e.target.value })}><option value="">(recent graph)</option>{Object.keys(COLORS).map((k) => <option key={k}>{k}</option>)}</select></Field>
          <Field label="Key"><input className={inputCls} placeholder="ORD-AC1001 / pay_acme_00001 / CUS-AC1001" value={q.key} onChange={(e) => setQ({ ...q, key: e.target.value })} /></Field>
          <Field label="Depth"><input className={inputCls + " w-16"} value={q.depth} onChange={(e) => setQ({ ...q, depth: e.target.value })} /></Field>
          <Btn kind="primary" onClick={() => setPath(`/api/graph?${new URLSearchParams({ depth: q.depth, ...(q.node_type && q.key ? { node_type: q.node_type, key: q.key } : {}) })}`)}>Show</Btn>
        </div>
      </Card>
      <ErrorNote e={error} />
      {!data ? <Loading /> : <>
        <div className="grid gap-3 md:grid-cols-4">
          <Card title="Blast radius"><div className="text-sm">{data.blast_radius.nodes} nodes · {data.blast_radius.operations} operations</div><div className="text-xs text-slate-500">Systems: {data.blast_radius.systems.join(", ") || "—"}</div></Card>
          <Card title="Cross-system inconsistencies" className="md:col-span-3">{data.blast_radius.inconsistent.length ? <Table cols={["Node", "Issue"]} rows={data.blast_radius.inconsistent.map((x: any) => [x.label ?? x.key ?? x.id, <Badge key="i" v={x.attrs?.state ?? "INCONSISTENT"} />])} /> : <p className="text-sm text-slate-400">None detected in this subgraph.</p>}</Card>
        </div>
        <div className="h-[560px] rounded-lg border border-slate-200 bg-white">
          {g && g.n.length ? <ReactFlow nodes={g.n} edges={g.e} fitView proOptions={{ hideAttribution: true }}><Background /><Controls /></ReactFlow> : <p className="p-6 text-sm text-slate-400">The graph is empty. It fills as agents act on business objects.</p>}
        </div>
      </>}
    </div>
  );
}
