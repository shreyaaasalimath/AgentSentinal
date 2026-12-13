"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { api } from "@/lib/api";
import { ErrorNote, Field, inputCls } from "@/components/ui";

export default function Register() {
  const router = useRouter();
  const [f, setF] = useState({ name: "", email: "", password: "", organization: "" });
  const [err, setErr] = useState<unknown>(null);
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value });
  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 p-6">
      <form className="w-full max-w-sm space-y-3 rounded-xl border border-slate-200 bg-white p-6 shadow-sm" onSubmit={async (e) => {
        e.preventDefault();
        try { await api("/api/auth/register", { body: { ...f, plan: "developer" } }); router.push("/onboarding"); } catch (x) { setErr(x); }
      }}>
        <h1 className="text-lg font-semibold">Create an organization</h1>
        <p className="text-xs text-slate-500">Starts on the free Developer plan in shadow-ready mode. No payment details are collected.</p>
        <Field label="Your name"><input className={inputCls} value={f.name} onChange={set("name")} /></Field>
        <Field label="Work email"><input className={inputCls} value={f.email} onChange={set("email")} type="email" /></Field>
        <Field label="Password" hint="At least 12 characters"><input className={inputCls} value={f.password} onChange={set("password")} type="password" /></Field>
        <Field label="Organization"><input className={inputCls} value={f.organization} onChange={set("organization")} /></Field>
        <ErrorNote e={err} />
        <button className="w-full rounded-md bg-slate-900 py-2 text-sm font-medium text-white">Create organization</button>
        <p className="text-xs text-slate-500">Already have an account? <Link href="/login" className="text-sky-700">Sign in</Link></p>
      </form>
    </div>
  );
}
