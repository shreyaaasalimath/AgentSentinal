"use client";
import { useState } from "react";
import { api, useApi, ago, short } from "@/lib/api";
import { A, Btn, Card, ErrorNote, Json, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";
import { useMe } from "@/components/Shell";

export default function Ledger() {
  const me = useMe();
  const [type, setType] = useState("");
  const { data, error } = useApi<any>(`/api/ledger?limit=200${type ? `&event_type=${type}` : ""}`, 8000);
  const [v, setV] = useState<any>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [err, setErr] = useState<unknown>(null);
  return (
    <div className="space-y-4">
      <PageHeader title="Evidence ledger" subtitle="Append-only, per-tenant hash chain of every decision, approval, provider receipt and policy change."
        actions={<><Btn onClick={async () => { setErr(null); try { setV(await api("/api/ledger/verify")); } catch (e) { setErr(e); } }}>Verify chain</Btn>
          <a className="rounded-md px-3 py-1.5 text-sm ring-1 ring-slate-300" href="/api/ledger/export">Export NDJSON</a></>} />
      <ErrorNote e={err} />
      {v && <Notice><b>{v.valid ? "Chain valid" : `Chain BROKEN at seq ${v.broken_at ?? "?"}`}</b>: {v.checked} events checked, head <span className="font-mono">{v.head?.slice(0, 24)}</span>. {v.threat_model}</Notice>}
      <input className={inputCls + " max-w-xs"} placeholder="Filter event type (e.g. approval.decided)" value={type} onChange={(e) => setType(e.target.value)} />
      {error ? <ErrorNote e={error} /> : !data ? <Loading /> : (
        <Card><Table cols={["Seq", "Event", "Actor", "Operation", "Hash", "When", ""]} rows={data.items.flatMap((e: any) => {
          const row = [e.seq, <span key="t" className="font-mono text-xs">{e.event_type}{e.redacted ? " (redacted)" : ""}</span>, <span key="a" className="text-xs">{e.actor_type}:{String(e.actor_id).slice(0, 14)}</span>,
            e.operation_id ? <A key="o" href={`/operations/${e.operation_id}`}>{short(e.operation_id)}</A> : "—", <span key="h" className="font-mono text-xs">{e.hash.slice(7, 19)}</span>, ago(e.created_at),
            <button key="b" className="text-xs text-sky-700" onClick={() => setOpen(open === e.seq ? null : e.seq)}>{open === e.seq ? "hide" : "payload"}</button>];
          return open === e.seq ? [row, [<div key="p" className="col-span-7"><Json v={{ payload: e.payload, payload_digest: e.payload_digest, prev_hash: e.prev_hash, hash: e.hash }} max={260} /></div>]] : [row];
        })} /></Card>)}
      <p className="text-xs text-slate-500">Signed in as {me?.role}. Redaction (privacy requests) replaces a payload with its digest so the chain still verifies.</p>
    </div>
  );
}
