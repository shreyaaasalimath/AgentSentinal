"use client";
import { money, ago, short } from "@/lib/api";
import { A, Badge, Card, Json, Table } from "@/components/ui";

export function SimulationView({ r }: { r: any }) {
  if (!r) return <p className="text-sm text-slate-400">No simulation recorded.</p>;
  const fi = r.financial_impact || {};
  return (
    <div className="space-y-3 text-sm">
      <div className="flex flex-wrap gap-2">
        <span>Recommended: <Badge v={r.recommended_decision} /></span>
        <span>Confidence: <Badge v={r.confidence} /></span>
        <span>Reversibility: <Badge v={r.reversibility} /></span>
        {r.stale_evidence && <Badge v="STALE_EVIDENCE" />}
        {!r.supported && <Badge v="UNSUPPORTED_ACTION" />}
      </div>
      <div className="grid gap-3 md:grid-cols-3">
        <div><div className="text-xs text-slate-500">Cash outflow</div><div className="text-lg font-semibold">{money(fi.cash_outflow_minor, fi.currency || "USD")}</div></div>
        <div><div className="text-xs text-slate-500">Exposure</div><div className="text-lg font-semibold">{money(fi.exposure_minor, fi.currency || "USD")}</div></div>
        <div><div className="text-xs text-slate-500">Compensation</div><div>{r.compensation || "none available"}</div></div>
      </div>
      {r.diff?.length > 0 && <Table cols={["Field", "Before", "After"]} rows={r.diff.map((d: any) => [<span key="p" className="font-mono text-xs">{d.path}</span>, String(d.before), String(d.after)])} />}
      {(r.invariant_violations?.length > 0 || r.policy_violations?.length > 0) && (
        <div className="rounded border border-rose-200 bg-rose-50 p-2 text-rose-800">Violations: {Array.from(new Set([...(r.invariant_violations || []), ...(r.policy_violations || [])])).join(", ")}</div>)}
      {r.affected_resources?.length > 0 && <div className="text-xs text-slate-600">Affected: {r.affected_resources.map((a: any) => typeof a === "string" ? a : `${a.type}:${a.id}`).join(", ")}</div>}
      {r.missing_information?.length > 0 && <div className="text-xs text-amber-700">Missing information: {r.missing_information.join(", ")}</div>}
      {r.uncertainty?.length > 0 && <div className="text-xs text-amber-700">Uncertainty: {r.uncertainty.join("; ")}</div>}
      {r.evidence?.length > 0 && <div className="text-xs text-slate-500">Evidence: {r.evidence.map((e: any) => `${e.source} (${e.age_s}s old)`).join(", ")}</div>}
      {r.assumptions?.length > 0 && <div className="text-xs text-slate-500">Assumptions: {r.assumptions.join("; ")}</div>}
    </div>
  );
}

export function DecisionView({ d }: { d: any }) {
  if (!d) return <p className="text-sm text-slate-400">No decision.</p>;
  return (
    <div className="space-y-2 text-sm">
      <div className="flex flex-wrap items-center gap-2"><Badge v={d.outcome} /> <span className="text-xs text-slate-500">mode {d.mode}</span>
        {d.policies?.map((p: any) => <span key={p.id} className="text-xs text-slate-500">{p.id} v{p.version}</span>)}</div>
      <div className="flex flex-wrap gap-1">{d.reason_codes?.map((c: string) => <span key={c} className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs">{c}</span>)}</div>
      {d.latency_ms && <div className="text-xs text-slate-500">Latency: {Object.entries(d.latency_ms).map(([k, v]) => `${k} ${v} ms`).join(" · ")}</div>}
      <details><summary className="cursor-pointer text-xs text-sky-700">Decision evidence</summary><Json v={d.evidence} /></details>
    </div>
  );
}

export function WorkflowSteps({ wf }: { wf: any }) {
  if (!wf) return null;
  const order = ["refund", "accounting", "crm", "notification", "ticket"];
  const keys = [...order.filter((k) => wf.steps?.[k]), ...Object.keys(wf.steps || {}).filter((k) => !order.includes(k))];
  return (
    <div>
      <div className="mb-2 flex items-center gap-2 text-sm">Workflow <Badge v={wf.state} /> {wf.paused && <Badge v="PAUSED" />}</div>
      <ol className="flex flex-wrap items-center gap-2 text-sm">
        {keys.map((k, i) => (
          <li key={k} className="flex items-center gap-2">
            <span className="rounded border border-slate-200 px-2 py-1">{k} <Badge v={wf.steps[k].status} />
              {wf.steps[k].operation_id && <> <A href={`/operations/${wf.steps[k].operation_id}`}>{short(wf.steps[k].operation_id)}</A></>}</span>
            {i < keys.length - 1 && <span className="text-slate-300">→</span>}
          </li>))}
      </ol>
    </div>
  );
}

export function Timeline({ items }: { items: any[] }) {
  return (
    <ol className="space-y-1 text-sm">
      {items.map((t: any) => (
        <li key={t.id ?? t.seq} className="flex gap-3">
          <span className="w-20 shrink-0 text-xs text-slate-400">{ago(t.created_at)}</span>
          {t.event_type ? <span><span className="font-mono text-xs">#{t.seq} {t.event_type}</span> <span className="text-xs text-slate-500">{t.actor_type}:{String(t.actor_id).slice(0, 12)}</span></span>
            : <span><Badge v={t.from_state} /> → <Badge v={t.to_state} /> <span className="text-xs text-slate-500">{t.reason} · {String(t.actor).slice(0, 20)}</span></span>}
        </li>))}
    </ol>
  );
}

export function OpTable({ ops }: { ops: any[] }) {
  return <Table cols={["Operation", "Action", "Amount", "State", "Updated"]} rows={ops.map((o) => [
    <A key="a" href={`/operations/${o.id}`}>{short(o.id)}</A>, o.action_type, o.amount_minor ? money(o.amount_minor, o.currency) : "—", <Badge key="b" v={o.state} />, ago(o.updated_at)])} />;
}

export { Card };
