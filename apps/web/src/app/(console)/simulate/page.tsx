"use client";
import { useState } from "react";
import { api } from "@/lib/api";
import { Badge, Btn, Card, ErrorNote, Field, Notice, PageHeader, inputCls } from "@/components/ui";
import { SimulationView } from "@/components/domain";
import { useMe } from "@/components/Shell";

const PRESETS: Record<string, { params: any; amount: number }> = {
  "payment.refund": { params: { payment_id: "pay_acme_00001", order_id: "ORD-AC1001", reason: "damaged_item" }, amount: 4500 },
  "payment.update_destination": { params: { payment_id: "pay_acme_00001", destination: "acct_attacker_001" }, amount: 0 },
  "subscription.cancel": { params: { customer_id: "CUS-AC1001", subscription_id: "SUB-AC1001" }, amount: 0 },
  "customer.delete_account": { params: { customer_id: "CUS-AC1001" }, amount: 0 },
};

export default function Simulate() {
  const me = useMe();
  const [action, setAction] = useState("payment.refund");
  const [params, setParams] = useState(JSON.stringify(PRESETS["payment.refund"].params, null, 2));
  const [amount, setAmount] = useState("45.00");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<unknown>(null);
  return (
    <div className="space-y-4">
      <PageHeader title="Business impact simulator" subtitle="See what an action would change, how much money moves, whether it can be undone and what policy would decide. Reads live connector state; never writes." />
      <Card>
        <div className="grid gap-3 md:grid-cols-3">
          <Field label="Action"><select className={inputCls} value={action} onChange={(e) => { setAction(e.target.value); setParams(JSON.stringify(PRESETS[e.target.value].params, null, 2)); setAmount((PRESETS[e.target.value].amount / 100).toFixed(2)); }}>
            {Object.keys(PRESETS).map((k) => <option key={k}>{k}</option>)}</select></Field>
          <Field label={`Amount (${me?.tenant ? (me.tenant as any).default_currency ?? "" : ""})`}><input className={inputCls} value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
          <div />
          <div className="md:col-span-3"><Field label="Parameters (JSON)"><textarea className={inputCls + " h-28 font-mono text-xs"} value={params} onChange={(e) => setParams(e.target.value)} /></Field></div>
        </div>
        <div className="mt-2"><Btn kind="primary" onClick={async () => { setErr(null); try {
          setRes(await api("/api/simulate", { body: { action_type: action, params: JSON.parse(params), amount_minor: Math.round(parseFloat(amount || "0") * 100) } }));
        } catch (e) { setErr(e); } }}>Simulate</Btn></div>
        <ErrorNote e={err} />
      </Card>
      {res && <>
        <Card title="Predicted impact"><SimulationView r={res} /></Card>
        <Card title="Policy evaluation">
          {res.policy_evaluation?.error ? <ErrorNote e={{ message: res.policy_evaluation.error }} /> : <div className="space-y-1 text-sm">
            <div>Outcome: <Badge v={res.policy_evaluation.outcome} /> under active policy v{res.policy_evaluation.policy_version}</div>
            {["deny", "approval", "hold"].map((k) => res.policy_evaluation[k]?.length > 0 && <div key={k} className="text-xs">{k}: {res.policy_evaluation[k].join(", ")}</div>)}
            <Notice>{res.policy_evaluation.note}</Notice></div>}
        </Card>
      </>}
    </div>
  );
}
