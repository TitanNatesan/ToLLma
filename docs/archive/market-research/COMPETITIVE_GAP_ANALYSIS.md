# ToLLma Competitive Gap Analysis

Date: 2026-12-02. Sources: `docs/market-research/COMPETITOR_RESEARCH.md` (accessed 2026-12-02; all competitor claims inherit its confidence ratings) + live code reads listed under Evidence.

Legend: **full** = ships in the free/self-host tier · **partial** = ships with material limits · **enterprise-only** = gated behind paid tier · **third-party** = only via an integration, not the product itself · **unknown** = could not verify (max 2 retries, then stop) · **absent** = no product surface found.

## Gap matrix (A–G dimensions)

| # | Capability | ToLLma | LiteLLM | Portkey GW | OpenRouter | Helicone | Vercel AI GW | Cloudflare AI GW | Langfuse | LangSmith | Open WebUI | Lago | OpenMeter | Kong AI GW |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A1 | Unified OpenAI-compatible endpoint | **full** | **full** | **full** | **full** | **full** | **full** | **full** | **absent** (proxy-logging ingest only) | **absent** | **absent** (consumes them) | **absent** | **absent** | **full** |
| A2 | Anthropic Messages shape (`/v1/messages`) | **full** | **full** | **full** | **full** | **full** | **full** | **full** | **absent** | **absent** | **absent** | **absent** | **absent** | **full** |
| A3 | Responses API (`/v1/responses`) | **full** | **partial** (OpenAI-family adapters; exact shape parity unverified) | **unknown** | **full** | **partial** | **full** | **unknown** | **absent** | **absent** | **absent** | **absent** | **absent** | **partial** |
| A4 | Media endpoints (images edits/generations, video) | **full** (b64-only) | **partial** (image/audio family-dependent) | **unknown** | **partial** (model-dependent) | **absent** | **unknown** | **absent** | **absent** | **absent** | **partial** (image gen UI) | **absent** | **absent** | **unknown** |
| B1 | Provider breadth | **partial** (6 families) | **full** (100+) | **full** (250+ claimed, Medium) | **full** (700+ models) | **full** (100+) | **full** | **partial** (24 + universal REST) | **absent** | **absent** | **absent** | **absent** | **absent** | **full** |
| B2 | Self-hosted deployment | **full** | **full** | **full** (OSS) | **absent** | **full** | **absent** | **absent** | **full** | **enterprise-only** | **full** | **full** (AGPLv3) | **full** (OSS) | **full** (OSS core) |
| B3 | Fallback / load-balance routing | **partial** (deterministic cost/quality/latency selector; static latency proxy) | **full** | **full** | **full** | **full** (fallbacks) | **full** (fallbacks) | **full** (fallbacks/aliases) | **absent** | **absent** | **absent** | **absent** | **absent** | **full** |
| B4 | Synced model catalog w/ pricing | **full** (Models.dev sole source + overrides) | **partial** (custom pricing support, no curated catalog story) | **unknown** | **full** (price/latency routing) | **absent** | **partial** (regional price pass-through) | **absent** | **absent** | **absent** | **absent** | **absent** | **absent** | **partial** |
| C1 | Virtual API keys + rotation | **full** (SHA-256, show-once, rotate) | **full** | **full** (hosted) / **partial** (OSS) | **partial** (management keys, spend caps) | **unknown** (spend limits beta) | **partial** (budgets/caps; hard-403 semantics unknown) | **partial** (spend limits beta) | **absent** | **absent** | **absent** | **absent** | **absent** | **full** |
| C2 | Hard budgets (pre-provider 403, no overage) | **full** (atomic micro-USD, 403) | **full** | **partial** (hosted budgets; OSS basics) | **partial** (spend caps; enforcement semantics unknown) | **unknown** | **unknown** (budgets excl. BYOK spend) | **partial** (beta) | **absent** | **absent** | **absent** | **third-party** (billing-side enforcement, not gateway 403) | **partial** (real-time entitlement checks; 403-parity unknown) | **full** (rate-limit/auth; ledger parity unknown) |
| C3 | Rate limits (RPM/RPH/RPD + TPM/TPD windows) | **full** (rpm/rph/rpd + tpm/tpd, per-key + per-model) | **full** (RPM/TPM) | **partial** (OSS basics) | **unknown** | **full** | **partial** | **full** | **absent** | **absent** | **absent** | **absent** | **partial** (limits/quotas) | **full** |
| C4 | IP allow/deny per key | **full** | **unknown** | **unknown** | **unknown** | **unknown** | **unknown** | **partial** (plan-level rules) | **absent** | **absent** | **absent** | **absent** | **absent** | **full** |
| C5 | Guardrails (policy engine, staged evaluators) | **full** (deterministic → non-LLM → LLM escalate; monitor/warn/block) | **partial** (PII/moderation basics) | **partial** (routing/reliability governance) | **partial** (data-policy routing, ZDR) | **absent** | **partial** (allowlist, ZDR, regional) | **unknown** | **absent** (observability, not enforcement) | **absent** | **absent** | **absent** | **absent** | **full** (semantic security/caching plugins) |
| C6 | SSO / SAML / SCIM | **absent** (email+password, Google OAuth only) | **enterprise-only** (SSO >5 users EE) | **enterprise-only** (hosted RBAC/SSO) | **enterprise-only** (SSO/SAML) | **enterprise-only** (SAML Team+) | **enterprise-only** (via Vercel Enterprise) | **enterprise-only** (SCIM; SSO free w/ custom domain claim, Medium) | **enterprise-only** (Teams add-on $300/mo; SSO-providers in OSS) | **enterprise-only** | **full** (LDAP/RBAC incl.; audit logs Enterprise) | **unknown** | **unknown** | **enterprise-only** |
| C7 | Orgs / teams / RBAC | **full** (orgs, teams, members, invitations, permissions, audit) | **partial** (teams/keys; SSO-gated RBAC EE) | **partial** (hosted RBAC) | **partial** (workspaces) | **partial** (orgs Team+) | **partial** (team/project budgets) | **unknown** | **partial** (project RBAC; Teams add-on for org RBAC) | **partial** (workspaces; admin EE) | **partial** (groups/roles) | **partial** (entitlements) | **unknown** | **full** |
| C8 | Billing / subscriptions / invoicing | **absent** (pools/holds ledger only; no Stripe, no plans) | **absent** (spend tracking, no invoicing) | **absent** | **absent** (credits + fee, no invoicing) | **absent** | **absent** | **absent** (5% Unified Billing fee) | **absent** | **absent** | **absent** | **full** | **full** | **absent** |
| D1 | Per-key + user analytics, CSV/XLSX/JSON exports | **full** | **full** (spend tracking, Prometheus/OTEL) | **partial** (hosted logs/costs/traces; OSS basic dashboard) | **full** (dashboard + per-request cost) | **full** (HQL, reports, alerts) | **full** (spend dashboard, Custom Reporting) | **full** (analytics + cost) | **full** (traces/costs/dashboards) | **full** | **absent** (chat history only) | **full** (revenue analytics) | **full** (metering) | **full** (Konnect analytics) |
| D2 | Tracing / spans | **full** (traces + request-log ledger) | **third-party** (OTEL/Langfuse callbacks) | **partial** (hosted traces) | **absent** | **full** (sessions) | **partial** (Trace Drains add-on) | **partial** (logging) | **full** | **full** | **absent** | **absent** | **absent** | **partial** (logging/health) |
| D3 | Evals (datasets, runs, compare, failure analysis) | **full** (worker-run evals + agent evals) | **third-party** | **absent** | **absent** | **partial** (prompts/scores/datasets) | **absent** | **absent** | **full** (LLM-as-judge, annotation) | **full** (rubrics, online/offline) | **absent** | **absent** | **absent** | **absent** |
| D4 | Prompt management (versioning, logging, retention) | **full** (prompts + prompt-logging + retention/purge) | **third-party** | **absent** | **absent** | **full** (prompts/playground) | **absent** | **absent** | **full** (versioning, release mgmt) | **full** (Prompt Hub) | **absent** | **absent** | **absent** | **absent** |
| E1 | End-user chat workspace | **full** (streaming, reasoning display, attachments, FTS, shares, MD/JSON/PDF exports) | **absent** (Admin UI only) | **absent** | **absent** (API chat only) | **absent** | **absent** (AI SDK DX) | **absent** | **absent** (playground only) | **absent** (LangGraph Studio is builder tooling) | **full** (most mature; stars leader) | **absent** | **absent** | **absent** |
| E2 | SDK / CLI | **absent** (no backend SDK/CLI surface) | **full** (SDK-first) | **full** (SDK/proxy DX) | **full** (OpenAI-SDK compat) | **full** (SDK/proxy DX) | **full** (AI SDK-native) | **full** (one-line proxy) | **full** (SDKs + MCP/CLI) | **full** (LangChain-native) | **partial** (API + plugins) | **full** (CLI/OpenAPI/SDKs/webhooks) | **full** | **full** (API/ops DX) |
| F1 | License clarity (OSI-approved core) | **full** (Apache-2.0; `rust/gateway` packaging gap, see §Unknowns) | **full** (MIT core / proprietary EE) | **full** (MIT OSS claimed, Medium) | **absent** (proprietary) | **full** (Apache-2.0) | **absent** (proprietary) | **absent** (proprietary) | **full** (MIT core / `ee/` separate) | **absent** (proprietary) | **absent** (source-available, non-OSI since Apr 2025) | **partial** (AGPLv3 copyleft — embed-carefully) | **full** (Apache-2.0 OSS) | **full** (Apache-2.0 core) |
| F2 | Data-plane control (self-host = keys stay on your infra) | **full** (Compose self-host) | **full** | **full** (OSS self-host) | **absent** | **full** (self-host) | **absent** (Vercel-locked) | **absent** (Cloudflare network) | **full** (self-host) | **absent** (cloud; self-host Ent-only) | **full** | **full** (VPC/on-prem) | **full** (self-host OSS) | **full** (hybrid: Konnect control + local data plane) |
| F3 | Trust surface (DSR, consent, legal docs, sub-processors, incidents intake) | **full** (privacy DSR/consent/retention/erasure, legal docs, governance-manual, incidents + subprocessors) | **partial** (audit logs EE) | **partial** (SOC2/HIPAA/GDPR hosted claims) | **partial** (DPA via ToS; custom Ent) | **partial** (SOC-2/HIPAA Team+) | **partial** (ZDR, regional) | **partial** | **partial** (SOC2/ISO + BAA Pro+) | **unknown** | **absent** | **unknown** | **unknown** | **partial** (SOC2/GDPR/PCI claims, Medium) |
| G1 | Tools / MCP servers + approvals | **full** (tools CRUD, MCP servers, test-invoke, approval gates) | **full** (MCP + A2A gateway) | **unknown** (routing claims only) | **partial** (function-calling passthrough) | **absent** | **unknown** | **unknown** (Vectorize separate) | **partial** (MCP server + Halo agent; no tool-policy) | **partial** (LangGraph deployment; framework-coupled) | **partial** (RAG pipelines + plugins) | **absent** | **absent** | **partial** (MCP governance claimed) |
| G2 | Agent runs (bounded loop, grants, secrets, run inspector) | **full** (agents, versions, grants, runs/steps, scoped secrets) | **partial** (A2A passthrough; approvals unverified) | **unknown** | **absent** | **absent** | **unknown** | **absent** | **absent** (tracing only) | **partial** (managed agent deployment) | **absent** | **absent** | **absent** | **unknown** |
| G3 | Knowledge / RAG + memory | **full** (KB incl. ingest, memory service, embeddings mgmt) | **absent** | **absent** | **absent** | **absent** | **absent** | **unknown** | **absent** | **absent** | **full** (RAG + web search) | **absent** | **absent** | **absent** |

