"use client";
import { use, useEffect, useState } from "react";
import { api, useApi } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Json, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";

export default function PolicyDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data, error, reload } = useApi<any>("/api/policies");
  const { data: tests } = useApi<any[]>("/api/policy-tests");
  const { data: runs } = useApi<any[]>("/api/twin/runs");
  const [pj, setPj] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const v = data?.versions.find((x: any) => x.id === id);
  useEffect(() => { if (v && !pj) setPj(JSON.stringify(v.params, null, 2)); }, [v, pj]);
  if (error) return <ErrorNote e={error} />;
  if (!data) return <Loading />;
  if (!v) return <ErrorNote e={{ message: "Policy version not found" }} />;
  const isActive = v.id === data.active_version_id;
  const twinRuns = (runs || []).filter((r) => r.candidate_version_id === id);
  const run = (fn: () => Promise<any>) => async () => { setErr(null); try { await fn(); await reload(); } catch (e) { setErr(e); } };
  return (
    <div className="space-y-4">
      <PageHeader title={`Policy v${v.version}: ${v.name}`} subtitle={v.notes || undefined} actions={<Badge v={isActive ? "PUBLISHED" : v.status} />} />
      <ErrorNote e={err} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Parameters">
          {v.status === "DRAFT" || v.status === "VALIDATED" ? <>
            <textarea className={inputCls + " h-72 font-mono text-xs"} value={pj} onChange={(e) => setPj(e.target.value)} />
            <p className="mt-1 text-xs text-slate-500">Editing creates a new draft version; published versions are immutable.</p>
            <div className="mt-2 flex gap-2"><Btn onClick={run(async () => { const pv = await api("/api/policies", { body: { name: `${v.name} (edited)`, template: v.template, params: JSON.parse(pj), base_version_id: v.id } }); window.location.href = `/policies/${pv.id}`; })}>Save as new draft</Btn></div>
          </> : <Json v={v.params} max={320} />}
          <div className="mt-2 text-xs text-slate-500">Digest <span className="font-mono">{v.digest}</span></div>
        </Card>
        <Card title="Lifecycle">
          <ol className="space-y-3 text-sm">
            <li><div className="flex items-center justify-between"><span>1. Validate parameters, Rego and policy tests</span><Btn onClick={run(() => api(`/api/policies/${id}/validate`, { body: {} }))}>Validate</Btn></div>
              {v.validation?.validated_at && <div className="mt-1 text-xs">{v.validation.ok ? <span className="text-emerald-700">Passed</span> : <span className="text-rose-700">Failed</span>} · tests {v.validation.tests?.passed}/{v.validation.tests?.total}
                {v.validation.errors?.length > 0 && <ul className="list-disc pl-4 text-rose-700">{v.validation.errors.map((e: string) => <li key={e}>{e}</li>)}</ul>}
                {v.validation.tests?.results?.filter((r: any) => !r.passed).map((r: any) => <div key={r.name} className="text-rose-700">Test “{r.name}”: expected {r.expected}, got {r.actual}</div>)}</div>}</li>
            <li><div className="flex items-center justify-between"><span>2. Replay history in the policy twin</span><A href={`/twin?candidate=${id}`}>Run twin</A></div>
              <div className="text-xs text-slate-500">{twinRuns.length ? `${twinRuns.length} run(s). Latest changed ${twinRuns[0].result?.comparison?.changed_decisions ?? "?"} decisions.` : "No twin run yet."}</div></li>
            <li><div>3. Publish (a different person from the author, unless owner)</div>
              <div className="mt-1 flex gap-2"><input className={inputCls} placeholder="Change note" value={note} onChange={(e) => setNote(e.target.value)} />
                <Btn kind="primary" disabled={isActive || note.length < 3} onClick={run(() => api(`/api/policies/${id}/publish`, { body: { note } }))}>Publish</Btn>
                {!isActive && v.status === "ARCHIVED" && <Btn disabled={note.length < 3} onClick={run(() => api("/api/policies/rollback", { body: { to_version_id: id, note } }))}>Roll back to this</Btn>}</div></li>
          </ol>
          <Notice>Publishing is recorded in the evidence ledger. Approvals issued under the previous version are invalidated, because approvals are bound to a policy version.</Notice>
        </Card>
      </div>
      <Card title="Policy test cases"><Table cols={["Name", "Expected", "Amount"]} rows={(tests || []).map((t: any) => [t.name, <Badge key="e" v={t.expected_outcome} />, t.input?.action?.amount_minor ?? "—"])} /></Card>
      {v.custom_rego && <Card title="Custom Rego"><pre className="overflow-auto text-xs">{v.custom_rego}</pre></Card>}
    </div>
  );
}
