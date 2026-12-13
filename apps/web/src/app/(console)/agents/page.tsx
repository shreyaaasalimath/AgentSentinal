"use client";
import { useState } from "react";
import { api, useApi, money, short } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Field, Loading, PageHeader, Table, inputCls } from "@/components/ui";

const TOOLS = ["payment.refund", "order.get", "customer.get", "payment.get", "ticket.get", "crm.update_customer", "support.update_ticket", "notification.send", "subscription.cancel"];

export default function Agents() {
  const { data, error, reload } = useApi<any[]>("/api/agents", 8000);
  const [open, setOpen] = useState(false);
  const [f, setF] = useState({ name: "", purpose: "", owner_service: "", per: "1000", daily: "3000", monthly: "30000", tools: ["payment.refund", "order.get"] as string[] });
  const [err, setErr] = useState<unknown>(null);
  return (
    <div className="space-y-4">
      <PageHeader title="Agents" subtitle="Each agent has its own identity, owner, tool grants and spending limits. Suspending or revoking takes effect on the next request." actions={<Btn kind="primary" onClick={() => setOpen(!open)}>Register agent</Btn>} />
      {open && <Card title="Register agent">
        <form className="grid grid-cols-3 gap-2" onSubmit={async (e) => { e.preventDefault(); setErr(null); try {
          await api("/api/agents", { body: { name: f.name, purpose: f.purpose, owner_service: f.owner_service || null, approved_tools: f.tools,
            per_action_limit_minor: Math.round(+f.per * 100), daily_limit_minor: Math.round(+f.daily * 100), monthly_limit_minor: Math.round(+f.monthly * 100) } });
          setOpen(false); reload(); } catch (x) { setErr(x); } }}>
          <Field label="Name"><input className={inputCls} value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></Field>
          <Field label="Owner service"><input className={inputCls} value={f.owner_service} onChange={(e) => setF({ ...f, owner_service: e.target.value })} /></Field>
          <Field label="Purpose"><input className={inputCls} value={f.purpose} onChange={(e) => setF({ ...f, purpose: e.target.value })} /></Field>
          <Field label="Per action limit"><input className={inputCls} value={f.per} onChange={(e) => setF({ ...f, per: e.target.value })} /></Field>
          <Field label="Daily limit"><input className={inputCls} value={f.daily} onChange={(e) => setF({ ...f, daily: e.target.value })} /></Field>
          <Field label="Monthly limit"><input className={inputCls} value={f.monthly} onChange={(e) => setF({ ...f, monthly: e.target.value })} /></Field>
          <div className="col-span-3 flex flex-wrap gap-3 text-sm">{TOOLS.map((t) => <label key={t} className="flex items-center gap-1"><input type="checkbox" checked={f.tools.includes(t)}
            onChange={(e) => setF({ ...f, tools: e.target.checked ? [...f.tools, t] : f.tools.filter((x) => x !== t) })} />{t}</label>)}</div>
          <div className="col-span-3"><Btn type="submit" kind="primary">Create</Btn></div>
        </form><ErrorNote e={err} /></Card>}
      {error ? <ErrorNote e={error} /> : !data ? <Loading /> : (
        <Card><Table cols={["Agent", "Owner", "Environment", "Tools", "Per action", "Daily", "Risk", "Ops", "Status"]} rows={data.map((a) => [
          <A key="a" href={`/agents/${a.id}`}>{a.name}</A>, a.owner_service || short(a.owner_user_id), a.environment, <span key="t" className="text-xs">{a.approved_tools.join(", ")}</span>,
          money(a.per_action_limit_minor, a.currency), money(a.daily_limit_minor, a.currency), a.risk_score, a.operations, <Badge key="s" v={a.status} />])} /></Card>)}
    </div>
  );
}
