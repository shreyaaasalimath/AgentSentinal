"use client";
import { useState } from "react";
import { useApi, money, ago, short } from "@/lib/api";
import { A, Badge, Card, ErrorNote, Loading, PageHeader, Table, inputCls } from "@/components/ui";

export default function Approvals() {
  const [status, setStatus] = useState("PENDING,ESCALATED");
  const { data, error } = useApi<any[]>(`/api/approvals?status=${status}`, 5000);
  return (
    <div>
      <PageHeader title="Approvals" subtitle="Actions that policy routed to a human. An approval is bound to the exact payload, policy version and resource state it was requested for." />
      <select className={inputCls + " mb-3 max-w-xs"} value={status} onChange={(e) => setStatus(e.target.value)}>
        <option value="PENDING,ESCALATED">Pending</option><option value="APPROVED,EXECUTED">Approved</option><option value="REJECTED,EXPIRED,INVALIDATED,REVISION_REQUESTED">Closed</option>
      </select>
      {error ? <ErrorNote e={error} /> : !data ? <Loading /> : (
        <Card><Table cols={["Approval", "Action", "Target", "Amount", "Agent", "Required role", "Status", "Expires", "Requested"]} rows={data.map((a) => [
          <A key="a" href={`/approvals/${a.id}`}>{short(a.id)}</A>, a.operation.action_type, <span key="t" className="font-mono text-xs">{a.operation.target_id}</span>,
          money(a.operation.amount_minor, a.operation.currency), a.agent_name, a.required_role, <Badge key="s" v={a.status} />,
          a.expires_at ? new Date(a.expires_at).toLocaleTimeString() : "—", ago(a.created_at)])} empty="No approvals in this view." /></Card>)}
    </div>
  );
}
