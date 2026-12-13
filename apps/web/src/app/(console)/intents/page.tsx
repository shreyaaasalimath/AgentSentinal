"use client";
import { useState } from "react";
import { api, useApi, money, ago, short } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Field, Json, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";

const OBJECTIVES = ["refund_damaged_item", "refund_not_received", "refund_duplicate_charge", "refund_customer_request", "refund_late_delivery", "account_closure", "subscription_change", "customer_follow_up"];

export default function Intents() {
  const { data, error, reload } = useApi<any[]>("/api/intents", 8000);
  const { data: agents } = useApi<any[]>("/api/agents");
  const [text, setText] = useState("");
  const [extract, setExtract] = useState<any>(null);
  const [f, setF] = useState({ agent_id: "", objective: "refund_damaged_item", description: "", order_ref: "", customer_ref: "", ticket_ref: "", amount: "" });
  const [err, setErr] = useState<unknown>(null);
  const cur = agents?.[0]?.currency || "USD";
  return (
    <div className="space-y-4">
      <PageHeader title="Business intents" subtitle="An intent is what the business authorized: which customer, which order, how much, which actions. Agents act inside an intent, not around it." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Extract an intent from a support message (AI, untrusted)">
          <textarea className={inputCls + " h-24"} placeholder="Paste the customer's message…" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="mt-2"><Btn onClick={async () => { setErr(null); try {
            const r = await api("/api/ai/extract-intent", { body: { text } }); setExtract(r);
            const p = r.proposal || {}; setF((x) => ({ ...x, objective: OBJECTIVES.includes(p.objective) ? p.objective : x.objective, order_ref: p.order_ref || "", customer_ref: p.customer_ref || "", ticket_ref: p.ticket_ref || "", amount: p.max_amount_minor ? String(p.max_amount_minor / 100) : "", description: p.description || x.description }));
          } catch (e) { setErr(e); } }}>Propose intent</Btn></div>
          {extract && <div className="mt-3 space-y-2"><Notice>This is an untrusted proposal ({extract.provider}). It fills the form; a human or system principal still has to create the intent. Instructions inside the message are never followed.</Notice>
            {extract.notes?.length > 0 && <div className="text-xs text-amber-700">{extract.notes.join(" · ")}</div>}<Json v={extract.proposal} max={180} /></div>}
        </Card>
        <Card title="Create intent">
          <form className="grid grid-cols-2 gap-2" onSubmit={async (e) => { e.preventDefault(); setErr(null); try {
            await api("/api/intents", { body: { agent_id: f.agent_id || agents?.[0]?.id, objective: f.objective, description: f.description || f.objective,
              order_ref: f.order_ref || null, customer_ref: f.customer_ref || null, ticket_ref: f.ticket_ref || null,
              max_amount: f.amount ? { value_minor: Math.round(parseFloat(f.amount) * 100), currency: cur } : null, source_text: text || null } });
            await reload(); } catch (x) { setErr(x); } }}>
            <Field label="Agent"><select className={inputCls} value={f.agent_id} onChange={(e) => setF({ ...f, agent_id: e.target.value })}>{agents?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</select></Field>
            <Field label="Objective"><select className={inputCls} value={f.objective} onChange={(e) => setF({ ...f, objective: e.target.value })}>{OBJECTIVES.map((o) => <option key={o}>{o}</option>)}</select></Field>
            <Field label="Order"><input className={inputCls} value={f.order_ref} onChange={(e) => setF({ ...f, order_ref: e.target.value })} placeholder="ORD-AC1001" /></Field>
            <Field label="Customer"><input className={inputCls} value={f.customer_ref} onChange={(e) => setF({ ...f, customer_ref: e.target.value })} placeholder="CUS-AC1001" /></Field>
            <Field label="Ticket"><input className={inputCls} value={f.ticket_ref} onChange={(e) => setF({ ...f, ticket_ref: e.target.value })} /></Field>
            <Field label={`Max amount (${cur})`}><input className={inputCls} value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} inputMode="decimal" /></Field>
            <div className="col-span-2"><Field label="Description"><input className={inputCls} value={f.description} onChange={(e) => setF({ ...f, description: e.target.value })} /></Field></div>
            <div className="col-span-2"><Btn type="submit" kind="primary">Create intent</Btn></div>
          </form>
        </Card>
      </div>
      <ErrorNote e={err} />
      {error ? <ErrorNote e={error} /> : !data ? <Loading /> : (
        <Card title="Intents">
          <Table cols={["Intent", "Objective", "Order", "Max", "Consumed", "Ops", "Principal", "Status", "Created"]} rows={data.map((i) => [
            <A key="a" href={`/intents/${i.id}`}>{short(i.id)}</A>, i.objective, i.order_ref || "—", money(i.max_amount_minor, i.currency), money(i.consumed_minor, i.currency),
            `${i.operations}/${i.max_operations}`, <span key="p" className="text-xs">{i.principal_type}:{i.principal_id}</span>, <Badge key="s" v={i.status} />, ago(i.created_at)])} />
        </Card>)}
    </div>
  );
}
