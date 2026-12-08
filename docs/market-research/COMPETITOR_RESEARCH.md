# ToLLma Competitor Research — Landing-Page Revamp Mission

Date: 2026-12-02 (source access date for all web sources unless noted).
Scope: one file ONLY — `docs/market-research/COMPETITOR_RESEARCH.md`. No code, no shell, no DB.
Method: official pricing/docs pages fetched directly where possible; secondary review sites used only where official pages are gated or in transition. Conflicting sources resolved in favor of official site/docs/repo/pricing. Every capability claim carries source URL + title + date + confidence. Unknowns are marked `unknown`, never filled in.

## 1. Evaluation dimensions (A–G)

| Dim | Name | What it covers (ToLLma V1 baseline in brackets) |
|---|---|---|
| A | Gateway & provider coverage | Unified OpenAI/Anthropic-compatible endpoint, provider families, endpoints (chat/responses/messages/images/video) [ToLLma: 6 families, `/v1` x8 routes] |
| B | Model intelligence / catalog / routing | Model registry, pricing/capability metadata, discovery, fallback/load-balance routing [ToLLma: Models.dev sole catalog source, per-model pricing/capability overrides, ambiguous-id 422] |
| C | Governance: keys, budgets, limits, guardrails, RBAC/orgs | API keys, hard budgets, rate limits, IP rules, per-model permissions, guardrails, orgs/teams/RBAC [ToLLma V1: budgets hard-403 no overage, rpm/rph/rpd + tpm/tpd, IP allow/deny, single platform-admin flag; orgs/RBAC/billing = V2 Planned] |
| D | Observability: analytics, cost telemetry, tracing, evals | Usage/cost dashboards, per-key analytics, tracing/spans, evals, prompt management [ToLLma V1: user + per-key analytics, CSV/XLSX/JSON exports, 60s Valkey cache; no traces/evals/prompts yet] |
| E | Workspace / DX: chat UI, public API compat, sharing, SDKs | Chat UX, streaming, attachments, search, shares, exports, SDK compat [ToLLma V1: streaming chat, reasoning display, attachments, FTS search, share links, MD/JSON/PDF exports, OpenAI/Anthropic SDK compat] |
| F | Deployment & openness | Self-hosting, license, Docker/K8s, SSO/auth, data residency [ToLLma: self-hosted Docker Compose, Apache-2.0, email+Google OAuth, verification gate] |
| G | Agent readiness | Tools/MCP, RAG/KB, memory, agent runs/approvals [ToLLma: Planned V2 only — unified pipeline + request ledger is the foundation] |

## 2. Classification summary

| Competitor | Class | One-line relevance |
|---|---|---|
| LiteLLM | direct | Closest OSS unified gateway rival: 100+ providers, virtual keys, budgets, fallbacks |
| Portkey AI Gateway | direct | Closest OSS gateway + observability rival, now folding into Palo Alto Prisma AIRS |
| OpenRouter | partial | Managed unified API with routing/fallback; no self-host, no chat workspace |
| Helicone | partial | Proxy-first observability + gateway (caching, fallbacks, rate limits); no chat workspace |
| Vercel AI Gateway | partial | Zero-markup managed gateway tied to Vercel/AI SDK; no self-host |
| Cloudflare AI Gateway | partial | Free analytics/caching/rate-limit proxy in front of your own keys; no billing ledger |
| Langfuse | adjacent | OSS observability/evals/prompts leader; gateway is ingest, not policy enforcement |
| LangSmith | adjacent | LangChain-native observability/evals/prompt hub; proprietary, self-host Enterprise-only |
| Open WebUI | adjacent | Self-hosted chat UI leader; chat only, no gateway policy/budgets |
| Lago | adjacent | OSS usage-billing engine ToLLma V2 billing will compete/complement |
| OpenMeter | adjacent | OSS metering + entitlement checks, now Kong Konnect Metering & Billing |
| Kong AI Gateway | enterprise-oss | Enterprise API-management AI gateway (OSS core + Konnect SaaS + Enterprise on-prem) |

## 3. Direct competitors

