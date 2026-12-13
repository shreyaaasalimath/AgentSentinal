# Competitor Analysis — AI agent security and governance

Access date for all sources: **2026-12-12** (UTC). Research method: vendor documentation, vendor press releases,
trade-press coverage (Help Net Security, InfoQ), and primary specifications. Several pages were read through a
fetch tool that returned cached copies; the retrieval timestamp is noted where the tool reported it.

> **Rules applied in this document**
> * "Confirmed" means a public, vendor-controlled or primary source describes the capability.
> * "Partial" means a related capability is described, but not the specific behaviour listed.
> * "Not documented publicly" means we found no public description. **It does not mean the vendor lacks it.**
>   Marketing pages omit a lot, and enterprise products frequently ship features before documenting them.
> * Nothing here is based on hands-on testing of any competitor product. We had no access to any of them.

## 1. Vendors and primary sources

| Vendor / project | What the public material describes | Sources |
|---|---|---|
| **Zenity** | Agent inventory and posture; "Runtime Boundaries" that "evaluate every AI action in real time, determining whether it should proceed, be blocked, or be terminated", assessed against the agent's "broader execution history, analyzing its intent, identity, requested action, accessed data, tools"; AI DFIR that "reconstructs every AI decision chain". | https://www.helpnetsecurity.com/2026/07/27/zenity-exposure-management-runtime-boundaries/ ; https://www.helpnetsecurity.com/2026/03/24/zenity-ai-agents-contextual-security/ ; https://www.zenity.io/platform |
| **Lakera (now Check Point AI Agent Security / AI Guardrails)** | Guard API detectors: prompt attacks (incl. in tool responses and tool descriptions), data leakage/PII, content, malicious links, a "Dangerous Deviation" detector for actions outside the agent's mandate, tool allow/deny lists, enforce vs. log project modes. | https://docs.lakera.ai/guard ; https://www.lakera.ai/new-agent-security |
| **Lasso Security** | Open-source MCP gateway (proxy) with request/response guardrails, tracking and visibility; commercial AI gateway security. | https://www.lasso.security/resources/lasso-releases-first-open-source-security-gateway-for-mcp ; https://github.com/lasso-security/mcp-gateway |
| **Noma Security** | "Enterprise Agentic Registry", distinct agent identities, Approved / Requires Review / Blocked governance states, tool-level approval, runtime AI detection and response (prompt injection, exfiltration, scope violations). Partnership material on AWS AgentCore Gateway runtime governance. | https://www.helpnetsecurity.com/2026/06/02/noma-brings-visibility-and-access-governance-to-ai-agents-and-mcp-servers/ ; https://aws.amazon.com/blogs/apn/runtime-governance-for-ai-agents-with-noma-security-and-agentcore-gateway/ |
| **Palo Alto Networks Prisma AIRS 3.0** | Agent Runtime Security (tool misuse, memory manipulation, adversarial instructions), AI Agent Gateway ("Every agent interaction is enforced through centralized policies"), Agent Identity Security. | https://www.paloaltonetworks.com/blog/2026/03/prisma-airs-3-0/ ; https://www.paloaltonetworks.com/prisma/prisma-ai-runtime-security |
| **Microsoft Agent 365** | Agent registry, Entra-based access, tool connection controls, approval workflows and policy templates for agent publishing, Purview activity records, Defender threat blocking, Copilot-credit spending limits per user/group. | https://learn.microsoft.com/microsoft-agent-365/overview (cached 2026-12-10) ; https://microsoft.com/en-us/security/blog/2026/05/01/microsoft-agent-365-now-generally-available-expands-capabilities-and-integrations |
| **Microsoft Agent Governance Toolkit (OSS, MIT)** | Seven packages: stateless policy engine (YAML / Rego / Cedar), agent identity and trust scoring, "execution rings, saga orchestration and a kill switch", SRE (SLOs, circuit breakers, chaos), compliance mapping. | https://opensource.microsoft.com/blog/2026/04/02/introducing-the-agent-governance-toolkit/ |
| **NVIDIA OpenShell (OSS)** | Sandboxed agent runtime: process/syscall, filesystem (Landlock), hot-reloadable network egress policy, credential placeholders resolved only at authorised endpoints. Infrastructure-level, not business-level. | https://docs.nvidia.com/openshell/about/overview (cached 2026-12-12) |
| **Mountain Theory** | Per-action check before execution: "allowed, held for a person to decide, or blocked"; plain-English rules; PII and injection defence; workaround detection; decision logging. | https://mountaintheory.ai/capabilities/ ; https://mountaintheory.ai/ |
| **Operant AI** | Endpoint Protector / MCP Gateway: AI and MCP registry, runtime RBAC for MCP clients/servers/tools, "Intent and Scope Guards", inline PII/PCI/PHI policies, rate limiting and token throttling. | https://www.helpnetsecurity.com/2026/05/04/operant-ai-endpoint-protector-secures-ai-agents-and-mcp-tools/ ; https://siliconangle.com/2025/06/16/operant-ai-expands-gatekeeper-platform-mcp-gateway-ai-runtime-security |
| **Straiker** | Discover AI (agent/MCP inventory, MCP vulnerability detection), Defend AI (runtime action tracing for injection, tool misuse, unauthorised and destructive actions; monitor or inline-block). Vendor latency/accuracy figures are unverified. | https://www.helpnetsecurity.com/2026/03/23/straiker-discover-ai/ |
| **"IntentGuard" / intent-aware protection research** | We did not find a single product named IntentGuard with public documentation. The closest primary source is Microsoft research "Intent-Aware Protection for AI Agents" (Intent Profiles; pre- and post-execution detection; benchmark built from synthetic and LLM-generated samples). Several unrelated small OSS packages use similar names. | https://arxiv.org/pdf/2611.16122 ; https://pypi.org/project/agent-intent-guard/ |
| **AWS Bedrock AgentCore Policy + Dogwood (OSS, Apache-2.0)** | Cedar policies on every gateway tool call, default-deny / forbid-wins, schema validation, automated analysis, NL-to-Cedar authoring. **Dogwood** adds *temporal* conditions over a policy session: `formerly`, `count_within`, `count_distinct_within`, `sum_within` (running totals). AWS notes the reference interpreter is not for production and that request-summing vs response-summing matters under concurrency. | https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-core-concepts.md ; https://infoq.com/news/2026/08/aws-dogwood-agent-policy |
| **Agentic payment protocols** | Google **AP2**: signed Intent Mandate and Cart Mandate as verifiable credentials, giving a non-repudiable authorisation chain. **ACP** (Stripe + OpenAI): checkout and delegated payment between agent, merchant and PSP. Neither describes refund reconciliation or downstream consistency in the pages we read. | https://cloud.google.com/blog/products/ai-machine-learning/announcing-agents-to-payments-ap2-protocol/ ; https://docs.stripe.com/agentic-commerce/protocols/acp |
| **Budget proxies (OSS)** | e.g. `mcp-budget` (MIT): call-count limits per time window and loop detection for MCP. Counts calls, not money; concurrency-safety not documented. | https://pypi.org/project/mcp-budget/ |

