"use client";
import { useApi } from "@/lib/api";
import { Card, Notice, PageHeader, Table } from "@/components/ui";

const PY = `from agentsentinel_sdk import AgentSentinel

client = AgentSentinel(gateway_url="http://localhost:8080",
                       token_url="http://localhost:8000/v1/agent-token",
                       client_id=os.environ["AS_CLIENT_ID"], client_secret=os.environ["AS_CLIENT_SECRET"])
d = client.refund(intent_id=intent_id, payment_id="pay_acme_00003", order_id="ORD-AC1003",
                  amount_minor=2500, currency="USD", reason="damaged_item")
if d.outcome == "ALLOW":       ...  # executing; poll client.wait(d.operation_id)
elif d.outcome == "REQUIRE_APPROVAL": ...  # a human decides; you will see the result on wait()
else:                           print(d.reasons)  # DENY / HOLD: do not re-plan around it`;

const TS = `import { AgentSentinel } from "@agentsentinel/sdk";
const as = new AgentSentinel({ gatewayUrl: "http://localhost:8080", tokenUrl: "http://localhost:8000/v1/agent-token", clientId, clientSecret });
const d = await as.refund({ intentId, paymentId: "pay_acme_00005", orderId: "ORD-AC1005", amountMinor: 1500, currency: "USD", reason: "damaged_item" });`;

const MCP = `{
  "mcpServers": {
    "agentsentinel": {
      "command": "python", "args": ["-m", "agentsentinel_mcp"],
      "env": { "AS_GATEWAY_URL": "http://localhost:8080", "AS_TOKEN_URL": "http://localhost:8000/v1/agent-token", "AS_CLIENT_ID": "...", "AS_CLIENT_SECRET": "..." }
    }
  }
}`;

export default function Developers() {
  const { data: agents } = useApi<any[]>("/api/agents");
  return (
    <div className="space-y-4">
      <PageHeader title="Developers" subtitle="Agents call the AgentSentinel gateway instead of payment, CRM or ticketing APIs. The gateway authenticates the agent, and the control plane decides, reserves, executes and verifies." />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card title="1. Get credentials">
          <p className="text-sm text-slate-600">Open an agent and choose <b>Issue credential</b>. Exchange it for a short-lived token at <code>POST /v1/agent-token</code> (client_credentials). Tokens are EdDSA-signed; public keys are at <code>/.well-known/jwks.json</code>.</p>
          <Table cols={["Agent", "Tools"]} rows={(agents || []).map((a) => [a.name, <span key="t" className="text-xs">{a.approved_tools.join(", ")}</span>])} />
        </Card>
        <Card title="2. Gateway endpoints">
          <Table cols={["Endpoint", "Use"]} rows={[["POST /v1/actions", "Propose an action (refund, CRM update, …). Returns ALLOW, DENY, REQUIRE_APPROVAL, HOLD or REQUIRE_RECONCILIATION."],
            ["GET /v1/operations/{id}", "Poll the verified outcome."], ["GET /v1/tools", "Tools this agent may use, with JSON schemas."],
            ["POST /mcp", "MCP (Streamable HTTP): initialize, tools/list, tools/call."], ["request_id (envelope field)", "Your retry key. Reuse it on every retry of the same attempt. The SDKs do this for you."]]} />
        </Card>
      </div>
      <Card title="Python SDK"><pre className="overflow-auto rounded bg-slate-950 p-3 text-xs text-slate-100">{PY}</pre></Card>
      <Card title="TypeScript SDK"><pre className="overflow-auto rounded bg-slate-950 p-3 text-xs text-slate-100">{TS}</pre></Card>
      <Card title="MCP clients (stdio bridge)"><pre className="overflow-auto rounded bg-slate-950 p-3 text-xs text-slate-100">{MCP}</pre></Card>
      <Notice>The full OpenAPI reference for the control plane is at <a className="underline" href="/api/docs">/api/docs</a>. Examples live in <code>examples/python</code> and <code>examples/typescript</code>.</Notice>
    </div>
  );
}
