"use client";
import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import Link from "next/link";
import { api } from "@/lib/api";
import { ErrorNote, inputCls } from "@/components/ui";

const DEMO = ["owner", "security.admin", "finance.approver", "developer", "incident.investigator", "auditor", "viewer"];

function LoginForm() {
  const router = useRouter();
  const next = useSearchParams().get("next") || "/dashboard";
  const [email, setEmail] = useState("owner@acme.example.com");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<unknown>(null);
  return (
    <form className="space-y-3" onSubmit={async (e) => {
      e.preventDefault();
      try { await api("/api/auth/login", { body: { email, password } }); router.push(next); } catch (x) { setErr(x); }
    }}>
      <input className={inputCls} value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Email" autoComplete="username" />
      <input className={inputCls} type="password" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="Password" autoComplete="current-password" />
      <ErrorNote e={err} />
      <button className="w-full rounded-md bg-slate-900 py-2 text-sm font-medium text-white">Sign in</button>
      <div className="pt-2 text-xs text-slate-500">Demo users (synthetic tenants Acme and Lumen): {DEMO.map((r) => (
        <button type="button" key={r} className="mr-2 text-sky-700 hover:underline" onClick={() => setEmail(`${r}@acme.example.com`)}>{r}</button>))}
        <br />The demo password is in <code>.secrets/demo_credentials.json</code> after <code>make seed</code>.</div>
    </form>
  );
}

export default function Login() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 p-6">
      <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="mb-4 text-lg font-semibold">Sign in to AgentSentinel</h1>
        <Suspense><LoginForm /></Suspense>
        <p className="mt-4 text-xs text-slate-500">New here? <Link href="/register" className="text-sky-700">Create an organization</Link></p>
      </div>
    </div>
  );
}
