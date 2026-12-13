"use client";
import { useApi } from "@/lib/api";
import { A, Card, Loading, PageHeader } from "@/components/ui";

export default function Onboarding() {
  const { data: agents } = useApi<any[]>("/api/agents");
  const { data: pol } = useApi<any>("/api/policies");
  const { data: ops } = useApi<any>("/api/operations?limit=1");
  const { data: org } = useApi<any>("/api/org");
  const { data: con } = useApi<any>("/api/connectors");
  const { data: twin } = useApi<any[]>("/api/twin/runs");
  if (!agents || !pol || !ops || !org || !con || !twin) return <Loading />;
  const steps: [boolean, string, string, string][] = [
    [con.connectors.length > 0, "Connect business systems", "/connectors", "Payments, accounting, CRM, support and notifications. Local simulators are configured by default."],
    [agents.length > 0, "Register an agent", "/agents", "Give it an owner, tool grants and spending limits."],
    [agents.some((a) => a.credentials?.length || a.operations > 0), "Issue agent credentials", "/agents", "Credentials are shown once and can be rotated or revoked."],
    [!!pol.active_version_id, "Publish a policy", "/policies", "Start from a template; refunds over the approval threshold go to a human."],
    [twin.length > 0, "Replay history in the policy twin", "/twin", "See what a policy change would have done before you publish it."],
    [ops.total > 0, "Send a first action through the gateway", "/developers", "Use the SDK or MCP bridge."],
    [org.tenant.mode === "enforce", "Move from shadow to enforce", "/settings", "Shadow mode records decisions without blocking, so you can tune first."],
  ];
  const done = steps.filter((s) => s[0]).length;
  return (
    <div className="space-y-4">
      <PageHeader title="Get started" subtitle={`${done} of ${steps.length} steps complete. Each step is checked against your organization's live configuration.`} />
      <Card>
        <ol className="space-y-3">
          {steps.map(([ok, title, href, hint], i) => (
            <li key={title} className="flex items-start gap-3">
              <span className={`mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-xs ${ok ? "bg-emerald-600 text-white" : "bg-slate-200 text-slate-600"}`}>{ok ? "✓" : i + 1}</span>
              <div><A href={href}>{title}</A><div className="text-xs text-slate-500">{hint}</div></div>
            </li>))}
        </ol>
      </Card>
    </div>
  );
}
