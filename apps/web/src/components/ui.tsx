"use client";
import Link from "next/link";
import { ReactNode, useState } from "react";
import { ApiError } from "@/lib/api";

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: string; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">{title}</h1>
        {subtitle && <p className="mt-1 max-w-3xl text-sm text-slate-500">{subtitle}</p>}
      </div>
      {actions && <div className="flex gap-2">{actions}</div>}
    </div>
  );
}

export function Card({ title, children, actions, className = "" }: { title?: string; children: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <section className={`rounded-lg border border-slate-200 bg-white ${className}`}>
      {(title || actions) && (
        <div className="flex items-center justify-between border-b border-slate-100 px-4 py-2.5">
          <h2 className="text-sm font-medium text-slate-700">{title}</h2>
          {actions}
        </div>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Stat({ label, value, hint, tone }: { label: string; value: ReactNode; hint?: string; tone?: "bad" | "good" | "warn" }) {
  const c = tone === "bad" ? "text-rose-700" : tone === "good" ? "text-emerald-700" : tone === "warn" ? "text-amber-700" : "text-slate-900";
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3">
      <div className="text-xs uppercase tracking-wide text-slate-500">{label}</div>
      <div className={`mt-1 text-2xl font-semibold tabular-nums ${c}`}>{value}</div>
      {hint && <div className="mt-0.5 text-xs text-slate-400">{hint}</div>}
    </div>
  );
}

const TONES: Record<string, string> = {
  ALLOW: "bg-emerald-50 text-emerald-700 ring-emerald-200", COMMITTED: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  VERIFIED: "bg-emerald-50 text-emerald-700 ring-emerald-200", COMPLETED: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  APPROVED: "bg-emerald-50 text-emerald-700 ring-emerald-200", active: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  PUBLISHED: "bg-emerald-50 text-emerald-700 ring-emerald-200", RESOLVED: "bg-emerald-50 text-emerald-700 ring-emerald-200",
  DENY: "bg-rose-50 text-rose-700 ring-rose-200", DENIED: "bg-rose-50 text-rose-700 ring-rose-200", FAILED: "bg-rose-50 text-rose-700 ring-rose-200",
  revoked: "bg-rose-50 text-rose-700 ring-rose-200", critical: "bg-rose-50 text-rose-700 ring-rose-200", REJECTED: "bg-rose-50 text-rose-700 ring-rose-200",
  MANUAL_RECONCILIATION_REQUIRED: "bg-rose-50 text-rose-700 ring-rose-200", COMPENSATION_FAILED: "bg-rose-50 text-rose-700 ring-rose-200",
  REQUIRE_APPROVAL: "bg-amber-50 text-amber-800 ring-amber-200", PENDING_APPROVAL: "bg-amber-50 text-amber-800 ring-amber-200",
  PENDING: "bg-amber-50 text-amber-800 ring-amber-200", HOLD: "bg-amber-50 text-amber-800 ring-amber-200", suspended: "bg-amber-50 text-amber-800 ring-amber-200",
  OUTCOME_UNKNOWN: "bg-orange-50 text-orange-800 ring-orange-200", REQUIRE_RECONCILIATION: "bg-orange-50 text-orange-800 ring-orange-200",
  REPAIRING: "bg-orange-50 text-orange-800 ring-orange-200", OPEN: "bg-orange-50 text-orange-800 ring-orange-200", high: "bg-orange-50 text-orange-800 ring-orange-200",
  EXECUTING: "bg-sky-50 text-sky-700 ring-sky-200", RESERVED: "bg-sky-50 text-sky-700 ring-sky-200", AUTHORIZED: "bg-sky-50 text-sky-700 ring-sky-200",
  RUNNING: "bg-sky-50 text-sky-700 ring-sky-200", DRAFT: "bg-slate-100 text-slate-700 ring-slate-200", VALIDATED: "bg-sky-50 text-sky-700 ring-sky-200",
};

export function Badge({ v }: { v?: string | null }) {
  if (!v) return <span className="text-slate-400">—</span>;
  return <span className={`inline-flex items-center rounded px-1.5 py-0.5 text-xs font-medium ring-1 ring-inset ${TONES[v] ?? "bg-slate-50 text-slate-700 ring-slate-200"}`}>{v.replaceAll("_", " ")}</span>;
}

export function Table({ cols, rows, empty = "Nothing here yet." }: { cols: (string | ReactNode)[]; rows: ReactNode[][]; empty?: string }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-xs uppercase tracking-wide text-slate-500">
            {cols.map((c, i) => <th key={i} className="px-3 py-2 font-medium">{c}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && <tr><td colSpan={cols.length} className="px-3 py-6 text-center text-slate-400">{empty}</td></tr>}
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-slate-100 last:border-0 hover:bg-slate-50">
              {r.map((c, j) => <td key={j} className="px-3 py-2 align-top">{c}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Json({ v, max = 400 }: { v: unknown; max?: number }) {
  return <pre className="overflow-auto rounded bg-slate-950 p-3 text-xs leading-relaxed text-slate-100" style={{ maxHeight: max }}>{JSON.stringify(v, null, 2)}</pre>;
}

export function Btn({ children, onClick, kind = "default", disabled, type = "button" }: { children: ReactNode; onClick?: () => void | Promise<void>; kind?: "default" | "primary" | "danger"; disabled?: boolean; type?: "button" | "submit" }) {
  const [busy, setBusy] = useState(false);
  const cls = kind === "primary" ? "bg-slate-900 text-white hover:bg-slate-700" : kind === "danger" ? "bg-rose-600 text-white hover:bg-rose-500" : "bg-white text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50";
  return (
    <button type={type} disabled={disabled || busy} className={`rounded-md px-3 py-1.5 text-sm font-medium disabled:opacity-50 ${cls}`}
      onClick={onClick ? async () => { setBusy(true); try { await onClick(); } finally { setBusy(false); } } : undefined}>
      {busy ? "…" : children}
    </button>
  );
}

export function ErrorNote({ e }: { e: unknown }) {
  if (!e) return null;
  const err = e as ApiError;
  return <div className="rounded-md border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800">{err.body?.code ?? err.message}{err.body?.detail ? `: ${typeof err.body.detail === "string" ? err.body.detail : JSON.stringify(err.body.detail)}` : ""}</div>;
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="py-10 text-center text-sm text-slate-400">{what}…</div>;
}

export function A({ href, children }: { href: string; children: ReactNode }) {
  return <Link href={href} className="text-sky-700 hover:underline">{children}</Link>;
}

export function Field({ label, children, hint }: { label: string; children: ReactNode; hint?: string }) {
  return (
    <label className="block text-sm">
      <span className="mb-1 block font-medium text-slate-700">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-xs text-slate-400">{hint}</span>}
    </label>
  );
}

export const inputCls = "w-full rounded-md border border-slate-300 px-2.5 py-1.5 text-sm focus:border-slate-500 focus:outline-none";

export function Notice({ children }: { children: ReactNode }) {
  return <div className="rounded-md border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900">{children}</div>;
}