## Where ToLLma leads (evidence-backed)

1. Only self-hosted Apache-2.0 stack combining gateway + chat workspace + per-key analytics + admin in one Compose file. LiteLLM/Portkey have no chat workspace; Open WebUI has no gateway ledger; Langfuse/LangSmith have no policy gateway; Vercel/Cloudflare/OpenRouter have no self-host. (COMPETITOR_RESEARCH §§3–6)
2. Hard budgets with no overage (atomic spend counters, pre-provider 403) + IP allow/deny + per-model permissions + key-hashing (SHA-256, show-once) — a governance ledger story, not just spend dashboards. Rival 403-semantics marked unknown above; do not claim rivals lack it, claim ToLLma HAS it.
3. Synced model catalog (Models.dev sole source) with per-model pricing/capability/limit overrides at registration — vs router-only rivals that pass prices through without a curated repository story.
4. Chat workspace depth (streaming + reasoning display + attachments + FTS + shares + MD/JSON/PDF exports) that gateway rivals (LiteLLM/Portkey/Helicone/Vercel/Cloudflare/OpenRouter/Kong) simply do not ship.
5. Trust surface (DSR/consent/retention/erasure, legal docs, incident intake, subprocessors) unusual in gateway-tier products; rivals cover it via Enterprise compliance packaging.