## 2. Verified capability matrix

Legend: **C** confirmed in public material · **P** partially / related capability described · **ND** not documented
publicly (unknown, not absent) · **n/a** out of the product's stated scope.

| Capability | Zenity | Lakera/CP | Lasso | Noma | Prisma AIRS | MS Agent 365 | MS AGT (OSS) | OpenShell | Mountain Theory | Operant | Straiker | AgentCore Policy/Dogwood |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Agent inventory / identity | C | C | P | C | C | C | C | P | ND | C | C | C (principals) |
| Per-call tool authorisation | C | C | C | C | C | C | C | P (network) | C | C | C | C |
| Prompt-injection detection | C | C | C | C | C | C | P | n/a | C | C | C | P (guardrails) |
| **Stateful business-intent tracking** | P (intent + execution history) | P (mandate deviation) | ND | ND | ND | ND | ND | n/a | ND | P (intent guards) | ND | P (session history) |
| **Cross-system transaction integrity** | ND | ND | ND | ND | ND | ND | P (saga orchestration) | n/a | ND | ND | ND | ND |
| **Cumulative financial risk enforcement** | ND | ND | ND | ND | ND | P (Copilot credit limits, not business money) | ND | n/a | ND | ND | ND | **C** (`sum_within` running totals) |
| **Atomic budget reservations (concurrency-safe money)** | ND | ND | ND | ND | ND | ND | ND | n/a | ND | ND | ND | P (AWS documents the concurrency pitfall; reservation semantics not documented) |
| **Pre-execution business impact simulation** | ND | ND | ND | ND | ND | ND | ND | n/a | ND | ND | ND | ND |
| **Verified external execution (receipt verification)** | ND | ND | ND | ND | ND | ND | ND | n/a | ND | ND | ND | ND |
| **Semantic duplicate detection** | ND | ND | ND | ND | ND | ND | ND | n/a | P ("checks the workaround too") | ND | ND | ND |
| **Unknown-outcome reconciliation** | ND | ND | ND | ND | ND | ND | ND | n/a | ND | ND | ND | ND |
| **Safe compensation** | ND | ND | ND | ND | ND | ND | P (saga) | n/a | ND | ND | ND | ND |
| **Historical policy simulation (digital twin)** | ND | P (log-only mode) | ND | ND | ND | ND | ND | n/a | ND | ND | ND | P (log/enforce modes; automated analysis) |
| **Customer-specific business invariants** | P (enterprise policy) | P (custom NL guardrails) | ND | ND | P (central policies) | P (policy templates) | P (Rego/Cedar) | n/a | P (plain-English rules) | P | ND | P (Cedar conditions on tool inputs) |
| Human-in-the-loop hold | ND | ND | ND | P (Requires Review for agents) | ND | P (publish approvals) | ND | P (network approval) | C | ND | ND | C (temporal "prior approval") |
| Tamper-evident audit | ND | P (logs) | ND | ND | P (traceability) | P (Purview record) | P (compliance) | ND | P (decision log) | ND | ND | ND |

