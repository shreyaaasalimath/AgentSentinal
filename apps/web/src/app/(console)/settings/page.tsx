"use client";
import { useEffect, useState } from "react";
import { api, useApi } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Field, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";

export default function Settings() {
  const { data, error, reload } = useApi<any>("/api/org");
  const { data: reqs, reload: reloadReqs } = useApi<any[]>("/api/data-requests");
  const [s, setS] = useState<any>(null);
  const [stopReason, setStopReason] = useState("");
  const [key, setKey] = useState<any>(null);
  const [subject, setSubject] = useState("");
  const [err, setErr] = useState<unknown>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => { if (data && !s) { const t = data.tenant; setS({ mode: t.mode, approval_execution: t.settings.approval_execution ?? "auto", sod_enforced: t.settings.sod_enforced ?? true, webhook_url: t.settings.webhook_url ?? "", retention_days: t.retention_days, approval_ttl_minutes: t.settings.approval_ttl_minutes ?? 60 }); } }, [data, s]);
  if (error) return <ErrorNote e={error} />;
  if (!data || !s) return <Loading />;
  const t = data.tenant;
  const stopped = !!t.settings.emergency_stop;
  const run = (fn: () => Promise<any>) => async () => { setErr(null); setSaved(false); try { await fn(); await reload(); setSaved(true); } catch (e) { setErr(e); } };
  return (
    <div className="space-y-4">
      <PageHeader title="Organization settings" subtitle={`${t.name} (${t.slug}) · ${t.default_currency} · ${t.timezone}${t.synthetic ? " · synthetic demo tenant" : ""}`} />
      <ErrorNote e={err} />{saved && <Notice>Saved and recorded in the evidence ledger.</Notice>}
      <Card title="Emergency stop" actions={<Badge v={stopped ? "STOPPED" : "active"} />}>
        <p className="mb-2 text-sm text-slate-600">Stops every new consequential action for this organization and holds queued executions. Effects that already reached a provider are not undone; they keep going through verification and reconciliation.</p>
        <div className="flex gap-2"><input className={inputCls + " max-w-md"} placeholder="Reason" value={stopReason} onChange={(e) => setStopReason(e.target.value)} />
          <Btn kind={stopped ? "default" : "danger"} disabled={stopReason.length < 3} onClick={run(() => api("/api/org/emergency-stop", { body: { active: !stopped, reason: stopReason } }))}>{stopped ? "Lift emergency stop" : "Stop all agents"}</Btn></div>
      </Card>
      <Card title="Enforcement">
        <div className="grid gap-3 md:grid-cols-3">
          <Field label="Mode" hint="enforce blocks; shadow decides and records but lets actions through; simulate never executes"><select className={inputCls} value={s.mode} onChange={(e) => setS({ ...s, mode: e.target.value })}>{["enforce", "shadow", "simulate"].map((m) => <option key={m}>{m}</option>)}</select></Field>
          <Field label="After approval" hint="auto: execute when approved; agent_resubmit: agent must resubmit the same payload"><select className={inputCls} value={s.approval_execution} onChange={(e) => setS({ ...s, approval_execution: e.target.value })}><option>auto</option><option>agent_resubmit</option></select></Field>
          <Field label="Approval expiry (minutes)"><input className={inputCls} value={s.approval_ttl_minutes} onChange={(e) => setS({ ...s, approval_ttl_minutes: +e.target.value })} /></Field>
          <Field label="Separation of duties"><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={s.sod_enforced} onChange={(e) => setS({ ...s, sod_enforced: e.target.checked })} /> Policy author cannot publish their own change</label></Field>
          <Field label="Retention (days)"><input className={inputCls} value={s.retention_days} onChange={(e) => setS({ ...s, retention_days: +e.target.value })} /></Field>
          <Field label="Alert webhook URL"><input className={inputCls} value={s.webhook_url} onChange={(e) => setS({ ...s, webhook_url: e.target.value })} /></Field>
        </div>
        <div className="mt-3"><Btn kind="primary" onClick={run(() => api("/api/org/settings", { method: "PATCH", body: { ...s, webhook_url: s.webhook_url || null } }))}>Save</Btn></div>
      </Card>
      <Card title="Integration key" actions={<Btn onClick={run(async () => setKey(await api("/api/org/integration-key", { body: {} })))}>Rotate</Btn>}>
        <p className="text-sm text-slate-600">Used by your support desk or backend to create business intents (<code>POST /api/integration/intents</code>). Only a hash is stored.</p>
        {key && <div className="mt-2"><Notice>New key (shown once): <code className="break-all">{key.integration_key}</code></Notice></div>}
      </Card>
      <Card title="Privacy requests">
        <div className="flex gap-2"><input className={inputCls + " max-w-xs"} placeholder="Customer reference, e.g. CUS-AC1001" value={subject} onChange={(e) => setSubject(e.target.value)} />
          <Btn onClick={run(async () => { await api("/api/data-requests", { body: { kind: "export", subject_ref: subject || null } }); reloadReqs(); })}>Export data</Btn>
          <Btn kind="danger" disabled={!subject} onClick={run(async () => { await api("/api/data-requests", { body: { kind: "delete_customer_data", subject_ref: subject } }); reloadReqs(); })}>Delete customer data</Btn></div>
        <p className="mt-1 text-xs text-slate-500">Deletion redacts matching ledger payloads (replaced by their digest so the chain still verifies) and is itself recorded.</p>
        <div className="mt-2"><Table cols={["Kind", "Subject", "Status", "Result"]} rows={(reqs || []).map((r: any) => [r.kind, r.details?.subject_ref ?? r.subject_ref ?? "—", <Badge key="s" v={r.status} />, <span key="d" className="text-xs">{JSON.stringify(r.result ?? r.details ?? {}).slice(0, 120)}</span>])} empty="No requests." /></div>
      </Card>
    </div>
  );
}