### 3.1 LiteLLM (BerriAI) — direct
- Description: Open-source Python SDK + self-hosted LLM gateway proxy; one OpenAI-format interface to 100+ providers with Router retry/fallback/load-balancing, virtual keys, guardrails, caching, MCP/A2A gateways. (High)
- A: 100+ providers via OpenAI format; proxy is OpenAI-compatible drop-in. (High)
- B: Router with fallbacks, load balancing, auto-router; spend tracking per key/team/user; custom pricing support. (High)
- C: Virtual keys with per-key/team/user budgets, RPM/TPM rate limits, guardrails (PII masking, content filtering); SSO/SAML, SCIM, audit logs, JWT auth are Enterprise-only. (High for OSS list, Medium for Enterprise boundary)
- D: Request/response logging, Prometheus metrics, OTEL + Langfuse/LangSmith/Helicone callbacks; deeper evals/prompts live in integrated tools, not LiteLLM itself. (Medium-High)
- E: No end-user chat UI — Admin UI for keys/spend, SDK-first DX. (High)
- F: Self-host via pip/Docker; core MIT, enterprise directory separately licensed; SSO free up to 5 users. (High)
- G: MCP Gateway + Agent (A2A) gateway, tool-calling passthrough. (Medium-High)
- Pricing: open-source $0 forever, no token markup (infra + upstream provider spend only); Enterprise quote-only annual (request-capacity based, never per-token; third-party bands $500–$1,000+/mo cited but NOT on official price cards → treat as Low). (High for $0/MIT, Low for dollar bands)
- Licensing: MIT core; enterprise directory proprietary. (High)
- Deployment: self-hosted (your infra); Enterprise adds air-gapped option. (High)
- Target audience: platform teams giving many developers governed LLM access. (Medium)
- Differentiators vs ToLLma: 100+ providers vs ToLLma's 6 families; mature fallback/load-balance router; no built-in chat workspace, conversation analytics, or share/export story — ToLLma's chat + per-key analytics + shares is the gap to press. (Medium-High)
- Sources (accessed 2026-12-02):
  - https://docs.litellm.ai/docs/ — "LiteLLM Docs — Getting Started" (official; gateway/SDK/keys/guardrails/MCP claims; High)
  - https://www.truefoundry.com/blog/litellm-pricing-guide — "LiteLLM Pricing 2026: Free vs Enterprise & True Cost" (secondary; $0 OSS / Enterprise quote-only; Medium)
  - https://aitrendtool.com/tools/litellm — "LiteLLM Review 2026: Open-Source LLM Gateway Pricing" (secondary; SSO>5 Enterprise-only; Medium)

### 3.2 Portkey AI Gateway (Portkey, acquired by Palo Alto Networks May 2026) — direct
- Description: OSS AI gateway + LLMOps control plane: universal API, retries/timeouts, routing, guardrails, fallbacks, load balancing, basic dashboard; hosted cloud adds persistent observability, semantic caching, RBAC, SOC2/HIPAA/GDPR. (Medium-High)
- A: 250+ providers / 1,600+ models via universal API (secondary-reported; official catalog not re-verified → Medium); Docker/npm/Cloudflare Workers deploy. (Medium)
- B: Routing, automatic fallbacks, load balancing; semantic caching and analytics are hosted-only, NOT in OSS build. (Medium)
- C: Virtual keys/budgets/rate limits in hosted; OSS covers routing/reliability/governance basics; RBAC/alerts/compliance hosted-only. (Medium)
- D: Hosted logs/costs/traces; OSS has basic dashboard only. (Medium)
- E: SDK/proxy DX, one-line integration; no end-user chat workspace. (Medium)
- F: OSS repo MIT, self-host Docker; hosted Developer/Production/Enterprise tiers (see Pricing). (Medium-High for license, Medium for hosted — in transition)
- G: Agent-tool routing claims exist but no first-class agent runs/approvals documented in OSS; treat as unknown. (Low — marked unknown)
- Pricing: OSS $0 MIT. Hosted (pre-acquisition cards, checked Oct–Nov 2026 secondaries): Developer free (10k logs/mo, 3-day retention), Production $49/mo (100k logs, then $9/100k), Team $99/mo cited by one source, Enterprise custom. As of Nov 2026 portkey.ai/pricing redirects to Palo Alto Prisma AIRS AI Gateway with NO public prices, sales-only. Do NOT quote $49 as current without a date qualifier. (Medium, decaying — transition)
- Licensing: MIT (one secondary claims Apache-2.0 for Portkey; repo-license sources say MIT — conflict resolved in favor of MIT majority + repo; confidence Medium).
- Deployment: self-host OSS vs managed cloud vs (now) Prisma AIRS platform. (Medium)
- Target audience: developers integrating many providers behind one fast gateway; now enterprise security buyers via Palo Alto. (Medium)
- Differentiators vs ToLLma: provider breadth (250+ vs 6 families) and hosted semantic cache; weakness to press: OSS/hosted split (caching + analytics NOT in OSS), frozen public pricing, 307 open issues / no release since Jan 2026 cited by one reviewer (Low — single-source, mark as reviewer claim, not fact). (Medium-Low)
- Sources (accessed 2026-12-02):
  - https://chatforest.com/reviews/portkey-ai-gateway-review — "Portkey — Open-Source AI Gateway, Headed to Palo Alto Networks (2026 Review)" (secondary; MIT, 250+/1,600+, $49 card history; Medium)
  - https://www.usagepricing.com/blueprint/portkey — "Portkey Pricing" (secondary; pricing page now Prisma AIRS sales-only as of Nov 2026; Medium)
  - https://aitrendtool.com/tools/portkey — "Portkey Review 2026" (secondary; Developer free + Production $49 withdrawn post-acquisition; Medium)

## 4. Partial competitors (gateway function, different package)

