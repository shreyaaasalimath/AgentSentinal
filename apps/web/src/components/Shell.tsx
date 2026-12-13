"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ReactNode, createContext, useContext } from "react";
import { api, useApi } from "@/lib/api";

const NAV: [string, [string, string][]][] = [
  ["Operate", [["/dashboard", "Overview"], ["/operations", "Operations"], ["/approvals", "Approvals"], ["/recovery", "Recovery"],
    ["/intents", "Intents"], ["/exposure", "Exposure & budgets"]]],
  ["Govern", [["/agents", "Agents"], ["/policies", "Policies"], ["/twin", "Policy twin"], ["/simulate", "Impact simulator"],
    ["/graph", "Dependency graph"], ["/connectors", "Connectors"]]],
  ["Investigate", [["/incidents", "Incidents"], ["/ledger", "Evidence ledger"]]],
  ["Organization", [["/settings", "Settings"], ["/team", "Team"], ["/billing", "Billing"], ["/developers", "Developers"], ["/onboarding", "Onboarding"]]],
];

type Me = { user: { email: string; name: string }; tenant: { name: string; slug: string; mode: string; settings: any }; role: string; tenants?: any[] };
const MeCtx = createContext<Me | null>(null);
export const useMe = () => useContext(MeCtx);

export default function Shell({ children }: { children: ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const { data: me } = useApi<Me>("/api/auth/me");
  if (!me) return <div className="p-10 text-sm text-slate-400">Loading…</div>;
  const stopped = me.tenant.settings?.emergency_stop;
  return (
    <MeCtx.Provider value={me}>
      <div className="flex min-h-screen">
        <aside className="sticky top-0 flex h-screen w-56 shrink-0 flex-col overflow-y-auto bg-slate-900 text-slate-300">
          <Link href="/dashboard" className="px-4 py-4 text-base font-semibold text-white">AgentSentinel</Link>
          <div className="px-4 pb-3 text-xs text-slate-400">{me.tenant.name}<br /><span className="text-slate-500">{me.role.replaceAll("_", " ")}</span></div>
          <nav className="flex-1 px-2 pb-4">
            {NAV.map(([group, items]) => (
              <div key={group} className="mb-3">
                <div className="px-2 pb-1 text-[10px] uppercase tracking-wider text-slate-500">{group}</div>
                {items.map(([href, label]) => (
                  <Link key={href} href={href} className={`block rounded px-2 py-1.5 text-sm ${path?.startsWith(href) ? "bg-slate-800 text-white" : "hover:bg-slate-800/60 hover:text-white"}`}>{label}</Link>
                ))}
              </div>
            ))}
          </nav>
          <div className="border-t border-slate-800 px-4 py-3 text-xs">
            <div className="truncate text-slate-400">{me.user.email}</div>
            <button className="mt-1 text-slate-400 hover:text-white" onClick={async () => { await api("/api/auth/logout", { method: "POST", body: {} }); router.push("/login"); }}>Sign out</button>
          </div>
        </aside>
        <main className="min-w-0 flex-1">
          <div className={`flex items-center gap-3 border-b px-6 py-2 text-xs ${stopped ? "border-rose-300 bg-rose-600 text-white" : "border-slate-200 bg-white text-slate-500"}`}>
            {stopped ? <b>EMERGENCY STOP ACTIVE — new consequential actions are denied</b> : <span>Mode: <b className="text-slate-800">{me.tenant.mode}</b></span>}
            <span className="ml-auto">Synthetic demo data · local simulators</span>
          </div>
          <div className="mx-auto max-w-7xl px-6 py-6">{children}</div>
        </main>
      </div>
    </MeCtx.Provider>
  );
}
