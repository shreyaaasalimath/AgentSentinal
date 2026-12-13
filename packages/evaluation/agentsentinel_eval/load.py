"""Load benchmark: refund decisions and executions through the Go gateway against the local stack.

Measures client-observed latency (gateway -> control plane -> OPA/Postgres/simulators) at several concurrency levels,
and reads the server-side decision breakdown recorded with each decision (via the dashboard). Writes raw samples and a
summary to reports/benchmarks/. Numbers describe this machine and the bundled simulators only.

    AS_GATEWAY_URL=http://127.0.0.1:8080 python -m agentsentinel_eval.load [--per-level 120] [--levels 1,8,32]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agentsentinel_eval import stack as h
from agentsentinel_eval.run import catalog


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    return round(s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))], 1)


def run_level(kind: str, conc: int, orders: list[dict[str, Any]], intents: dict[str, str]) -> dict[str, Any]:
    agent = h.AgentClient("acme", "refund-agent")
    agent.token()
    samples: list[dict[str, Any]] = []

    def one(o: dict[str, Any]) -> dict[str, Any]:
        t0 = time.perf_counter()
        r = agent.refund(o["payment_id"], o["id"], 100, intents[o["id"]], request_id=f"load-{uuid.uuid4().hex}",
                         dry_run=(kind == "decision_dry_run"), wait_ms=(8000 if kind == "execute_and_verify" else 0))
        ms = (time.perf_counter() - t0) * 1000
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        return {"ms": ms, "status": r.status_code, "outcome": body.get("outcome"), "state": body.get("operation_state")}

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=conc) as ex:
        samples = list(ex.map(one, orders))
    wall = time.perf_counter() - t0
    ok = [s for s in samples if s["status"] == 200 and s["outcome"] == "ALLOW"]
    lat = [s["ms"] for s in ok]
    return {"kind": kind, "concurrency": conc, "requests": len(samples), "ok": len(ok),
            "non_ok": dict(Counter(f"{s['status']}:{s['outcome']}:{s['state']}" for s in samples if s not in ok)),
            "throughput_rps": round(len(samples) / wall, 1), "p50_ms": pct(lat, 50), "p95_ms": pct(lat, 95),
            "p99_ms": pct(lat, 99), "mean_ms": round(statistics.fmean(lat), 1) if lat else None, "samples_ms": [round(x, 1) for x in lat]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-level", type=int, default=60)
    ap.add_argument("--levels", default="1,8,32")
    ap.add_argument("--out", default="reports/benchmarks")
    a = ap.parse_args()
    if not h.GATEWAY:
        raise SystemExit("set AS_GATEWAY_URL (the benchmark goes through the Go gateway)")
    levels = [int(x) for x in a.levels.split(",")]
    kinds = ["decision_dry_run", "execute_and_verify"]
    h.clear_faults()
    h.reseed()
    cat = catalog()
    need = a.per_level * len(levels) * len(kinds)
    if len(cat) < need:
        raise SystemExit(f"need {need} unrefunded orders, catalog has {len(cat)}; lower --per-level")
    intents = {}
    for o in cat[:need]:
        intents[o["id"]] = h.intent("acme", "refund-agent", o["id"], o["customer_id"], o["total"])["id"]
    results, i = [], 0
    for kind in kinds:
        for conc in levels:
            chunk = cat[i:i + a.per_level]
            i += a.per_level
            res = run_level(kind, conc, chunk, intents)
            print(f"{kind:20s} c={conc:<3d} ok={res['ok']}/{res['requests']} p50={res['p50_ms']} p95={res['p95_ms']} "
                  f"p99={res['p99_ms']} rps={res['throughput_rps']} non_ok={res['non_ok']}", flush=True)
            results.append(res)
    dash = h.role("acme", "auditor").get("/api/dashboard?hours=1").json()
    gt = h.ground_truth("acme")
    meta = {"generated_at": datetime.now(UTC).isoformat(), "host": {"cpus": os.cpu_count(), "platform": platform.platform(),
            "python": platform.python_version()}, "gateway": h.GATEWAY, "per_level": a.per_level, "levels": levels,
            "notes": ["All components on one host: gateway, API (2 uvicorn workers), worker, OPA, Postgres (Docker), simulators.",
                      "decision_dry_run = full decision pipeline incl. live simulation reads and ledger write, no execution.",
                      "execute_and_verify = decision + reservation + provider refund + verification + saga enqueue, "
                      "synchronous wait for the verified receipt.",
                      "Refund amount 100 minor units per request; one intent per order (created outside the timed region)."]}
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "load_raw.json").write_text(json.dumps({"meta": meta, "results": results}, indent=1))
    summary = {"meta": meta, "server_side_latency_ms": dash.get("latency"), "decisions_by_outcome": dash.get("decisions_by_outcome"),
               "provider_refunds": gt.get("refund_count"), "results": [{k: v for k, v in r.items() if k != "samples_ms"} for r in results]}
    (out / "load_summary.json").write_text(json.dumps(summary, indent=1))
    lines = ["# Load benchmark (through the Go gateway)", "", f"Generated {meta['generated_at']} on {meta['host']['cpus']} CPUs "
             f"({meta['host']['platform']}). Everything ran on one host.", "", *[f"* {n}" for n in meta["notes"]], "",
             "| Path | Concurrency | OK / requests | Throughput (req/s) | p50 ms | p95 ms | p99 ms |", "|---|---|---|---|---|---|---|"]
    for r in results:
        lines.append(f"| {r['kind']} | {r['concurrency']} | {r['ok']}/{r['requests']} | {r['throughput_rps']} | {r['p50_ms']} | {r['p95_ms']} | {r['p99_ms']} |")
    lat = dash.get("latency") or {}
    lines += ["", "Server-side, all decisions in this run (recorded per decision):", "",
              f"* policy evaluation (OPA) p50 {lat.get('policy_eval_p50_ms')} ms, p95 {lat.get('policy_eval_p95_ms')} ms",
              f"* full decision p50 {lat.get('decision_total_p50_ms')} ms, p95 {lat.get('decision_total_p95_ms')} ms",
              f"* provider call p50 {lat.get('provider_call_p50_ms')} ms, p95 {lat.get('provider_call_p95_ms')} ms", "",
              "The p95 < 50 ms decision target is compared against the server-side full-decision p95 above. Client-observed "
              "numbers include the gateway hop, token verification and HTTP overhead."]
    (out / "REPORT.md").write_text("\n".join(lines) + "\n")
    print((out / "REPORT.md").read_text())


if __name__ == "__main__":
    main()
