"use client";
import { use, useState } from "react";
import { api, useApi, money, short } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Loading, Notice, PageHeader, inputCls } from "@/components/ui";
import { DecisionView, SimulationView } from "@/components/domain";
import { useMe } from "@/components/Shell";

export default function ApprovalDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const me = useMe();
  const { data: d, error, reload } = useApi<any>(`/api/approvals/${id}`, 5000);
  const [note, setNote] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [result, setResult] = useState<any>(null);
  if (error) return <ErrorNote e={error} />;
  if (!d) return <Loading />;
  const a = d.approval, o = d.operation;
  const open = ["PENDING", "ESCALATED"].includes(a.status);
  const decide = (action: string) => async () => { setErr(null); try { setResult(await api(`/api/approvals/${id}/decision`, { body: { action, note: note || null } })); await reload(); } catch (e) { setErr(e); } };
  return (
    <div className="space-y-4">
      <PageHeader title={`Approve ${o.action_type} of ${money(o.amount_minor, o.currency)}?`} subtitle={`Requested by agent ${d.agent.name}. Operation ${short(o.id)}.`} actions={<Badge v={a.status} />} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="What exactly is being approved" className="lg:col-span-2">
          <dl className="grid grid-cols-4 gap-y-1 text-sm">
            <dt className="text-slate-500">Target</dt><dd className="col-span-3 font-mono text-xs">{o.target_type}:{o.target_id}</dd>
            <dt className="text-slate-500">Amount</dt><dd className="col-span-3">{money(o.amount_minor, o.currency)}</dd>
            <dt className="text-slate-500">Reason</dt><dd className="col-span-3">{o.params?.reason}</dd>
            <dt className="text-slate-500">Payload digest</dt><dd className="col-span-3 font-mono text-xs">{a.payload_digest}</dd>
            <dt className="text-slate-500">State digest</dt><dd className="col-span-3 font-mono text-xs">{a.state_digest}</dd>
            <dt className="text-slate-500">Policy version</dt><dd className="col-span-3 font-mono text-xs">{short(a.policy_version_id)}</dd>
            <dt className="text-slate-500">Required role</dt><dd className="col-span-3">{a.required_role}</dd>
            <dt className="text-slate-500">Expires</dt><dd className="col-span-3">{a.expires_at ? new Date(a.expires_at).toLocaleString() : "—"}</dd>
            <dt className="text-slate-500">Evidence age</dt><dd className="col-span-3">{d.evidence_age_s != null ? `${d.evidence_age_s}s at load` : "—"}</dd>
            <dt className="text-slate-500">Intent</dt><dd className="col-span-3">{d.intent ? <A href={`/intents/${d.intent.id}`}>{d.intent.objective} (max {money(d.intent.max_amount_minor, d.intent.currency)})</A> : "none"}</dd>
          </dl>
          <Notice>If the agent changes the payload, or the payment changes before execution, this approval is invalidated and a new one is required. You cannot approve an action you requested yourself.</Notice>
        </Card>
        <Card title="Why it needs approval"><DecisionView d={d.decision} /></Card>
      </div>
      <Card title="Predicted impact"><SimulationView r={d.simulation?.result} /></Card>
      {open ? (
        <Card title={`Decide as ${me?.user.email} (${me?.role})`}>
          <input className={inputCls + " mb-2"} placeholder="Note (optional, recorded in the evidence ledger)" value={note} onChange={(e) => setNote(e.target.value)} />
          <div className="flex gap-2">
            <Btn kind="primary" onClick={decide("approve")}>Approve</Btn><Btn kind="danger" onClick={decide("reject")}>Reject</Btn>
            <Btn onClick={decide("request_revision")}>Request revision</Btn><Btn onClick={decide("escalate")}>Escalate to owner</Btn>
          </div>
        </Card>) : <Notice>Decided: {a.status}{a.decided_by ? ` by ${a.decided_by}` : ""}{a.decision_note ? `. Note: ${a.decision_note}` : ""}{a.invalidated_reason ? ` (${a.invalidated_reason})` : ""}</Notice>}
      <ErrorNote e={err} />
      {result && <Notice>Recorded: {result.status}{result.reason ? ` (${result.reason})` : ""}{result.operation_state ? `. Operation is now ${result.operation_state}` : ""}.</Notice>}
    </div>
  );
}
