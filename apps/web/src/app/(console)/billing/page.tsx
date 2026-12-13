"use client";
import { useState } from "react";
import { api, useApi, money } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Loading, Notice, PageHeader, Stat, Table } from "@/components/ui";
import { useMe } from "@/components/Shell";

export default function Billing() {
  const me = useMe();
  const { data: b, error, reload } = useApi<any>("/api/billing");
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!b) return <Loading />;
  const u = b.usage;
  return (
    <div className="space-y-4">
      <PageHeader title="Billing" subtitle={`Period ${b.period}. Billing provider: ${b.billing_provider}.`} actions={<Badge v={b.subscription.status} />} />
      <Notice>{b.note}</Notice>
      <ErrorNote e={err} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Plan" value={b.plans[b.plan]?.name} />
        <Stat label="Governed decisions" value={u.decisions} />
        <Stat label="Governed operations" value={u.governed_operations} />
        <Stat label="Reconciled unknown outcomes" value={u.reconciled_unknown} />
        <Stat label="Estimated invoice" value={money(b.estimated_invoice_minor, b.currency)} hint="test mode, not charged" />
      </div>
      <div className="grid gap-4 md:grid-cols-4">
        {Object.entries(b.plans).map(([k, p]: any) => (
          <Card key={k} title={p.name} className={k === b.plan ? "ring-2 ring-slate-900" : ""}>
            <div className="text-2xl font-semibold">{k === "enterprise" ? `from ${money(p.price_minor, "USD")}` : money(p.price_minor, "USD")}<span className="text-sm font-normal text-slate-500">/mo</span></div>
            <div className="mt-1 text-xs text-slate-500">{p.included_governed_actions != null ? `${p.included_governed_actions.toLocaleString()} governed actions` : "Custom volume"} · {p.agents != null ? `${p.agents} agents` : "unlimited agents"}
              {p.overage_per_1000_minor ? ` · ${money(p.overage_per_1000_minor, "USD")} per extra 1,000` : ""}</div>
            <ul className="mt-2 list-disc pl-4 text-xs text-slate-600">{p.features.map((f: string) => <li key={f}>{f}</li>)}</ul>
            {p.note && <p className="mt-1 text-xs text-slate-400">{p.note}</p>}
            <div className="mt-3">{k === b.plan ? <Badge v="CURRENT" /> : <Btn disabled={me?.role !== "owner"} onClick={async () => { setErr(null); try { await api("/api/billing/plan", { body: { plan: k } }); reload(); } catch (e) { setErr(e); } }}>Switch (test mode)</Btn>}</div>
          </Card>))}
      </div>
      <Card title="Invoices" actions={<Btn onClick={async () => { setErr(null); try { await api("/api/billing/invoices/preview", { body: {} }); reload(); } catch (e) { setErr(e); } }}>Generate test invoice</Btn>}>
        <Table cols={["Period", "Amount", "Status", "Lines"]} rows={b.invoices.map((i: any) => [i.period, money(i.amount_minor, i.currency), <Badge key="s" v={i.status} />, <span key="l" className="text-xs">{(i.lines || []).map((l: any) => `${l.label ?? l.description}: ${money(l.amount_minor, i.currency)}`).join(" · ")}</span>])} empty="No invoices yet." />
      </Card>
    </div>
  );
}
