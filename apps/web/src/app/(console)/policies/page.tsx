"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import { api, useApi, ago } from "@/lib/api";
import { A, Badge, Btn, Card, ErrorNote, Json, Loading, Notice, PageHeader, Table, inputCls } from "@/components/ui";

export default function Policies() {
  const router = useRouter();
  const { data, error } = useApi<any>("/api/policies");
  const [text, setText] = useState("");
  const [draft, setDraft] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  if (error) return <ErrorNote e={error} />;
  if (!data) return <Loading />;
  const active = data.versions.find((v: any) => v.id === data.active_version_id);
  const create = async (params: any, name: string, source: string) => {
    setErr(null);
    try { const pv = await api("/api/policies", { body: { name, template: active?.template || "refund_controls_v1", params, base_version_id: data.active_version_id, source } }); router.push(`/policies/${pv.id}`); }
    catch (e) { setErr(e); }
  };
  return (
    <div className="space-y-4">
      <PageHeader title="Policies" subtitle="Versioned policy built from templates and parameters, evaluated by OPA. Publishing requires validation, a policy twin run and a second person." />
      <ErrorNote e={err} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title={`Active policy: v${active?.version ?? "—"}`}>
          {active ? <><div className="mb-2 text-sm">{active.name} · template <code>{active.template}</code> · <span className="font-mono text-xs">{active.digest.slice(0, 20)}</span></div>
            <Table cols={["Parameter", "Value"]} rows={Object.entries(active.params).map(([k, v]) => [<code key="k" className="text-xs">{k}</code>, <span key="v" className="text-xs">{JSON.stringify(v)}</span>])} />
            <div className="mt-3"><Btn onClick={() => create(active.params, `Draft from v${active.version}`, "manual")}>New draft from active</Btn></div></> : <p className="text-sm text-slate-400">No active policy.</p>}
        </Card>
        <Card title="Describe a policy change (AI, untrusted)">
          <textarea className={inputCls + " h-24"} placeholder="e.g. Require approval for refunds over $300 and block all refunds above $2,000" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="mt-2"><Btn onClick={async () => { setErr(null); try { setDraft(await api("/api/policies/ai-draft", { body: { text } })); } catch (e) { setErr(e); } }}>Propose parameters</Btn></div>
          {draft && <div className="mt-3 space-y-2">
            <Notice>Proposal only ({draft.provider}). It becomes a DRAFT that must pass validation, a twin run and review before it can be published.</Notice>
            <Table cols={["Parameter", "From", "To"]} rows={Object.entries(draft.proposal.diff || {}).map(([k, d]: any) => [<code key="k" className="text-xs">{k}</code>, JSON.stringify(d.from), JSON.stringify(d.to)])} empty="No supported parameter changes found." />
            {draft.proposal.unsupported_statements?.length > 0 && <div className="text-xs text-amber-700">Not expressible as parameters (needs custom Rego review): {draft.proposal.unsupported_statements.join(" · ")}</div>}
            <Btn kind="primary" onClick={() => create(draft.proposal.params, "AI-drafted change", "ai_draft")}>Create draft from proposal</Btn>
          </div>}
        </Card>
      </div>
      <Card title="Versions">
        <Table cols={["Version", "Name", "Status", "Source", "Validation", "Created by", "Published", ""]} rows={data.versions.map((v: any) => [
          `v${v.version}`, v.name, <Badge key="s" v={v.id === data.active_version_id ? "PUBLISHED" : v.status} />, v.source,
          v.validation?.ok === undefined ? "—" : v.validation.ok ? "passed" : "failed", <span key="c" className="text-xs">{v.created_by}</span>, v.published_at ? ago(v.published_at) : "—",
          <A key="o" href={`/policies/${v.id}`}>Open</A>])} />
      </Card>
      <Card title="Templates"><Table cols={["Template", "Description"]} rows={Object.entries(data.templates).map(([k, t]: any) => [<code key="k" className="text-xs">{k}</code>, `${t.name}: ${t.description}`])} /></Card>
    </div>
  );
}
