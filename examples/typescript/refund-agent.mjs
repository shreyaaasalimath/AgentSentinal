// Example: governed refund from Node.js using @agentsentinel/sdk (build it first: cd packages/sdk-typescript && npm run build)
// node examples/typescript/refund-agent.mjs ORD-AC1005
import { readFileSync } from "node:fs";
import { AgentSentinel } from "../../packages/sdk-typescript/dist/index.js";

const creds = JSON.parse(readFileSync(new URL("../../.secrets/demo_credentials.json", import.meta.url))).tenants.acme;
const agent = creds.agents["refund-agent"];
const API = "http://127.0.0.1:8000";
const sentinel = new AgentSentinel({ gatewayUrl: "http://127.0.0.1:8080", tokenUrl: `${API}/v1/agent-token`,
  clientId: agent.client_id, clientSecret: agent.client_secret });

const orderId = process.argv[2] ?? "ORD-AC1005";
const read = await sentinel.act("order.get", { targetType: "order", targetId: orderId, params: { id: orderId } });
const order = read.receipt.data;
const intent = await (await fetch(`${API}/api/integration/intents`, { method: "POST",
  headers: { "content-type": "application/json", "x-as-integration-key": creds.integration_key },
  body: JSON.stringify({ agent_id: agent.agent_id, objective: "refund_damaged_item", description: `Refund ${orderId}`,
    customer_ref: order.customer_id, order_ref: orderId, max_amount: { value_minor: order.total, currency: order.currency } }) })).json();
const d = await sentinel.refund({ paymentId: order.payments[0], orderId, amountMinor: order.total, currency: order.currency,
  reason: "damaged_item", intentId: intent.id });
console.log(d.outcome, d.reason_codes, d.operation_state, d.receipt?.id ?? "");