### 4.1 OpenRouter — partial
- Description: Managed unified OpenAI-compatible API routing to 700+ models / 100+ providers with auto-routing, preferred vendors, fallbacks, prompt caching, BYOK, data-policy routing, in-region routing. No self-host. (High — official pricing page fetched)
- A: Single endpoint, 700+ models; OpenAI-compatible; provider fallback automatic. (High)
- B: Auto-routing, preferred-vendor selection, prompt caching, price/latency routing; failed/fallback attempts not billed for model tokens. (High)
- C: Budgets & spend controls, management API keys, workspace limits (5 / 1,000 / custom), data-policy routing, ZDR routing, EU/US in-region (Business+), SSO/SAML Enterprise-only. No hard per-key budget-403 ledger like ToLLma — controls are spend caps, exact enforcement semantics unknown. (Medium-High)
- D: Activity logs + export, per-request cost in dashboard. No self-hosted analytics DB. (High)
- E: Chat + API access; no self-hosted chat workspace product. (High)
- F: Cloud-only; no self-host, no license; DPA via ToS (custom on Enterprise). (High)
- G: Tool/function-calling passthrough where the model supports it; no agent runs/approvals/memory product. (Medium)
- Pricing (official, fetched 2026-12-02): inference at provider list price, ZERO markup; platform fee on credit purchases — Standard 5.5% (5% crypto, $0.80 min), Business 8%; Free 25+ models / 50 req/day (1,000/day after $10 credits); BYOK $25k list-price inference/mo fee-free then 5%; Enterprise custom (fee discounts, invoicing). (High)
- Licensing: proprietary SaaS; no license. (High)
- Deployment: managed cloud only. (High)
- Target audience: developers/apps needing model choice + fallbacks + unified billing without operating infra. (High)
- Differentiators vs ToLLma: catalog breadth + zero-ops + fallback reliability; weakness to press: no self-host, no data-plane control, no hard budget ledger, fee-on-credits model, SSO/SAML Enterprise-only. (Medium-High)
- Sources (accessed 2026-12-02):
  - https://openrouter.ai/pricing — "OpenRouter pricing" (official; plan table + BYOK + FAQ; High)
  - https://openrouter.ai/models — "OpenRouter models" (official catalog reference; High for existence, not enumerated here)

### 4.2 Helicone — partial
- Description: Open-source LLM observability + AI Gateway; one-line proxy swap (base-URL change) adding caching, fallbacks, rate limits, cost tracking over 100+ models. (High — official pricing fetched)
- A: AI Gateway to 100+ models via OpenAI-compatible base URL. (Medium-High)
- B: Caching, automatic fallbacks, rate limits; cost-based routing claims in secondaries (official page emphasizes Gateway caching/rate-limit/fallback; routing depth Medium).
- C: Rate limits, budgets unknown in detail — spend limits exist (beta per secondary); SSO/SAML Enterprise-only; HIPAA/SOC-2 Team+. (Medium)
- D: Core strength — requests/sessions/user analytics, HQL query language, alerts/reports, prompts/scores/datasets/playground, data export. (High)
- E: No chat workspace; proxy + SDK DX. (High)
- F: Full platform Apache-2.0 self-hostable via Docker/Helm (own Postgres/ClickHouse/Kafka/Redis); standalone Rust gateway repo is separate beta (v0.2.0-beta, low activity — single-source claim, Low). (Medium-High for platform license, Low for Rust-gateway status)
- G: Sessions for multi-step workflows; no agent runs/approvals/memory product. (Medium)
- Pricing (official, fetched 2026-12-02): self-host free (Apache-2.0, infra only); Cloud Hobby $0 (10k req/mo, 1GB, 1 seat, 7-day retention); Pro $79/mo (unlimited seats, alerts/reports/HQL, 1-mo retention + usage-based overage); Team $799/mo (5 orgs, SOC-2/HIPAA, Slack, 3-mo retention); Enterprise custom (SAML SSO, on-prem, forever retention). (High)
- Licensing: Apache-2.0 (platform). (High)
- Deployment: cloud SaaS or self-host. (High)
- Target audience: AI-native startups wanting drop-in observability + gateway without changing code structure. (Medium)
- Differentiators vs ToLLma: deeper trace/session/HQL observability + prompt tooling; weakness to press: no chat product, no hard budget-403 ledger, retention-gated plans, acquisition noise (YC/Mintlify Mar 2026 + "Experiential Labs" banner — conflicting secondaries, Low, do not assert). (Medium)
- Sources (accessed 2026-12-02):
  - https://www.helicone.ai/pricing — "Helicone pricing — Simple, predictable pricing" (official; tier table; High)
  - https://apirank.vip/tutorials/helicone-api-gateway-review — "Helicone 2026: Open-Source LLM Observability" (secondary; Apache-2.0, gateway features; Medium)

