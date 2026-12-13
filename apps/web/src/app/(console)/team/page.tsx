"use client";
import { useState } from "react";
import { api, useApi, ago } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";
import { useMe } from "@/components/Shell";

export default function Team() {
  const me = useMe();
  const { data, error, reload } = useApi<any>("/api/team");
  const [inv, setInv] = useState({ email: "", role: "viewer" });
  const [link, setLink] = useState<string | null>(null);
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!data) return <Loading />;
  const roles = Object.keys(data.roles);
  const run = (fn: () => Promise<any>) => async () => { setErr(null); try { await fn(); await reload(); } catch (e) { setErr(e); } };
  return (
    <div className="space-y-4">
      <PageHeader title="Team" subtitle="Role-based access. Approvers cannot approve their own requests; the last owner cannot be removed." />
      <ErrorNote e={err} />
      <Card title="Members">
        <Table cols={["Name", "Email", "Role", "Since", ""]} rows={data.members.map((m: any) => [m.name, m.email,
          <select key="r" className={inputCls + " w-48"} value={m.role} disabled={me?.role !== "owner" && me?.role !== "security_admin"} onChange={(e) => run(() => api(`/api/team/members/${m.user_id}`, { method: "PATCH", body: { role: e.target.value } }))()}>{roles.map((r) => <option key={r}>{r}</option>)}</select>,
          ago(m.since), m.email !== me?.user.email && <Btn key="d" kind="danger" onClick={run(() => api(`/api/team/members/${m.user_id}`, { method: "DELETE" }))}>Remove</Btn>])} />
      </Card>
      <Card title="Invite">
        <div className="flex gap-2"><input className={inputCls + " max-w-xs"} placeholder="email@company.com" value={inv.email} onChange={(e) => setInv({ ...inv, email: e.target.value })} />
          <select className={inputCls + " w-48"} value={inv.role} onChange={(e) => setInv({ ...inv, role: e.target.value })}>{roles.map((r) => <option key={r}>{r}</option>)}</select>
          <Btn kind="primary" onClick={run(async () => { const r = await api("/api/team/invitations", { body: inv }); setLink(`${window.location.origin}/accept-invite?token=${encodeURIComponent(r.invite_token)}`); })}>Invite</Btn></div>
        {link && <div className="mt-2"><Notice>No email is sent in this build. Share this one-time link: <code className="break-all">{link}</code></Notice></div>}
        {data.invitations.length > 0 && <div className="mt-3"><Table cols={["Email", "Role", "Expires", "Status"]} rows={data.invitations.map((i: any) => [i.email, i.role, ago(i.expires_at), <Badge key="s" v={i.accepted_at ? "accepted" : "PENDING"} />])} /></div>}
      </Card>
      <Card title="Role permissions"><Table cols={["Role", "Permissions"]} rows={Object.entries(data.roles).map(([r, ps]: any) => [r, <span key="p" className="text-xs">{ps.join(", ")}</span>])} /></Card>
    </div>
  );
}
