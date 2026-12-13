"use client";
import { use, useState } from "react";
import { api, useApi, money, ago } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Field, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";
import { OpTable } from "@/components/domain";

export default function AgentDetail({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: a, error, reload } = useApi<any>(`/api/agents/${id}`, 8000);
  const { data: ops } = useApi<any>(`/api/operations?agent_id=${id}&limit=20`, 8000);
  const [reason, setReason] = useState("");
  const [secret, setSecret] = useState<any>(null);
  const [lim, setLim] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!a) return <Loading />;
  const run = (fn: () => Promise<any>) => async () => { setErr(null); try { await fn(); await reload(); } catch (e) { setErr(e); } };
  const status = (s: string) => run(() => api(`/api/agents/${id}/status`, { body: { status: s, reason } }));
  const l = lim ?? { per: a.per_action_limit_minor / 100, daily: a.daily_limit_minor / 100, monthly: a.monthly_limit_minor / 100 };
  return (
    <div className="space-y-4">
      <PageHeader title={a.name} subtitle={a.purpose} actions={<Badge v={a.status} />} />
      <ErrorNote e={err} />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card title="Identity passport">
          <dl className="grid grid-cols-2 gap-y-1 text-sm">
            <dt className="text-slate-500">Owner</dt><dd>{a.owner_service || a.owner_user_id}</dd>
            <dt className="text-slate-500">Environment</dt><dd>{a.environment}</dd>
            <dt className="text-slate-500">Delegation depth</dt><dd>{a.delegation_depth}{a.parent_agent_id ? ` (parent ${a.parent_agent_id.slice(0, 8)})` : ""}</dd>
            <dt className="text-slate-500">Mode override</dt><dd>{a.mode_override || "inherits tenant"}</dd>
            <dt className="text-slate-500">Risk score</dt><dd>{a.risk_score}</dd>
            <dt className="text-slate-500">In-flight operations</dt><dd>{a.active_operations}</dd>
            <dt className="text-slate-500">Created</dt><dd>{ago(a.created_at)}</dd>
          </dl>
          <div className="mt-2 flex flex-wrap gap-1">{a.approved_tools.map((t: string) => <span key={t} className="rounded bg-slate-100 px-1.5 text-xs">{t}</span>)}</div>
        </Card>
        <Card title="Spending limits">
          <div className="space-y-2">
            {(["per", "daily", "monthly"] as const).map((k) => <Field key={k} label={`${k === "per" ? "Per action" : k[0].toUpperCase() + k.slice(1)} (${a.currency})`}>
              <input className={inputCls} value={l[k]} onChange={(e) => setLim({ ...l, [k]: e.target.value })} /></Field>)}
            <Btn onClick={run(() => api(`/api/agents/${id}`, { method: "PATCH", body: { per_action_limit_minor: Math.round(+l.per * 100), daily_limit_minor: Math.round(+l.daily * 100), monthly_limit_minor: Math.round(+l.monthly * 100) } }))}>Save limits</Btn>
          </div>
        </Card>
        <Card title="Emergency controls">
          <input className={inputCls + " mb-2"} placeholder="Reason (required, recorded)" value={reason} onChange={(e) => setReason(e.target.value)} />
          <div className="flex flex-wrap gap-2">
            {a.status !== "active" && a.status !== "revoked" && <Btn disabled={reason.length < 3} onClick={status("active")}>Reactivate</Btn>}
            {a.status === "active" && <Btn disabled={reason.length < 3} onClick={status("suspended")}>Suspend</Btn>}
            {a.status !== "revoked" && <Btn kind="danger" disabled={reason.length < 3} onClick={status("revoked")}>Revoke permanently</Btn>}
          </div>
          <p className="mt-2 text-xs text-slate-500">Suspending cancels operations that have not reached a provider. Operations already sent continue through verification and reconciliation; nothing is "undone" that has already happened.</p>
        </Card>
      </div>
      <Card title="Credentials" actions={<Btn onClick={run(async () => setSecret(await api(`/api/agents/${id}/credentials`, { body: { ttl_days: 30 } })))}>Issue credential</Btn>}>
        {secret && <div className="mb-3"><Notice>{secret.note} client_id <code>{secret.client_id}</code> · client_secret <code className="break-all">{secret.client_secret}</code></Notice></div>}
        <Table cols={["Client id", "Created", "Expires", "Last used", "Status", ""]} rows={a.credentials.map((c: any) => [<code key="c" className="text-xs">{c.client_id}</code>, ago(c.created_at),
          new Date(c.expires_at).toLocaleDateString(), ago(c.last_used_at), <Badge key="s" v={c.revoked_at ? "revoked" : "active"} />,
          !c.revoked_at && <span key="b" className="flex gap-1"><Btn onClick={run(async () => setSecret(await api(`/api/agents/${id}/credentials/${c.id}/rotate`, { body: {} })))}>Rotate</Btn>
            <Btn kind="danger" onClick={run(() => api(`/api/agents/${id}/credentials/${c.id}/revoke`, { body: {} }))}>Revoke</Btn></span>])} />
      </Card>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="Recent operations">{ops ? <OpTable ops={ops.items} /> : <Loading />}</Card>
        <Card title="Risk signals"><Table cols={["Factor", "Weight", "When"]} rows={a.risk_history.map((r: any) => [r.factor, r.weight, ago(r.at)])} empty="No risk signals recorded." /></Card>
      </div>
    </div>
  );
}