## 3. What the evidence supports

1. **Per-call authorisation, identity, discovery and prompt-injection defence are crowded and well-funded.**
   AgentSentinel must not compete there; it integrates with or sits behind such controls.
2. **Session-level cumulative constraints are no longer unique.** AWS Dogwood (Aug 2026) ships running totals and
   counts over a policy session, and Zenity describes evaluation against execution history. Our differentiation is
   therefore not "stateful policy" by itself, but *money-correct* state: reservations held atomically in a
   transactional store, scoped to intent / agent / tenant / resource, released or committed only on verified
   provider outcomes.
3. **We found no public description, from any vendor reviewed, of**: provider-receipt verification, unknown-outcome
   reconciliation, refund-specific duplicate prevention across idempotency-key expiry, downstream repair of
   accounting/CRM after a committed payment, or replay of historical transactions against a draft policy with
   measured approval-workload deltas. These are *potential* differentiators, subject to the caveat above.
4. **Payment protocols (AP2, ACP) solve authorisation provenance for purchases**, not the post-authorisation
   lifecycle (timeouts, partial failures, refunds, reconciliation). AgentSentinel can consume an AP2 Intent Mandate as
   one input to its business intent object in future work.

## 4. Unverified assumptions (explicitly flagged)

* We assume enterprise buyers in fintech/e-commerce experience refund duplication and reconciliation pain from
  agent-initiated operations. **This is a hypothesis to validate in customer discovery** (see
  `docs/business/CUSTOMER_DISCOVERY_SCRIPT.md`), not a measured fact.
* We assume vendors focused on security teams will not quickly add finance-grade reconciliation. Some (Zenity,
  AWS) clearly could. See `DEFENSIBILITY.md`.
* Vendor-reported metrics (e.g. Straiker latency/accuracy) are quoted only as vendor claims.