## Where ToLLma trails (say so on the page — V2 framing)

1. **Provider breadth**: 6 families vs LiteLLM 100+ / Portkey 250+ (claimed) / OpenRouter 700+ models. Custom/OpenAI-compatible adapter narrows but does not close this.
2. **SSO/SAML/SCIM**: absent; every enterprise-leaning rival gates it (mostly enterprise-only). ToLLma has email+password and Google OAuth only.
3. **Billing/invoicing**: absent (no Stripe, no plans/subscriptions). Lago/OpenMeter own this; position V2 billing as Lago-compatible export/consumption, not a day-one replacement.
4. **Evals depth**: ToLLma ships worker evals + failure analysis, but Langfuse/LangSmith (annotation queues, rubrics, Prompt Hub, LangGraph deploy) lead. Position Langfuse as complementary.
5. **Fallback/load-balance maturity**: ToLLma selector is deterministic (cost/quality/latency with static latency proxy) — no live reliability stats yet; LiteLLM/Portkey/OpenRouter lead here.
6. **SDK/CLI**: absent; SDK-first rivals (LiteLLM, Vercel AI SDK, Langfuse, Lago) lead DX. Counter: OpenAI/Anthropic SDK compat via the `/v1` surface.

## Unknowns (do NOT publish as fact)