### 4.3 Vercel AI Gateway — partial
- Description: Managed routing layer for Vercel teams, native to AI SDK v5/v6; provider routing, fallbacks, spend tracking, budgets, BYOK. (High — official docs fetched)
- A: Many providers through one key; OpenAI/Anthropic SDK compatible. (High)
- B: Provider routing, model fallbacks; regional inference passes provider regional price. (High)
- C: Budgets (team/project/key/member caps), provider allowlist, ZDR, regional hosting controls; SSO via Vercel Enterprise (SAML; Pro add-on per secondary — Medium). Per-key hard-budget 403 semantics unknown. (Medium-High)
- D: Spend tracking, per-request cost dashboard, Custom Reporting (tags/user/quota), Trace Drains (OTEL). (High)
- E: No chat workspace; AI SDK-native DX. (High)
- F: Vercel-cloud only; no license, no self-host. (High)
- G: unknown — no agent runs/approvals/memory product documented on pricing page. (Marked unknown)
- Pricing (official, fetched 2026-12-02): zero markup on tokens incl. BYOK (pay provider list; processing fees may apply); every team gets $5/mo free credit (model subset, lower limits); paid = purchased credits pay-as-you-go; add-on surcharges: Custom Reporting writes $0.075/1k + queries $5/1k, team allowlist $0.10/1k billed requests, team ZDR $0.10/1k, regional hosting 5% of inference, BYOK-without-fallback $0.20/1k; Trace Drains $0.05/1k traces + $0.50/GB egress. (High)
- Licensing: proprietary. (High)
- Deployment: Vercel cloud only. (High)
- Target audience: teams already deploying on Vercel using the AI SDK. (High)
- Differentiators vs ToLLma: zero-markup + Vercel-native DX; weakness to press: platform lock-in, no self-host, no chat/admin workspace, budgets exclude BYOK spend. (Medium-High)
- Sources (accessed 2026-12-02):
  - https://vercel.com/docs/ai-gateway/pricing — "AI Gateway Pricing" (official; High)

### 4.4 Cloudflare AI Gateway — partial
- Description: Managed routing/observability proxy on every Cloudflare plan: analytics, logging, caching, rate limiting, retries, model fallback, dynamic routes; 24 native providers + universal REST (OpenAI/Anthropic formats, May 2026); native Workers AI integration. (Medium-High)
- A–B: Provider routing with aliases/fallbacks, caching (repeat-spend saver), rate limiting; no ledger-style budgets — spend limits beta. (Medium)
- C: Rate limiting + spend limits (beta) + custom costs; account SSO free with custom domain per secondary; SCIM Enterprise-only (secondary, Medium). Hard-budget enforcement unknown. (Low-Medium — marked partially unknown)
- D: Analytics (requests/tokens/cost), logging, cost analytics per gateway. (Medium-High)
- E: Proxy DX, one line of code; no chat workspace. (Medium-High)
- F: Cloud-only on Cloudflare plans; no license; data-plane = Cloudflare network. (Medium-High)
- G: unknown — Vectorize exists separately for memory/RAG but no gateway-native agent runs/approvals. (Marked unknown)
- Pricing: core features (dashboard analytics, caching, rate limiting) free on all plans; paid parts via Workers plan log pricing + 5% fee on Unified Billing credits (secondary flatkey Oct 2026 + Vercel compare page; official pricing page NOT fetched → Medium, verify before publishing dollar claims).
- Licensing: proprietary. (Medium-High)
- Deployment: Cloudflare cloud only. (Medium-High)
- Target audience: teams already on Workers wanting a free gateway + cache in front of their own keys. (Medium)
- Differentiators vs ToLLma: free core + edge caching + Workers AI models; weakness to press: no self-host, no budget ledger, no chat/admin workspace, log-cap + manual fallbacks at low tiers. (Medium)
- Sources (accessed 2026-12-02):
  - https://developers.cloudflare.com/ai-gateway/ — "Cloudflare AI Gateway" (official docs; features/providers; High for features, no prices on page)
  - https://flatkey.ai/blog/ai-gateway-pricing — "AI Gateway Pricing (Oct 2026)" (secondary; free core + 5% Unified Billing fee; Medium)

## 5. Adjacent competitors

### 5.1 Langfuse (now part of ClickHouse since Jan 2026 per secondaries) — adjacent
- Description: OSS (MIT) LLM-engineering platform: tracing, evals, prompt management, datasets, sessions/users, token/cost tracking, AI Gateway proxy-logging ingest, playground, MCP/CLI. (High — official pricing fetched)
- A: Not a policy gateway — "AI Gateway" row in pricing is proxy-based logging via Langfuse/LiteLLM integrations, not key/budget enforcement. (High)
- B: Prompt versioning/fetching/caching, release management, experiments; no provider routing/fallback product. (High)
- C: Org-level RBAC in OSS; project RBAC/SSO-enforcement/retention-policies/SCIM/audit-logs gated (Teams add-on / Enterprise). No budget ledger. (High)
- D: Core strength — traces/graphs (agents), sessions, users, token/cost, OTel ingest, custom dashboards, alerts, LLM-as-judge + human annotation queues. (High)
- E: Playground + prompt fetching SDKs; no end-user chat workspace. (High)
- F: Self-host free unlimited (Docker/K8s/AWS/Azure/GCP templates; ClickHouse + Postgres infra); Cloud US/EU/Japan (+HIPAA Enterprise). SSO (Google/Azure/GitHub) in OSS — unusually generous. (High)
- G: Agent-tracing graphs + MCP server + Halo in-app agent; no tool-execution/MCP-gateway policy or memory product. (Medium-High)
- Pricing (official, fetched 2026-12-02): self-host $0 MIT unlimited; Cloud Hobby $0 (50k units/mo, 30-day access, 2 users); Core $29/mo (100k units incl., +$8/100k graduated down to $6 at 50M+, 90-day access, unlimited users); Pro $199/mo (3-yr access, retention mgmt, high limits, SOC2/ISO + BAA); Teams add-on $300/mo (SSO/RBAC/Slack); Enterprise $2,499/mo (audit/SCIM/SLA/named engineer). Tokens tracked for cost analysis, NOT billable units. (High)
- Licensing: MIT Expat for code outside `ee/`; `ee/` separately licensed; copyright now ClickHouse Inc. per secondary (Medium for holder, High for MIT-core claim). (High-Medium)
- Deployment: self-host or Cloud. (High)
- Target audience: framework-agnostic teams instrumenting/debugging/evaluating LLM + agent apps. (High)
- Differentiators vs ToLLma: evals/datasets/annotation/retention story ToLLma lacks (V2 observability module will overlap); weakness to press: no gateway policy enforcement (keys/budgets/rate-limits), no chat workspace, unit-metered cloud costs at scale. (High)
- Sources (accessed 2026-12-02):
  - https://langfuse.com/pricing — "Langfuse Pricing" (official; tiers + graduated table; High)
  - https://dev.to/beton/langfuse-pricing-teardown-2026-2pi9 — "Langfuse Pricing Teardown 2026" (secondary; MIT self-host unlimited + EE gates; Medium)

