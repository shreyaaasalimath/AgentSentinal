"use client";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApi, money } from "@/lib/api";
import { Card, ErrorNote, Loading, Notice, PageHeader, Stat, Table, Badge } from "@/components/ui";

const ms = (v: any) => (v == null ? "—" : `${Number(v).toFixed(1)} ms`);

const OUTCOME_COLORS: Record<string, string> = { ALLOW: "#059669", DENY: "#e11d48", REQUIRE_APPROVAL: "#d97706", HOLD: "#64748b", REQUIRE_RECONCILIATION: "#ea580c" };

export default function Dashboard() {
  const { data: d, error } = useApi<any>("/api/dashboard?hours=24", 10000);
  if (error) return <ErrorNote e={error} />;
  if (!d) return <Loading />;
  const cur = d.currency;
  const outcomes = Object.keys(OUTCOME_COLORS).filter((k) => d.series.some((s: any) => s[k]));
  const series = d.series.map((s: any) => ({ ...s, hour: new Date(s.hour).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) }));
  const l = d.latency || {};
  return (
    <div className="space-y-6">
      <PageHeader title="Overview" subtitle={`Last ${d.window_hours} hours. Mode: ${d.mode}. Refreshes every 10 seconds.`} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-6">
        <Stat label="Active agents" value={d.active_agents} />
        <Stat label="Governed operations" value={d.governed_operations} />
        <Stat label="Allowed" value={d.allowed} tone="good" />
        <Stat label="Blocked" value={d.blocked} tone={d.blocked ? "bad" : undefined} />
        <Stat label="Pending approvals" value={d.pending_approvals} tone={d.pending_approvals ? "warn" : undefined} />
        <Stat label="Unknown outcomes" value={d.unknown_outcomes} tone={d.unknown_outcomes ? "warn" : undefined} hint="awaiting reconciliation" />
        <Stat label="Verified financial effects" value={money(d.verified_financial_effects_minor, cur)} hint="provider-confirmed" />
        <Stat label="Reserved exposure" value={money(d.reserved_exposure_minor, cur)} hint="held, not yet committed" />
        <Stat label="Duplicates prevented" value={d.duplicates_prevented} hint="repeat requests absorbed" />
        <Stat label="Reconciled unknowns" value={d.reconciled_unknown_outcomes} />
        <Stat label="Policy violations" value={d.policy_violations} />
        <Stat label="Decision p95" value={ms(l.decision_total_p95_ms)} hint={`policy evaluation p95 ${ms(l.policy_eval_p95_ms)}`} />
      </div>
      <Card title="Decisions per hour">
        {series.length === 0 ? <p className="text-sm text-slate-400">No decisions in this window yet.</p> : (
          <div style={{ height: 260 }}>
            <ResponsiveContainer>
              <BarChart data={series}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="hour" fontSize={11} /><YAxis allowDecimals={false} fontSize={11} /><Tooltip /><Legend />
                {outcomes.map((o) => <Bar key={o} dataKey={o} stackId="a" fill={OUTCOME_COLORS[o]} maxBarSize={56} />)}</BarChart>
            </ResponsiveContainer>
          </div>)}
      </Card>
      <div className="grid gap-4 md:grid-cols-3">
        <Card title="Operations by state"><Table cols={["State", "Count"]} rows={Object.entries(d.operations_by_state).map(([k, v]) => [<Badge key={k} v={k} />, String(v)])} /></Card>
        <Card title="Decisions by outcome"><Table cols={["Outcome", "Count"]} rows={Object.entries(d.decisions_by_outcome).map(([k, v]) => [<Badge key={k} v={k} />, String(v)])} /></Card>
        <Card title="Latency (measured, this window)"><Table cols={["Stage", "p50", "p95"]} rows={[
          ["Policy evaluation", l.policy_eval_p50_ms, l.policy_eval_p95_ms], ["Decision total", l.decision_total_p50_ms, l.decision_total_p95_ms],
          ["Provider call", l.provider_call_p50_ms, l.provider_call_p95_ms]].map(([a, b, c]) => [a, ms(b), ms(c)])} /></Card>
      </div>
      <Notice>{d.note}</Notice>
    </div>
  );
}
