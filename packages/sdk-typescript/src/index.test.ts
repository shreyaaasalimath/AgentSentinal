import { test } from "node:test";
import assert from "node:assert/strict";
import { AgentSentinel } from "./index.js";

function fakeFetch(responses: Array<{ status: number; body: unknown }>, seen: any[]): typeof fetch {
  return (async (url: any, init: any) => {
    seen.push({ url: String(url), body: init?.body ? JSON.parse(init.body) : undefined });
    if (String(url).endsWith("/v1/agent-token")) return new Response(JSON.stringify({ access_token: "t", expires_in: 900 }));
    const r = responses.shift()!;
    return new Response(JSON.stringify(r.body), { status: r.status });
  }) as typeof fetch;
}

test("retries 503 with the same request id and payload", async () => {
  const seen: any[] = [];
  const c = new AgentSentinel({ gatewayUrl: "http://gw", tokenUrl: "http://api/v1/agent-token", clientId: "c", clientSecret: "s",
    fetch: fakeFetch([{ status: 503, body: { outcome: "DENY" } }, { status: 200, body: { outcome: "ALLOW", reason_codes: [] } }], seen) });
  const d = await c.refund({ paymentId: "p", orderId: "o", amountMinor: 100, currency: "USD", reason: "damaged_item", intentId: "i" });
  assert.equal(d.outcome, "ALLOW");
  const calls = seen.filter((s) => s.url.endsWith("/v1/actions"));
  assert.equal(calls.length, 2);
  assert.equal(calls[0].body.request_id, calls[1].body.request_id);
  assert.deepEqual(calls[0].body, calls[1].body);
});

test("rejects non-integer money", async () => {
  const c = new AgentSentinel({ gatewayUrl: "http://gw", tokenUrl: "http://t", clientId: "c", clientSecret: "s", fetch: fakeFetch([], []) });
  await assert.rejects(c.refund({ paymentId: "p", orderId: "o", amountMinor: 10.5, currency: "USD", reason: "x", intentId: "i" }), TypeError);
});