### 5.2 LangSmith (LangChain) — adjacent
- Description: Proprietary SaaS observability + evals + Prompt Hub + LangGraph Studio + managed agent deployment; deepest LangChain/LangGraph integration. Self-host Enterprise-only. (Medium-High — no official page fetched, multiple agreeing secondaries)
- A–B: No provider gateway/routing product; model access via provider keys. (Medium)
- C: Workspaces, admin controls, SSO/SAML + SCIM Enterprise-only; no budget ledger. (Medium)
- D: Core strength — tracing, eval rubrics, online/offline evals, annotation queues, Prompt Hub versioning, playground. (Medium-High)
- E: No end-user chat workspace; LangGraph Studio step-through debugging for builders. (Medium)
- F: Cloud/BYOC/self-host-Enterprise-only; no OSS, no self-host on Developer/Plus. (Medium)
- G: Strongest agent story here (LangGraph agents + deployment), but framework-coupled. (Medium)
- Pricing: Developer $0 (5k base traces/mo, 1 seat, 14-day base retention); Plus $39/seat/mo (10k base traces incl., then ~$2.50/1k base overage, 400-day extended higher); Enterprise custom (~$100k+/yr cited by one secondary — Low, do not publish as fact). (Medium — official page not fetched; consolidate from 3+ agreeing secondaries)
- Licensing: proprietary. (High)
- Deployment: SaaS; self-host Enterprise-only. (Medium-High)
- Target audience: teams all-in on LangChain/LangGraph wanting first-party tracing→deploy. (Medium)
- Differentiators vs ToLLma: eval/agent-deploy depth; weakness to press: proprietary, per-seat + per-trace cost at volume, no self-host without enterprise deal, framework lock-in. (Medium)
- Sources (accessed 2026-12-02):
  - https://markaicode.com/best/best-langsmith-production-practices — "Best LLM Observability Tools for Production (2026)" (secondary price table; Medium)
  - https://www.developersdigest.tech/llm-observability/langsmith — "LangSmith: pricing, tracing, evals and self-hosting (2026)" (secondary with langchain.com quotes; Medium)
  - https://ainewsandupdates.com/langsmith-review-2026-features-pricing-verdict — "LangSmith Review (2026)" (secondary; Enterprise self-host only; Medium)

