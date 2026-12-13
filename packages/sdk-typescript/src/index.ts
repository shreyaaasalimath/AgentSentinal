/**
 * AgentSentinel TypeScript SDK. Uses global fetch (Node >= 20, browsers, edge runtimes).
 * Safe-retry rules: one requestId per logical attempt, reused on every retry; retries only on network errors,
 * 429 and 503. Money is integer minor units (number must be a safe integer).
 */
export type Outcome = "ALLOW" | "DENY" | "REQUIRE_APPROVAL" | "HOLD" | "REQUIRE_RECONCILIATION";

export interface Decision {
  outcome: Outcome;
  reason_codes: string[];
  operation_id?: string | null;
  operation_state?: string | null;
  approval_id?: string | null;
  receipt?: Record<string, unknown> | null;
  next_actions?: string[];
  [k: string]: unknown;
}

export interface ActOptions {
  targetType: string;
  targetId: string;
  params: Record<string, unknown>;
  amountMinor?: number;
  currency?: string;
  intentId?: string;
  requestId?: string;
  waitMs?: number;
  dryRun?: boolean;
}

export interface ClientOptions {
  gatewayUrl: string;
  tokenUrl: string;
  clientId: string;
  clientSecret: string;
  maxRetries?: number;
  fetch?: typeof fetch;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export function newRequestId(): string {
  return `sdk-${globalThis.crypto.randomUUID().replace(/-/g, "")}`;
}

export class AgentSentinel {
  private token?: string;
  private exp = 0;
  private readonly f: typeof fetch;
  private readonly maxRetries: number;

  constructor(private readonly opts: ClientOptions) {
    this.f = opts.fetch ?? fetch;
    this.maxRetries = opts.maxRetries ?? 3;
  }

  private async bearer(): Promise<string> {
    if (!this.token || Date.now() / 1000 > this.exp - 60) {
      const r = await this.f(this.opts.tokenUrl, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ grant_type: "client_credentials", client_id: this.opts.clientId, client_secret: this.opts.clientSecret }),
      });
      if (!r.ok) throw new Error(`token exchange failed: ${r.status}`);
      const b = (await r.json()) as { access_token: string; expires_in: number };
      this.token = b.access_token;
      this.exp = Date.now() / 1000 + b.expires_in;
    }
    return this.token;
  }

  private async request(method: string, path: string, body?: unknown): Promise<{ status: number; json: any }> {
    let delay = 250;
    for (let attempt = 0; ; attempt++) {
      try {
        const r = await this.f(this.opts.gatewayUrl.replace(/\/$/, "") + path, {
          method,
          headers: { "content-type": "application/json", authorization: `Bearer ${await this.bearer()}` },
          body: body === undefined ? undefined : JSON.stringify(body),
        });
        if (r.status === 401 && attempt === 0) {
          this.token = undefined;
          continue;
        }
        if ((r.status !== 429 && r.status !== 503) || attempt >= this.maxRetries) return { status: r.status, json: await r.json() };
      } catch (e) {
        if (attempt >= this.maxRetries) throw e;
      }
      await sleep(delay);
      delay = Math.min(delay * 2, 4000);
    }
  }

  async act(actionType: string, o: ActOptions): Promise<Decision> {
    if (o.amountMinor !== undefined && !Number.isSafeInteger(o.amountMinor)) {
      throw new TypeError("amountMinor must be an integer number of minor units");
    }
    const env: Record<string, unknown> = {
      request_id: o.requestId ?? newRequestId(),
      action_type: actionType,
      target: { type: o.targetType, id: o.targetId },
      params: o.params,
      wait_ms: o.waitMs ?? 8000,
      dry_run: o.dryRun ?? false,
    };
    if (o.amountMinor !== undefined) env.amount = { value_minor: o.amountMinor, currency: o.currency };
    if (o.intentId) env.intent_id = o.intentId;
    return (await this.request("POST", "/v1/actions", env)).json as Decision;
  }

  refund(a: { paymentId: string; orderId: string; amountMinor: number; currency: string; reason: string; intentId: string; requestId?: string }) {
    return this.act("payment.refund", {
      targetType: "payment", targetId: a.paymentId, params: { payment_id: a.paymentId, order_id: a.orderId, reason: a.reason },
      amountMinor: a.amountMinor, currency: a.currency, intentId: a.intentId, requestId: a.requestId,
    });
  }

  async status(operationId: string): Promise<Decision> {
    return (await this.request("GET", `/v1/operations/${encodeURIComponent(operationId)}`)).json as Decision;
  }

  async wait(operationId: string, timeoutMs = 60_000, pollMs = 500): Promise<Decision> {
    const terminal = new Set(["COMMITTED", "FAILED", "DENIED", "CANCELLED", "MANUAL_RECONCILIATION_REQUIRED"]);
    const end = Date.now() + timeoutMs;
    let d = await this.status(operationId);
    while (!terminal.has(String(d.operation_state)) && Date.now() < end) {
      await sleep(pollMs);
      d = await this.status(operationId);
    }
    return d;
  }

  async tools(): Promise<unknown[]> {
    return (await this.request("GET", "/v1/tools")).json.tools as unknown[];
  }
}
