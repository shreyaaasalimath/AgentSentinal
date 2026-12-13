"use client";
import { useState } from "react";
import { useApi, money, ago, short } from "@/lib/api";
import { A, Badge, Card, ErrorNote, Loading, PageHeader, Table, inputCls } from "@/components/ui";

const STATES = ["", "PENDING_APPROVAL", "EXECUTING", "COMMITTED", "OUTCOME_UNKNOWN", "MANUAL_RECONCILIATION_REQUIRED", "DENIED", "FAILED", "CANCELLED", "COMPENSATED"];

export default function Operations() {
  const [state, setState] = useState("");
  const [q, setQ] = useState("");
  const qs = new URLSearchParams({ limit: "100", ...(state ? { state } : {}), ...(q ? { q } : {}) }).toString();
  const { data, error } = useApi<any>(`/api/operations?${qs}`, 5000);
  return (
    <div>
      <PageHeader title="Operations" subtitle="Every consequential action an agent proposed, with its decision and current state." />
      <div className="mb-3 flex gap-2">
        <select className={inputCls + " max-w-xs"} value={state} onChange={(e) => setState(e.target.value)}>{STATES.map((s) => <option key={s} value={s}>{s || "All states"}</option>)}</select>
        <input className={inputCls + " max-w-xs"} placeholder="Search target or key" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <ErrorNote e={error} />
      {!data ? <Loading /> : (
        <Card title={`${data.total} operations`}>
          <Table cols={["Operation", "Action", "Target", "Amount", "Agent", "State", "Created"]} rows={data.items.map((o: any) => [
            <A key="a" href={`/operations/${o.id}`}>{short(o.id)}</A>, o.action_type, <span key="t" className="font-mono text-xs">{o.target_id}</span>,
            o.amount_minor ? money(o.amount_minor, o.currency) : "—", o.agent_name, <Badge key="s" v={o.state} />, ago(o.created_at)])} />
        </Card>)}
    </div>
  );
}