### 5.3 Open WebUI — adjacent (chat workspace)
- Description: Self-hosted chat interface to Ollama / OpenAI / Anthropic / any OpenAI-compatible endpoint; RAG, web search, code execution, voice, image gen, roles/groups, plugins, voice/video calls. No gateway policy engine, no provider billing ledger. (Medium-High)
- A–C: Connects to backends (incl. OpenAI-compatible gateways like ToLLma/LiteLLM/OpenRouter); RBAC/SSO/LDAP/groups included at no cost; audit logs Enterprise; NO virtual keys, budgets, rate-limit enforcement, per-key analytics. (Medium-High)
- D: Chat-scoped history/usage; no cost-telemetry ledger, no tracing/evals product. (Medium)
- E: Core strength — full chat UX (the area ToLLma's chat parallels), unlimited users self-hosted, shares/exports vary by version (exact share/export parity unknown — marked partially unknown).
- F: Self-host via pip/Docker/K8s, incl. air-gapped; license is Open WebUI License (BSD-style source-available with branding-protection clause: branding must stay visible in deployments serving >50 users/30d unless Enterprise license) — NOT OSI open-source since Apr 2025 (v0.6.6). (Medium-High — license nuance from 3+ agreeing secondaries, official license page not fetched)
- G: RAG pipelines + tools/plugins; no agent runs/approvals/memory product. (Medium)
- Pricing: self-host software $0 (infra + upstream model APIs extra); no official managed cloud (third-party hosts set own prices); Enterprise custom quote (white-label/LTS/SLA). (Medium)
- Licensing: Open WebUI License (source-available, custom, non-OSI). (Medium-High)
- Deployment: self-host only (official). (Medium-High)
- Target audience: teams wanting a private ChatGPT-style UI on their own infra. (Medium-High)
- Differentiators vs ToLLma: most mature self-host chat UX + 150k+ GitHub stars; weakness to press: chat-only (pair it WITH a gateway — complementary, not substitutive), branding clause at scale, no budgets/keys/analytics ledger. (Medium)
- Sources (accessed 2026-12-02):
  - https://markaicode.com/pricing/open-webui-pricing — "How Much Does Open WebUI Cost? 2026 Pricing Guide" (secondary; $0 + branding clause + Enterprise custom; Medium)
  - https://aitrendtool.com/tools/open-webui — "Open WebUI Review 2026: Licence, Pricing & Alternatives" (secondary; license change Apr 2025, 50-user clause; Medium)
  - https://javisreview.com/review/open-webui-review-2026 — "Open WebUI Review 2026" (secondary; no Cloud plan, self-host vs Enterprise only; Medium)

### 5.4 Lago — adjacent (usage billing; ToLLma V2 billing lane)
- Description: Open-source metering + billing + invoicing platform (wallets/prepaid credits, hybrid plans, entitlements, revenue analytics/recognition, embedded white-label, AI billing intelligence); the reference for what ToLLma V2 "plans, subscriptions, invoicing on top of usage rollups" must integrate with or match. (High — official pricing fetched)
- A–B: Not a model gateway; no provider routing. (High)
- C: Credits/spend control, alerts, auto top-ups, entitlements, quotes/order forms; enforcement is billing-side, not gateway request-403. Complementary to ToLLma hard budgets. (Medium-High)
- D: Revenue analytics, metering ingestion idempotency claims per secondary (Medium for latency/idempotency specifics).
- E: CLI/OpenAPI/SDKs/webhooks, developer hub; no chat. (High)
- F: AGPLv3 OSS self-host (VPC/on-prem, operate ClickHouse+Kafka at volume per secondary); Cloud US/EU live; Enterprise VPC/on-prem. (High for license/tiering, Medium for at-scale stack claims)
- G: n/a. (High — out of scope, correctly absent)
- Pricing (official, fetched 2026-12-02): OSS free forever (AGPLv3, infra/ops extra); Cloud Launch: no minimum, first $100k processed billings + first 5M accepted production events free one-time, then 0.7% + $20/M events; Scale $12k/yr min (from 0.6% + agreed event terms); Enterprise custom. (High)
- Licensing: AGPLv3 (copyleft — embed-carefully vs ToLLma Apache-2.0). (High)
- Deployment: Cloud, VPC, on-prem, OSS self-host. (High)
- Target audience: engineering-led teams needing metered/usage billing with full data ownership. (Medium-High)
- Differentiators vs ToLLma: full billing/invoicing/wallet/entitlement stack ToLLma V2 does NOT have yet — position V2 billing as Lago-compatible export/consumption, not a day-one replacement. (Medium-High)
- Sources (accessed 2026-12-02):
  - https://getlago.com/pricing — "Find your Lago plan" (official; tiers + allowances + AGPLv3 free-forever; High)
  - https://www.stigg.io/blog-posts/openmeter-alternatives — "OpenMeter Alternatives" (secondary; Launch 0.7% + $20/1M framing; Medium)

### 5.5 OpenMeter (now Kong Konnect Metering & Billing) — adjacent
- Description: OSS metering + billing platform with real-time entitlement/access-check story (limits, quotas, notifications); acquired by Kong Sep 2025, managed offering folded into Konnect. (Medium — transition period)
- A–B: Not a model gateway. (Medium-High)
- C: Strongest billing-adjacent governance claim here: real-time usage-based access enforcement (limits/quotas) — closest conceptual overlap with ToLLma key budgets; exact 403-semantics parity unknown. (Low-Medium — marked partially unknown)
- D–E: Metering ingestion, rating, invoicing; no chat/observability-tracing product. (Medium)
- F: OSS Apache-2.0 self-host free; managed = Konnect Metering & Billing (sales-led). Releases described as beta with possible breaking changes (single-source README claim → Low, do not publish as fact without repo check).
- G: n/a. (Marked out of scope)
- Pricing: OSS $0; managed cloud NO public prices as of Nov 2026 captures (migration announcement + Contact Sales); historical Pro was usage-based (events + billing-volume %) — quote as historical only. Do NOT publish current per-event/percentage numbers. (Medium for "sales-led now", Low for any dollar figure)
- Licensing: Apache-2.0 OSS. (Medium-High)
- Deployment: self-host OSS or Konnect managed. (Medium)
- Target audience: developer-led teams wanting metering→plans→invoices in one stack, now Kong-platform buyers. (Medium)
- Differentiators vs ToLLma: metering→invoice depth; weakness to press: category consolidation risk (Stripe→Metronome Jan 2026, Adyen→Orb Jul 2026, Kong→OpenMeter Sep 2025 per secondary — Medium), opaque current pricing, no gateway policy plane. (Medium)
- Sources (accessed 2026-12-02):
  - https://www.usagepricing.com/blueprint/openmeter — "OpenMeter Pricing" (secondary pricing-archive tracker; migration to Konnect + Contact Sales as of 2026 captures; Medium)
  - https://paywithlocus.com/guides/usage-based-billing-software — "Usage-based billing software: Metronome, Orb, Lago, Stigg" (secondary; Kong acquisition + 0.4% + $20/M Konnect figure — single-source dollar figure, Low, do not republish as current)

## 6. Enterprise-OSS

### 6.1 Kong AI Gateway (Konnect + Gateway OSS + Gateway Enterprise) — enterprise-oss
- Description: Plugin-extensible (Nginx/OpenResty) API gateway with 60+ AI features (universal LLM API, semantic security/caching, routing, MCP governance); sold as OSS core + Konnect SaaS + Enterprise on-prem; AI Gateway runs hybrid (Konnect control plane + self-managed data plane). (Medium — variance across secondaries, official pricing not fetched)
- A: Universal LLM API across OpenAI/Anthropic/Gemini/Bedrock/Azure/Databricks/Mistral/HF (secondary list, Medium); REST/gRPC/GraphQL/Kafka/WebSocket heritage. (Medium)
- B: Fallbacks, load balancing, semantic caching; prompt-guard/policy plugins. (Medium)
- C: Auth, rate limiting, RBAC, SSO/SCIM, audit, analytics governance; AI entity model + admin UI/analytics are managed-service pieces (fully-self-hosted control plane for AI entities NOT offered per secondary — Medium, verify before publishing).
- D: Konnect analytics (1M monthly analytics requests cited on Plus), logging, health; deep LLM evals/prompts live elsewhere. (Medium-Low)
- E: API/ops DX (Insomnia separate product); no end-user chat workspace. (Medium)
- F: Gateway OSS Apache-2.0 self-host $0 (DB-less or Postgres); Konnect SaaS trial→Plus→Enterprise; Enterprise on-prem quote-only. SOC2/GDPR/PCI claims per secondary (Medium). (Medium)
- G: MCP traffic governance/security claimed; no agent runs/approvals/memory product. (Low-Medium — marked partially unknown)
- Pricing (secondary-only, HIGH variance — do not publish without official check): OSS $0; Konnect trial 30d; Plus cited as $25/mo, $105/mo per gateway service, and $30–50k/yr AI-entry across sources (CONFLICT — recorded as range-of-claims, Low); overage $200/M requests and ~$34.25/M API requests cited (Low); Enterprise custom annual. Treat ALL Kong dollar figures as Low confidence. (Low)
- Licensing: Apache-2.0 core; commercial Konnect/Enterprise. (Medium-High)
- Deployment: self-host OSS, hybrid AI Gateway (Konnect control + local data plane), Enterprise on-prem (sales). (Medium)
- Target audience: medium/large orgs standardizing API + AI + event traffic on one platform. (Medium)
- Differentiators vs ToLLma: enterprise API-management breadth + compliance packaging; weakness to press: ops weight (days–weeks setup vs ToLLma Compose up), AI features are plugins on an API gateway (not a model-cost ledger), no chat/analytics-admin workspace, pricing opacity. (Medium)
- Sources (accessed 2026-12-02):
  - https://apio.sh/apis/kong-ai-gateway — "Kong AI Gateway API: Pricing, Capabilities & Alternatives (2026)" (secondary; OSS $0 Apache-2.0 + Plus/overage table; Low-Medium)
  - https://www.truefoundry.com/blog/kong-konnect-pricing-what-it-is-and-what-it-costs-in-2026 — "Kong Konnect Pricing 2026" (secondary; hybrid mode + self-hosted route is sales-led; Medium for deployment claim, Low for dollars)
  - https://leanroute.dev/blog/kong-ai-gateway-alternative-lean-route — "Kong AI Gateway Alternative (2026)" (secondary comparison; $30–50k/yr entry + setup-days framing; Low for dollars)

## 7. Pricing / licensing summary

| Product | Entry $ (confidence) | License (confidence) | Deploy |
|---|---|---|---|
| ToLLma | $0 self-host (High — repo) | Apache-2.0 (High — LICENSE) | Docker Compose self-host |
| LiteLLM | $0 OSS (High); Enterprise quote-only (High for quote-only, Low for $ bands) | MIT core / proprietary EE (High) | self-host; air-gap EE |
| Portkey GW | $0 OSS (High-Med); hosted hist. $49/mo card, NOW sales-only Prisma AIRS (Medium) | MIT (Medium — Apache claim conflicts, resolved MIT) | self-host / cloud / Prisma AIRS |
| OpenRouter | Free 50/day (High); 5.5% Std / 8% Biz credit fee (High) | proprietary (High) | cloud only |
| Helicone | Hobby $0/10k (High); Pro $79 (High); Team $799 (High); Ent custom (High) | Apache-2.0 (High) | cloud / self-host |
| Vercel AI GW | $5/mo free credit, zero markup (High); add-ons per-1k schedule (High) | proprietary (High) | Vercel cloud only |
| Cloudflare AI GW | core free (Med-High); 5% Unified Billing fee (Medium — secondary) | proprietary (Med-High) | Cloudflare cloud only |
| Langfuse | $0 OSS (High); Cloud Hobby $0/50k, Core $29, Pro $199, Ent $2,499 (High) | MIT core / EE dirs (High-Med) | self-host / cloud |
| LangSmith | Dev $0/5k (Medium); Plus $39/seat + overage (Medium); Ent custom (Medium-Low) | proprietary (High) | cloud; self-host Ent-only |
| Open WebUI | $0 self-host (Med-High); Enterprise custom (Medium) | source-available custom, NON-OSI since 2025 (Med-High) | self-host only |
| Lago | $0 OSS AGPLv3 (High); Cloud Launch 0.7% + $20/M after allowances (High) | AGPLv3 (High) | cloud / VPC / on-prem / OSS |
| OpenMeter | $0 OSS (Med-High); managed sales-led, no public $ (Medium) | Apache-2.0 (Med-High) | self-host / Konnect |
| Kong | OSS $0 (Med-High); Konnect/Ent dollar figures CONFLICT — unpublished (Low) | Apache-2.0 core (Med-High) | self-host / hybrid / on-prem Ent |

## 8. Key differentiators for ToLLma landing page (evidence-backed, no invention)

1. Only self-hosted Apache-2.0 stack combining gateway + chat workspace + per-key analytics + admin in one Compose file. LiteLLM/Portkey have no chat workspace; Open WebUI has no gateway ledger; Langfuse/LangSmith have no policy gateway; Vercel/Cloudflare/OpenRouter have no self-host. (Secs 3–6)
2. Model intelligence from a synced catalog (Models.dev sole source) with per-model pricing/capability/limit overrides at registration — vs router-only rivals that pass prices through without a curated repository story. (ToLLma README/FEATURES + Sec 3.1/4.1)
3. Hard budgets with no overage (atomic spend counters, pre-provider 403) + IP allow/deny + per-model permissions + key-hashing (SHA-256, show-once) — a governance ledger story, not just spend dashboards. Exact 403-semantics parity with rivals marked unknown; do not claim rivals lack it, claim ToLLma HAS it. (README Security + Sec 2 dim C)
4. Cost truthfulness: no token markup posture matches LiteLLM/OpenRouter/Vercel/Cloudflare zero-markup claims — say "provider rates pass through; you pay infra + provider spend," never a $ figure. (Secs 3.1/4.1/4.3)
5. Honest V2 gap disclosure (builds trust): orgs/teams/RBAC/billing/agents are Planned, not shipped — rivals with RBAC/SSO/billing (Kong/Lago/Portkey-hosted/Langfuse-Teams) lead there TODAY. Position V2 as closing it; position Lago/OpenMeter as complementary billing, Langfuse as complementary evals. (ROADMAP V2 + Secs 5.1/5.4/5.5/6.1)
6. License clarity as a weapon: Apache-2.0 vs Open WebUI custom branding clause, Lago AGPLv3 copyleft, LangSmith proprietary/Ent-only self-host, Portkey/Kong pricing-transition opacity. (Secs 5.3/5.4/5.2/3.2/6.1)

## 9. Unknowns & do-not-publish list

- Portkey current hosted $ (post–Palo Alto) — unknown; use "sales-only, no public price as of Nov 2026." Max 2 retries done (pricing redirect confirmed by 2 secondaries); stop.
- Kong dollar figures — conflicting ($25 vs $105 vs $30–50k/yr); mark Low, do not publish on landing.
- OpenMeter current managed $ — unknown (sales-led); historical % figures are archival only.
- Cloudflare AI Gateway log-overage $/M — not verified on official page; verify before publishing.
- LangSmith Enterprise $ (~$100k+/yr single-source) — do not publish.
- Helicone acquisition final state (Mintlify vs Experiential Labs banner) — conflicting; do not assert.
- LiteLLM Enterprise $ bands ($500–$1k/mo, $50k–500k/yr case-study math) — third-party only; use "quote-only."
- Any rival testimonial, metric (stars/users/tokens), or "X models/providers" count not re-verified on the vendor's own page — date-qualify or drop.

## 10. Sources accessed 2026-12-02 (titles + URLs)

Official (High): OpenRouter pricing; Langfuse pricing; Helicone pricing; LiteLLM docs; Vercel AI Gateway pricing; Lago pricing; Cloudflare AI Gateway docs (features, no prices).
Secondary (Medium, date-qualified in text): TrueFoundry LiteLLM/Kong/LangChain pricing; AITrendTool LiteLLM/Portkey/Open WebUI; ChatForest Portkey review; UsagePricing Portkey/OpenMeter; flatkey.ai gateway pricing; APIRank Helicone/Vercel; Markaicode Open WebUI/LiteLLM/LangSmith; developersdigest LangSmith; Lago blog Metronome alternatives; Stigg OpenMeter alternatives; paywithlocus billing guide; apio.sh Kong; leanroute Kong comparison; aipedia Open WebUI/LangSmith/Helicone; coverge Langfuse; DEV Langfuse teardown; Javis Open WebUI; Hokai Open WebUI; Doolpa Open WebUI.
No shell run. No MCP used. No git operations. Only file written: this document.
