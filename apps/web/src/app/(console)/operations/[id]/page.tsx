"use client";
import { use, useState } from "react";
import { api, useApi, money, short } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Json, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";
import { DecisionView, OpTable, SimulationView, Timeline, WorkflowSteps } from "@/components/domain";

export default function OperationDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: d, error, reload } = useApi<any>(`/api/operations/${id}`, 4000);
  const [err, setErr] = useState<unknown>(null);
  const [note, setNote] = useState("");
  if (error) return <ErrorNote e={error} />;
  if (!d) return <Loading />;
  const o = d.operation;
  const act = (path: string, body: unknown = {}) => async () => { setErr(null); try { await api(path, { body }); await reload(); } catch (e) { setErr(e); } };
  const unknown = ["OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED"].includes(o.state);
  return (
    <div className="space-y-4">
      <PageHeader title={`${o.action_type} · ${short(o.id)}`} subtitle={`Logical key ${o.logical_key}`} actions={<Badge v={o.state} />} />
      <ErrorNote e={err} />
      {unknown && (
        <Card title="Outcome needs reconciliation">
          <p className="mb-2 text-sm text-slate-600">The provider outcome is not known. AgentSentinel will not re-send blindly. Look the operation up at the provider, or record what you verified there.</p>
          <div className="flex flex-wrap items-center gap-2">
            <Btn onClick={act(`/api/operations/${o.id}/reconcile-now`)}>Reconcile now</Btn>
            <input className={inputCls + " max-w-sm"} placeholder="Note (what you checked at the provider)" value={note} onChange={(e) => setNote(e.target.value)} />
            <Btn kind="primary" disabled={note.length < 3} onClick={act(`/api/operations/${o.id}/manual-reconcile`, { resolution: "confirmed_succeeded", note })}>Confirmed it succeeded</Btn>
            <Btn kind="danger" disabled={note.length < 3} onClick={act(`/api/operations/${o.id}/manual-reconcile`, { resolution: "confirmed_not_executed", note })}>Confirmed it did not run</Btn>
          </div>
        </Card>)}
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Action">
          <dl className="grid grid-cols-3 gap-y-1 text-sm">
            <dt className="text-slate-500">Agent</dt><dd className="col-span-2"><A href={`/agents/${d.agent.id}`}>{d.agent.name}</A> <Badge v={d.agent.status} /></dd>
            <dt className="text-slate-500">Target</dt><dd className="col-span-2 font-mono text-xs">{o.target_type}:{o.target_id}</dd>
            <dt className="text-slate-500">Amount</dt><dd className="col-span-2">{money(o.amount_minor, o.currency)}</dd>
            <dt className="text-slate-500">Connector</dt><dd className="col-span-2">{o.connector}</dd>
            <dt className="text-slate-500">Reversibility</dt><dd className="col-span-2">{o.reversibility}</dd>
            <dt className="text-slate-500">Requests</dt><dd className="col-span-2">{o.request_count} (same logical operation)</dd>
            <dt className="text-slate-500">Provider ref</dt><dd className="col-span-2 font-mono text-xs">{o.provider_ref || "—"}</dd>
            <dt className="text-slate-500">Idempotency key</dt><dd className="col-span-2 font-mono text-xs">{o.provider_idempotency_key || "—"}</dd>
            <dt className="text-slate-500">Intent</dt><dd className="col-span-2">{d.intent ? <A href={`/intents/${d.intent.id}`}>{d.intent.objective}</A> : "none"}</dd>
            {o.failure_code && <><dt className="text-slate-500">Failure</dt><dd className="col-span-2 text-rose-700">{o.failure_code} {o.failure_detail}</dd></>}
          </dl>
        </Card>
        <Card title="Decision"><DecisionView d={d.decision} />
          {d.approval && <div className="mt-3 text-sm">Approval: <A href={`/approvals/${d.approval.id}`}>{short(d.approval.id)}</A> <Badge v={d.approval.status} /></div>}</Card>
        <Card title="Budget reservation">
          {d.reservation ? <><div className="mb-2 text-sm">{money(d.reservation.amount_minor, d.reservation.currency)} <Badge v={d.reservation.status} /></div>
            <Table cols={["Scope", "Amount"]} rows={d.reservation.counters.map((c: any) => [c.scope, money(c.amount, d.reservation.currency)])} /></> : <p className="text-sm text-slate-400">No reservation (non-financial or not authorized).</p>}
        </Card>
      </div>
      {d.workflow && <Card title="Cross-system workflow" actions={<div className="flex gap-2">
        <Btn onClick={act(`/api/workflows/${d.workflow.id}/repair`)}>Repair failed steps</Btn>
        <Btn onClick={act(`/api/workflows/${d.workflow.id}/pause`, { paused: !d.workflow.paused })}>{d.workflow.paused ? "Resume" : "Pause"}</Btn></div>}>
        <WorkflowSteps wf={d.workflow} />
        {d.children.length > 0 && <div className="mt-3"><OpTable ops={d.children} /></div>}
      </Card>}
      <Card title="Impact simulation"><SimulationView r={d.simulation?.result} /></Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="State transitions"><Timeline items={d.transitions} /></Card>
        <Card title="Evidence ledger events"><Timeline items={d.ledger} /></Card>
      </div>
      <Card title="Provider execution attempts">
        <Table cols={["#", "Kind", "Status", "Error", "Idempotency key", "Response"]} rows={d.attempts.map((a: any) => [a.attempt_no, a.kind, <Badge key="s" v={a.status} />, a.error_class || "—",
          <span key="k" className="font-mono text-xs">{a.provider_idempotency_key}</span>, <details key="r"><summary className="cursor-pointer text-xs text-sky-700">view</summary><Json v={a.response} max={200} /></details>])} empty="No provider calls." />
      </Card>
      {d.recovery.length > 0 && <Card title="Recovery items"><Table cols={["Kind", "Status", "Summary", "Resolution"]} rows={d.recovery.map((r: any) => [r.kind, <Badge key="s" v={r.status} />, r.summary, r.resolution || "—"])} /></Card>}
      {o.state === "COMMITTED" && o.reversibility !== "irreversible" && <Notice>This action is reversible. Compensation can be requested from the recovery queue.</Notice>}
    </div>
  );
}
