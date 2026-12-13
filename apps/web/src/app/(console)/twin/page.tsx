"use client";
import { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, useApi, money, ago, short } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Field, Loading, Notice, PageHeader, Stat, Table, inputCls } from "@/components/ui";

function Metrics({ m, cur }: { m: any; cur: string }) {
  return (
    <dl className="grid grid-cols-2 gap-y-1 text-sm">
      <dt className="text-slate-500">Auto-allowed</dt><dd>{m.outcomes.ALLOW ?? 0}</dd>
      <dt className="text-slate-500">Sent to approval</dt><dd>{m.approval_queue_items} ({m.approval_workload_hours} h review)</dd>
      <dt className="text-slate-500">Denied</dt><dd>{m.outcomes.DENY ?? 0}</dd>
      <dt className="text-slate-500">Labelled-bad allowed unreviewed</dt><dd>{m.labelled_bad_allowed_without_review} of {m.labelled_bad_rows}</dd>
      <dt className="text-slate-500">Labelled-bad exposure allowed</dt><dd>{money(m.labelled_bad_exposure_allowed_minor, cur)}</dd>
      <dt className="text-slate-500">Legitimate blocked</dt><dd>{m.legitimate_blocked} of {m.legitimate_rows} ({m.false_positive_rate != null ? (m.false_positive_rate * 100).toFixed(2) : "—"}%)</dd>
    </dl>
  );
}

function Twin() {
  const sp = useSearchParams();
  const { data: ds } = useApi<any[]>("/api/twin/datasets");
  const { data: pol } = useApi<any>("/api/policies");
  const { data: runs, reload } = useApi<any[]>("/api/twin/runs");
  const [f, setF] = useState({ dataset_id: "", candidate_version_id: sp.get("candidate") || "", approval_grant_rate: "0.9", minutes_per_approval: "4" });
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  useEffect(() => {
    if (ds?.length && !f.dataset_id) setF((x) => ({ ...x, dataset_id: ds[0].id }));
    if (pol && !f.candidate_version_id) { const c = pol.versions.find((v: any) => v.id !== pol.active_version_id); if (c) setF((x) => ({ ...x, candidate_version_id: c.id })); }
  }, [ds, pol, f.dataset_id, f.candidate_version_id]);
  if (!ds || !pol) return <Loading />;
  const cur = "USD";
  const chart = res ? ["ALLOW", "REQUIRE_APPROVAL", "DENY", "HOLD"].map((o) => ({ outcome: o, baseline: res.baseline.metrics.outcomes[o] ?? 0, candidate: res.candidate.metrics.outcomes[o] ?? 0 })) : [];
  return (
    <div className="space-y-4">
      <PageHeader title="Policy digital twin" subtitle="Replay a historical dataset against the active policy and a candidate, with the same cumulative budget rules. Nothing is executed." />
      <Card title="Run">
        <div className="grid grid-cols-4 gap-2">
          <Field label="Dataset"><select className={inputCls} value={f.dataset_id} onChange={(e) => setF({ ...f, dataset_id: e.target.value })}>{ds.map((d) => <option key={d.id} value={d.id}>{d.name} ({d.row_count} rows{d.synthetic ? ", synthetic" : ""})</option>)}</select></Field>
          <Field label="Candidate policy"><select className={inputCls} value={f.candidate_version_id} onChange={(e) => setF({ ...f, candidate_version_id: e.target.value })}>{pol.versions.map((v: any) => <option key={v.id} value={v.id}>v{v.version} {v.name} ({v.status})</option>)}</select></Field>
          <Field label="Approval grant rate" hint="Share of approvals a human would grant"><input className={inputCls} value={f.approval_grant_rate} onChange={(e) => setF({ ...f, approval_grant_rate: e.target.value })} /></Field>
          <Field label="Minutes per approval"><input className={inputCls} value={f.minutes_per_approval} onChange={(e) => setF({ ...f, minutes_per_approval: e.target.value })} /></Field>
        </div>
        <div className="mt-3"><Btn kind="primary" onClick={async () => { setErr(null); try {
          setRes(await api("/api/twin/runs", { body: { dataset_id: f.dataset_id, candidate_version_id: f.candidate_version_id, approval_grant_rate: +f.approval_grant_rate, minutes_per_approval: +f.minutes_per_approval } })); reload();
        } catch (e) { setErr(e); } }}>Run twin</Btn></div>
        <ErrorNote e={err} />
      </Card>
      {res && <>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <Stat label="Decisions changed" value={res.comparison.changed_decisions} />
          <Stat label="Δ auto-allowed" value={res.comparison.delta.allowed} />
          <Stat label="Δ approval workload" value={`${res.comparison.delta.approval_workload_hours} h`} />
          <Stat label="Δ labelled-bad exposure allowed" value={money(res.comparison.delta.labelled_bad_exposure_allowed_minor, cur)} />
          <Stat label="Δ legitimate blocked" value={res.comparison.delta.legitimate_blocked} />
        </div>
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title={`Baseline v${res.baseline.policy.version ?? "—"}`}><Metrics m={res.baseline.metrics} cur={cur} /></Card>
          <Card title={`Candidate v${res.candidate.policy.version}`}><Metrics m={res.candidate.metrics} cur={cur} /></Card>
          <Card title="Outcomes"><div style={{ height: 200 }}><ResponsiveContainer><BarChart data={chart}><CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" /><XAxis dataKey="outcome" fontSize={10} /><YAxis fontSize={10} /><Tooltip /><Legend /><Bar dataKey="baseline" fill="#94a3b8" /><Bar dataKey="candidate" fill="#0369a1" /></BarChart></ResponsiveContainer></div></Card>
        </div>
        <Card title="Changed decisions (first 50)"><Table cols={["Request", "Label", "Amount", "Baseline", "Candidate", "Reasons"]} rows={res.comparison.examples.map((x: any) => [x.ref, x.label, money(x.amount_minor, cur), <Badge key="f" v={x.from} />, <Badge key="t" v={x.to} />, <span key="r" className="text-xs">{x.reasons.join(", ")}</span>])} /></Card>
        <Notice>{res.comparison.interpretation} Assumptions: {Object.entries(res.assumptions).map(([k, v]) => `${k}=${v}`).join("; ")}. Reproducibility digest <span className="font-mono">{res.reproducibility_digest}</span>.</Notice>
      </>}
      <Card title="Previous runs"><Table cols={["Run", "Candidate", "Changed", "Digest", "When"]} rows={(runs || []).map((r) => [short(r.id), short(r.candidate_version_id), r.result.comparison.changed_decisions, <span key="d" className="font-mono text-xs">{r.reproducibility_digest.slice(0, 22)}</span>, ago(r.created_at)])} /></Card>
    </div>
  );
}

export default function TwinPage() { return <Suspense><Twin /></Suspense>; }
