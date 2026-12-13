"use client";
import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { api } from "@/lib/api";
import { ErrorNote, Field, inputCls } from "@/components/ui";

function Form() {
  const router = useRouter();
  const token = useSearchParams().get("token") || "";
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [err, setErr] = useState<unknown>(null);
  return (
    <form className="space-y-3" onSubmit={async (e) => {
      e.preventDefault();
      try { await api("/api/auth/accept-invite", { body: { token, name, password } }); router.push("/dashboard"); } catch (x) { setErr(x); }
    }}>
      <Field label="Your name"><input className={inputCls} value={name} onChange={(e) => setName(e.target.value)} /></Field>
      <Field label="Password" hint="At least 12 characters. Ignored if you already have an account."><input className={inputCls} type="password" value={password} onChange={(e) => setPassword(e.target.value)} /></Field>
      <ErrorNote e={err} />
      <button className="w-full rounded-md bg-slate-900 py-2 text-sm font-medium text-white" disabled={!token}>Join organization</button>
      {!token && <p className="text-xs text-rose-700">This link has no invitation token.</p>}
    </form>
  );
}

export default function AcceptInvite() {
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 p-6">
      <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h1 className="mb-4 text-lg font-semibold">Accept invitation</h1>
        <Suspense><Form /></Suspense>
      </div>
    </div>
  );
}
