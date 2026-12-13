import Link from "next/link";

const pillars = [
  ["Impact simulation", "Before an agent acts, see the money that moves, the systems it touches, whether it can be undone and how sure we are."],
  ["Stateful transaction intelligence", "Business intents, cumulative budgets and atomic reservations. One logical operation, one effect, no matter how often the agent retries."],
  ["Cross-system consistency", "Refund, journal entry, CRM, notification and ticket move together. A ticket is never closed before the refund is verified."],
  ["Intelligent recovery", "Unknown outcomes are reconciled against the provider, never blindly retried. Failed downstream steps are repaired, not re-refunded."],
  ["Policy digital twin", "Replay months of historical requests against a candidate policy and see approvals, blocked exposure and false positives before you publish."],
];

export default function Landing() {
  return (
    <div className="bg-white">
      <header className="mx-auto flex max-w-6xl items-center justify-between px-6 py-5">
        <span className="text-lg font-semibold">AgentSentinel</span>
        <nav className="flex gap-4 text-sm"><Link href="/login" className="text-slate-600 hover:text-slate-900">Sign in</Link>
          <Link href="/register" className="rounded-md bg-slate-900 px-3 py-1.5 text-white">Start free</Link></nav>
      </header>
      <section className="mx-auto max-w-6xl px-6 pb-16 pt-12">
        <p className="text-sm font-medium uppercase tracking-wide text-sky-700">AI transaction integrity infrastructure</p>
        <h1 className="mt-3 max-w-3xl text-4xl font-semibold leading-tight text-slate-900">Let AI act. Keep the business in control.</h1>
        <p className="mt-4 max-w-2xl text-lg text-slate-600">AgentSentinel sits between AI agents and the systems that move money. It decides whether an action may run, makes sure it runs exactly once in business terms, proves what happened, and repairs what broke.</p>
        <div className="mt-8 flex gap-3"><Link href="/login" className="rounded-md bg-slate-900 px-4 py-2 text-white">Open the demo console</Link>
          <Link href="/developers" className="rounded-md px-4 py-2 ring-1 ring-slate-300">Developer quickstart</Link></div>
      </section>
      <section className="border-t border-slate-100 bg-slate-50">
        <div className="mx-auto grid max-w-6xl gap-6 px-6 py-14 md:grid-cols-3">
          {pillars.map(([t, d]) => <div key={t}><h3 className="font-medium text-slate-900">{t}</h3><p className="mt-1 text-sm text-slate-600">{d}</p></div>)}
          <div><h3 className="font-medium text-slate-900">Evidence you can verify</h3><p className="mt-1 text-sm text-slate-600">Every decision, approval and provider receipt is written to a per-tenant hash-chained ledger you can verify and export.</p></div>
        </div>
      </section>
      <footer className="mx-auto max-w-6xl px-6 py-8 text-xs text-slate-400">Demo build. All customer, order and payment data in this environment is synthetic. No real money moves.</footer>
    </div>
  );
}
