# ToLLma Positioning & Messaging

Date: 2026-12-02. Every claim below resolves to a code `file:line` (audit doc) or a competitor source (research doc). Anything without a pointer is banned until verified.

## Identity

- Name: **ToLLma**. Positioning: "The Open Source AI Gateway for Models and Agents" (`landing/src/lib/site.ts:18`).
- Headline: "One Gateway for All Your AI Models & Agents" (`landing/src/lib/site.ts:19`). License: Apache 2.0 (`:21`; `LICENSE:190`).
- What it is in one sentence: a self-hosted gateway that puts every model call behind one OpenAI-compatible endpoint with keys, hard budgets, guardrails, cost truth, and a chat workspace — in a single Compose file.

## Audience (primary → secondary)

1. **Platform teams giving many developers governed LLM access** (LiteLLM's audience too — meet them head-on with the chat+ledger story they lack).
2. **Self-hosting-first teams** (data-plane control: keys and spend stay on your infra; Apache-2.0, no per-seat gate).
3. **AI-agent builders** needing tool/MCP governance, approvals, bounded runs, and evals next to the gateway — not in a separate SaaS.

## Value propositions (each with proof)

1. **One endpoint, every provider family.** `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, plus images/video and `/v1/me`, `/v1/models` — OpenAI, Anthropic, Gemini, Vertex, Bedrock, and any OpenAI-compatible backend. Proof: `backend/src/tollms/api/public_gateway/router.py:216-341`; families in `backend/src/tollms/services/gateway/factory.py:28-47`.
2. **Budgets that actually stop spend.** Atomic micro-USD counters, pre-provider 403, no overage; daily/monthly/lifetime + per-model caps. Proof: `backend/src/tollms/services/gateway/limits.py:1-47,376-460`.
3. **Keys you can hand out safely.** SHA-256 hashed, shown once, rotatable; per-key rate windows; IP allow/deny; per-model permissions. Proof: `backend/src/tollms/api/keys/router.py:66-157`.
4. **Guardrails in the request path, not after the fact.** Deterministic → non-LLM → LLM escalation, monitor/warn/block, pre/post stages, global/provider/key scope, trigger ledger. Proof: `backend/src/tollms/models/guardrail.py:29-81`; `backend/src/tollms/api/guardrails/router.py:52-230`. (Fix `site.ts:87-105` naming first — see audit §3.)
5. **Cost truth, no markup story required.** Repository-priced ledger with `models.dev` pins; provider rates pass through; you pay infra + provider spend. Proof: `backend/src/tollms/services/gateway/costing.py:21-36,108-135`. Never attach a $ figure.
6. **A workspace, not just an API.** Streaming chat with reasoning display, attachments, FTS search, shares, MD/JSON/PDF exports — the surface gateway rivals don't ship. Proof: frontend `c/[conversationId]/`; `backend/src/tollms/api/exports/router.py:19-56`.
7. **Trust built in.** DSR/consent/retention/erasure, versioned legal docs, incident intake, public subprocessors. Proof: `backend/src/tollms/api/privacy/router.py:69-160`; `backend/src/tollms/api/legal/router.py:15-57`; `backend/src/tollms/api/incidents/router.py:30-67`.
8. **Agents with brakes.** Bounded runs, tool/MCP governance, human approvals (no self-approval), scoped secrets, worker evals with failure analysis. Proof: `backend/src/tollms/api/agents/router.py:37-292`; `backend/src/tollms/api/tools/router.py:99-124`; `backend/src/tollms/api/evals/router.py:115-184`.

## Differentiators (vs whom, exactly)

1. **vs LiteLLM** (closest rival): ToLLma adds the chat workspace, per-key analytics + shares/exports story, and a curated Models.dev-synced repository where LiteLLM passes prices through. Concede: 100+ providers and fallback-router maturity lead theirs.
2. **vs Portkey**: ToLLma's governance + analytics ship in the OSS self-host, not split across an OSS/hosted line with frozen public pricing. Concede: provider breadth (250+ claimed) and hosted semantic cache.
3. **vs OpenRouter / Vercel / Cloudflare**: self-hosted data-plane control + hard-budget ledger vs managed-only, fee-or-lock-in packaging. Never quote their fees on-page (unknowns list); say "your infra, your keys."
4. **vs Helicone / Langfuse / LangSmith**: policy enforcement at request time (403s, IP rules, budgets) vs observability-after-the-fact. Position Langfuse as complementary evals depth, not a rival to beat.
5. **vs Open WebUI**: gateway ledger (keys/budgets/analytics) where it has chat only — complementary pairing story ("pair it with a gateway"), plus OSI-approved Apache-2.0 vs source-available branding clause.
6. **vs Kong**: Compose-up simplicity vs enterprise API-management weight; model-cost ledger vs generic API gateway plugins. Never publish Kong $ figures.
7. **vs Lago / OpenMeter**: they own billing/invoicing; ToLLma owns the gateway 403. V2 billing = Lago-compatible export/consumption, not a replacement.

## Banned claims (never publish)

- No superiority without evidence ("fastest", "most secure", "best", "only" — except the narrow, cited "only self-hosted Apache-2.0 stack combining gateway + chat + per-key analytics + admin in one Compose file").
- No roadmap-as-available: SSO/SAML/SCIM, Stripe/plans billing, webhooks, Rust edge serving, SDK/CLI — all absent; V2 framing only ("Planned", never dated, never priced).
- No fake metrics: no stars/users/tokens counts, no testimonials, no benchmark wins, no $ figures for ToLLma or rivals (rival $ live only in the research file with dates, never on the landing page).
- No rival FUD: never claim a rival lacks hard 403s/rate limits (marked unknown); claim what ToLLma HAS.
- No live-Rust claims: Python gateway serves; Rust is staged (`routes.rs:1-14`, images/video → 422).
- No gateway links until verified: all outbound links are placeholders (`site.ts:8-15`, `IS_PLACEHOLDER_LINKS=true`); `GATEWAY_BASE` (`site.ts:24`) unverified for publication.
- No guardrail engine names on-page until `site.ts:87-105` is reconciled with `models/guardrail.py:29-81` (`deterministic` vs `internal`, missing `warn`, scope naming).
- License: Apache-2.0 for backend/frontend/landing; do not extend the claim to `rust/gateway` packaging until the missing `license` field lands.
