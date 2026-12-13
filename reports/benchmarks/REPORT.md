# Load benchmark (through the Go gateway)

Generated 2026-12-13T01:34:23.466317+00:00 on 4 CPUs (Linux-6.18.44-fc-v1607-x86_64-with-glibc2.39). Everything ran on one host.

* All components on one host: gateway, API (2 uvicorn workers), worker, OPA, Postgres (Docker), simulators.
* decision_dry_run = full decision pipeline incl. live simulation reads and ledger write, no execution.
* execute_and_verify = decision + reservation + provider refund + verification + saga enqueue, synchronous wait for the verified receipt.
* Refund amount 100 minor units per request; one intent per order (created outside the timed region).

| Path | Concurrency | OK / requests | Throughput (req/s) | p50 ms | p95 ms | p99 ms |
|---|---|---|---|---|---|---|
| decision_dry_run | 1 | 40/40 | 16.9 | 58.6 | 71.8 | 79.9 |
| decision_dry_run | 8 | 40/40 | 34.6 | 210.1 | 327.1 | 393.3 |
| decision_dry_run | 32 | 40/40 | 27.4 | 941.0 | 1383.4 | 1401.5 |
| execute_and_verify | 1 | 40/40 | 4.0 | 267.0 | 325.7 | 346.3 |
| execute_and_verify | 8 | 40/40 | 7.0 | 1047.0 | 1416.1 | 1496.5 |
| execute_and_verify | 32 | 40/40 | 8.7 | 2655.3 | 3471.2 | 3571.8 |

Server-side, all decisions in this run (recorded per decision):

* policy evaluation (OPA) p50 3.08 ms, p95 19.81 ms
* full decision p50 175.07 ms, p95 1304.54 ms
* provider call p50 26.0 ms, p95 45.0 ms

The p95 < 50 ms decision target is compared against the server-side full-decision p95 above. Client-observed numbers include the gateway hop, token verification and HTTP overhead.
