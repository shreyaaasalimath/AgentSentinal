# Third-party licensing

AgentSentinel's own code is MIT-licensed (see `LICENSE`). It uses the open-source components below, unmodified, as
libraries or as separate containers. Versions are those resolved in this repository (`uv.lock`,
`apps/web/package-lock.json`) when this file was generated; re-check before a release (`pip-licenses`,
`npx license-checker`).

No source code from other projects or from proprietary products was copied into this repository. The competitor and
open-source review that informed the design is in `docs/research/OPEN_SOURCE_AUDIT.md`.

## Python (direct dependencies)

| Package | Version | License |
|---|---|---|
| fastapi | 0.168.0 | MIT |
| uvicorn | 0.56.0 | BSD-3-Clause |
| pydantic | 2.14.4 | MIT |
| pydantic-settings | 2.16.4 | MIT |
| sqlalchemy | 2.1.10 | MIT |
| psycopg | 3.3.10 | LGPL-3.0-only |
| alembic | 1.20.1 | MIT |
| httpx | 0.29.0 | BSD-3-Clause |
| pyjwt | 2.15.1 | MIT |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| argon2-cffi | 25.1.0 | MIT |
| prometheus-client | 0.26.0 | Apache-2.0 AND BSD-2-Clause |
| opentelemetry-api | 1.46.1 | Apache-2.0 |
| opentelemetry-sdk | 1.46.1 | Apache-2.0 |
| email-validator | 2.4.0 | The Unlicense (Unlicense) |
| anthropic | 2.20.0 | Apache Software License |
| openai | 3.68.0 | Apache-2.0 |
| pytest | 9.2.0 | MIT |
| hypothesis | 6.173.2 | MPL-2.0 |
| ruff | 0.17.7 | MIT |
| pip-audit | 2.10.1 | Apache Software License |
| bandit | 1.9.4 | Apache-2.0 |

`anthropic` and `openai` are only installed with the optional `ai` extra. `psycopg` is LGPL-3.0: it is used as an
unmodified, dynamically imported library, which LGPL permits in software under other licenses; if you ship a modified psycopg,
its LGPL obligations apply to that modification. `hypothesis` (MPL-2.0) is a test-only dependency and is not shipped.

## Web console and TypeScript SDK

| Package | Version | License |
|---|---|---|
| next | 16.5.1 | MIT |
| react / react-dom | 19.3.1 | MIT |
| recharts | 3.11.3 | MIT |
| @xyflow/react | 13.1.0 | MIT |
| tailwindcss | 4.3.5 | MIT |
| typescript (dev) | 5.9.3 | Apache-2.0 |

The TypeScript SDK has no runtime dependencies.

## Go gateway

Standard library only (BSD-3-Clause, the Go license). No third-party modules.

## Containers

| Image | License |
|---|---|
| openpolicyagent/opa:1.23.0 | Apache-2.0 |
| pgvector/pgvector:pg16 (PostgreSQL + pgvector) | PostgreSQL License + PostgreSQL License |
| python:3.13-slim, node:22-slim, golang:1.24, distroless/static | PSF / MIT / BSD-3-Clause / Apache-2.0 (plus Debian package licenses) |
