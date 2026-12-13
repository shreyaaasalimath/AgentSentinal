"use client";
import { use, useState } from "react";
import { api, useApi, money } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Loading, PageHeader } from "@/components/ui";
import { OpTable } from "@/components/domain";

export default function IntentDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: d, error, reload } = useApi<any>(`/api/intents/${id}`, 5000);
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!d) return <Loading />;
  const i = d.intent ?? d;
  const ops = d.operations ?? [];
  return (
    <div className="space-y-4">
      <PageHeader title={`Intent: ${i.objective}`} subtitle={i.description} actions={<><Badge v={i.status} />
        {i.status === "active" && <Btn kind="danger" onClick={async () => { try { await api(`/api/intents/${id}/cancel`, { body: {} }); reload(); } catch (e) { setErr(e); } }}>Cancel intent</Btn>}</>} />
      <ErrorNote e={err} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Scope">
          <dl className="grid grid-cols-3 gap-y-1 text-sm">
            <dt className="text-slate-500">Principal</dt><dd className="col-span-2">{i.principal_type}:{i.principal_id}</dd>
            <dt className="text-slate-500">Customer / order</dt><dd className="col-span-2">{i.customer_ref || "—"} / {i.order_ref || "—"}</dd>
            <dt className="text-slate-500">Max amount</dt><dd className="col-span-2">{money(i.max_amount_minor, i.currency)}</dd>
            <dt className="text-slate-500">Max operations</dt><dd className="col-span-2">{i.max_operations}</dd>
            <dt className="text-slate-500">Expires</dt><dd className="col-span-2">{new Date(i.expires_at).toLocaleString()}</dd>
          </dl>
        </Card>
        <Card title="Allowed and forbidden">
          <div className="text-sm"><div className="mb-1 text-xs text-slate-500">Allowed actions</div><div className="flex flex-wrap gap-1">{i.allowed_actions.map((a: string) => <span key={a} className="rounded bg-emerald-50 px-1.5 text-xs text-emerald-800">{a}</span>)}</div>
            <div className="mb-1 mt-2 text-xs text-slate-500">Forbidden actions</div><div className="flex flex-wrap gap-1">{i.forbidden_actions.map((a: string) => <span key={a} className="rounded bg-rose-50 px-1.5 text-xs text-rose-800">{a}</span>)}</div>
            <div className="mb-1 mt-2 text-xs text-slate-500">Completion conditions</div><div>{i.completion_conditions.join(", ")}</div>
            {i.source_text && <><div className="mb-1 mt-2 text-xs text-slate-500">Source text (untrusted)</div><blockquote className="border-l-2 border-slate-200 pl-2 text-xs text-slate-600">{i.source_text}</blockquote></>}</div>
        </Card>
      </div>
      {Array.isArray(ops) && <Card title="Operations under this intent"><OpTable ops={ops} /></Card>}
    </div>
  );
}