- Portkey current hosted $ (post–Palo Alto): sales-only, no public price as of Nov 2026.
- Kong dollar figures ($25 vs $105 vs $30–50k/yr entry): conflicting secondaries; unpublished.
- OpenMeter current managed $: sales-led; historical % figures archival only.
- Cloudflare AI Gateway log-overage $/M: not on official page.
- LangSmith Enterprise $ (~$100k+/yr single-source): do not publish.
- Helicone acquisition final state (Mintlify vs Experiential Labs banners): conflicting; do not assert.
- LiteLLM Enterprise $ bands ($500–$1k/mo, $50k–500k/yr case-study math): third-party only; use "quote-only".
- Rival hard-budget 403 semantics: marked unknown; never claim a rival lacks them.
- OpenRouter 100+ vs 700+ model counts, Portkey 250+/1,600+ counts: date-qualify or drop.
- `rust/gateway` has NO `license` field (`rust/gateway/Cargo.toml:5-8`): packaging gap — disclose, do not advertise Rust edge as live.

## Evidence

- Competitor claims: `docs/market-research/COMPETITOR_RESEARCH.md` §§2–9 (accessed 2026-12-02; per-claim URLs + confidence in-file).
- ToLLma claims: verified against code; see `docs/market-research/TOLLMA_PRODUCT_CAPABILITY_AUDIT.md`.
- Baseline: `git status --short --branch` → `## rust-dev...origin/rust-dev`, untracked `docs/market-research/`; `git log --oneline -3` → `ec86004`, `790d68d`, `da00fc9`. No commits made.
