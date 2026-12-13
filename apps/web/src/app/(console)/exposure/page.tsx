"use client";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApi, money } from "@/lib/api";
import { Card, ErrorNote, Loading, PageHeader, Table } from "@/components/ui";

function Meter({ used, reserved, limit }: { used: number; reserved: number; limit: number }) {
  const u = Math.min(100, (used / Math.max(limit, 1)) * 100), r = Math.min(100 - u, (reserved / Math.max(limit, 1)) * 100);
  return <div className="flex h-2 w-40 overflow-hidden rounded bg-slate-100"><div className="bg-slate-700" style={{ width: `${u}%` }} /><div className="bg-amber-400" style={{ width: `${r}%` }} /></div>;
}

export default function Exposure() {
  const { data: b, error } = useApi<any[]>("/api/budgets", 5000);
  const { data: e } = useApi<any>("/api/exposure", 10000);
  if (error) return <ErrorNote e={error} />;
  if (!b || !e) return <Loading />;
  const cur = e.currency;
  return (
    <div className="space-y-4">
      <PageHeader title="Exposure and budgets" subtitle="Budgets are enforced with atomic reservations in the database. Reserved money is held while an action is in flight and released only when the provider outcome is known." />
      <Card title="Budget counters (current windows)">
        <Table cols={["Scope", "Window", "Committed", "Reserved", "Limit", "Usage"]} rows={b.map((x) => [`${x.scope_type} · ${x.scope_label ?? x.scope_id.slice(0, 8)}`, x.window_key,
          money(x.committed_minor, x.currency), money(x.reserved_minor, x.currency), money(x.limit_minor, x.currency), <Meter key="m" used={x.committed_minor} reserved={x.reserved_minor} limit={x.limit_minor} />])} empty="No budget activity yet." />
        <p className="mt-2 text-xs text-slate-500">Dark: committed (provider-verified). Amber: reserved (in flight or awaiting reconciliation).</p>
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Requested financial amounts per day, by outcome">
          <div style={{ height: 220 }}><ResponsiveContainer><BarChart data={e.daily.map((d: any) => Object.fromEntries(Object.entries(d).map(([k, v]) => [k, k === "day" ? v : Number(v) / 100])))}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="day" fontSize={10} /><YAxis fontSize={10} /><Tooltip formatter={(v: any) => money(Math.round(Number(v) * 100), cur)} /><Legend />
            {[["verified", "#0369a1"], ["reserved", "#f59e0b"], ["awaiting_approval", "#a855f7"], ["unknown", "#ea580c"], ["blocked", "#e11d48"]].map(([k, c]) => <Bar key={k} dataKey={k} stackId="a" fill={c} />)}</BarChart></ResponsiveContainer></div>
          <p className="mt-1 text-xs text-slate-500">“Blocked” is the amount agents requested that policy denied. It is prevented exposure, not recovered revenue.</p>
        </Card>
        <Card title="By agent and state"><Table cols={["Agent", "Operations", "Committed"]} rows={e.by_agent.map((r: any) => [r.agent, r.count, money(r.COMMITTED ?? 0, cur)])} /></Card>
      </div>
    </div>
  );
}
