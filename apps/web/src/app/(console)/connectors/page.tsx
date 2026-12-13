"use client";
import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Field, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";

export default function Connectors() {
  const { data, error } = useApi<any>("/api/connectors", 15000);
  const [cfg, setCfg] = useState({ connector_key: "payments", implementation: "stripe", secret_ref: "STRIPE_SECRET_KEY" });
  const [msg, setMsg] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!data) return <Loading />;
  return (
    <div className="space-y-4">
      <PageHeader title="Connectors" subtitle="Each connector declares what its actions read and write, preconditions, reversibility, compensation and how idempotency works. Verification level says how far that has been tested." />
      <Notice>Verification levels: <b>local_simulator</b> means tested end to end against the bundled sandbox only. No connector in this build has been verified against a live third-party account.</Notice>
      {data.connectors.map((c: any) => (
        <Card key={c.key} title={`${c.name} · v${c.version}`} actions={<div className="flex items-center gap-2"><Badge v={c.verification_level} /><Badge v={c.health?.ok ? "healthy" : "unreachable"} /></div>}>
          <p className="mb-2 text-xs text-slate-500">Credentials: {c.auth}</p>
          <Table cols={["Action", "Financial", "Reversibility", "Compensation", "Idempotency", "Agent tool"]} rows={c.actions.map((a: any) => [
            <span key="a" title={a.description} className="font-mono text-xs">{a.action_type}</span>, a.financial ? "yes" : "no", <Badge key="r" v={a.reversibility} />, a.compensation_action || "—",
            <span key="i" className="text-xs">{a.idempotent_by}</span>, a.agent_exposed ? "yes" : "no"])} />
        </Card>))}
      <Card title="Configure a real integration (secret reference only)">
        <div className="grid gap-2 md:grid-cols-4">
          <Field label="Connector"><select className={inputCls} value={cfg.connector_key} onChange={(e) => setCfg({ ...cfg, connector_key: e.target.value })}>{data.connectors.map((c: any) => <option key={c.key}>{c.key}</option>)}</select></Field>
          <Field label="Implementation"><select className={inputCls} value={cfg.implementation} onChange={(e) => setCfg({ ...cfg, implementation: e.target.value })}>{["local_simulator", "stripe", "zendesk", "salesforce", "slack"].map((x) => <option key={x}>{x}</option>)}</select></Field>
          <Field label="Secret reference" hint="Name of an env var or secret-manager entry. Never paste the key."><input className={inputCls} value={cfg.secret_ref} onChange={(e) => setCfg({ ...cfg, secret_ref: e.target.value })} /></Field>
          <div className="flex items-end"><Btn onClick={async () => { setErr(null); try { setMsg(await api("/api/connectors/config", { method: "PUT", body: { ...cfg, enabled: true, config: {} } })); } catch (e) { setErr(e); } }}>Save</Btn></div>
        </div>
        <p className="mt-2 text-xs text-slate-500">This records which implementation and secret to use. In this build the runtime keeps using the local simulator until the external adapter passes its contract tests against the vendor sandbox (docs/guides/CONNECTORS.md).</p>
        <ErrorNote e={err} />{msg && <div className="mt-2"><Notice>Saved and recorded in the evidence ledger.</Notice></div>}
      </Card>
    </div>
  );
}
