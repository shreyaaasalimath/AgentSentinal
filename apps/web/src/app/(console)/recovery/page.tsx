"use client";
import { useState } from "react";
import { api, useApi, ago, short } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Loading, Notice, PageHeader, Stat, Table, inputCls } from "@/components/ui";
import { OpTable } from "@/components/domain";

export default function Recovery() {
  const [view, setView] = useState("OPEN,IN_PROGRESS");
  const { data: d, error, reload } = useApi<any>(`/api/recovery?status=${view}`, 4000);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!d) return <Loading />;
  const c = d.classification;
  const run = (fn: () => Promise<any>) => async () => { setErr(null); try { await fn(); await reload(); } catch (e) { setErr(e); } };
  return (
    <div className="space-y-4">
      <PageHeader title="Recovery and reconciliation" subtitle="Every operation is classified by what actually happened at the provider. Unknown outcomes are looked up, never blindly retried. Irreversible effects are never reported as rolled back." />
      <div className="grid grid-cols-3 gap-3 md:grid-cols-6">
        <Stat label="Succeeded" value={c.succeeded} tone="good" /><Stat label="Failed" value={c.failed} /><Stat label="Unknown" value={c.unknown} tone={c.unknown ? "warn" : undefined} />
        <Stat label="Manual review" value={c.manual} tone={c.manual ? "bad" : undefined} /><Stat label="Compensated" value={c.compensated} /><Stat label="Compensation failed" value={c.compensation_failed} tone={c.compensation_failed ? "bad" : undefined} />
      </div>
      <ErrorNote e={err} />
      <Card title="Operations needing attention"><OpTable ops={d.unresolved_operations} /></Card>
      <Card title="Workflows in progress or repairing">
        <Table cols={["Workflow", "Kind", "State", "Steps", "Updated", ""]} rows={d.workflows.map((w: any) => [short(w.id), w.kind, <Badge key="s" v={w.state} />,
          <span key="st" className="text-xs">{Object.entries(w.steps).map(([k, v]: any) => `${k}:${v.status}`).join(" · ")}</span>, ago(w.updated_at),
          <Btn key="r" onClick={run(() => api(`/api/workflows/${w.id}/repair`, { body: {} }))}>Repair</Btn>])} empty="No workflows in flight." />
      </Card>
      <Card title="Recovery items" actions={<select className={inputCls + " w-40"} value={view} onChange={(e) => setView(e.target.value)}><option value="OPEN,IN_PROGRESS">Open</option><option value="RESOLVED">Resolved</option></select>}>
        <Table cols={["Kind", "Severity", "Summary", "Operation", "Status", "Resolution", "Created"]} rows={d.items.map((i: any) => [i.kind, <Badge key="v" v={i.severity} />, i.summary,
          i.operation_id ? <A key="o" href={`/operations/${i.operation_id}`}>{short(i.operation_id)}</A> : "—", <Badge key="s" v={i.status} />, i.resolution || "—", ago(i.created_at)])} empty="Nothing in this view." />
      </Card>
      {d.dead_letter_jobs.length > 0 && <Card title="Dead-letter jobs"><Table cols={["Job", "Kind", "Attempts", "Last error"]} rows={d.dead_letter_jobs.map((j: any) => [short(j.id), j.kind, j.attempts, j.last_error])} /></Card>}
      <Card title="Compensate a committed reversible operation">
        <CompForm reason={reason} setReason={setReason} run={run} />
      </Card>
      <Notice>Compensation runs the declared inverse action (for example, re-opening a ticket or sending a correction notice). A refund that reached the customer cannot be reversed by AgentSentinel; it is recorded as irreversible and escalated instead.</Notice>
    </div>
  );
}

function CompForm({ reason, setReason, run }: { reason: string; setReason: (s: string) => void; run: (fn: () => Promise<any>) => () => Promise<void> }) {
  const [op, setOp] = useState("");
  return <div className="flex flex-wrap gap-2"><input className={inputCls + " max-w-xs"} placeholder="Operation id" value={op} onChange={(e) => setOp(e.target.value)} />
    <input className={inputCls + " max-w-sm"} placeholder="Reason" value={reason} onChange={(e) => setReason(e.target.value)} />
    <Btn disabled={!op || reason.length < 3} onClick={run(() => api(`/api/operations/${op}/compensate`, { body: { reason } }))}>Request compensation</Btn></div>;
}
