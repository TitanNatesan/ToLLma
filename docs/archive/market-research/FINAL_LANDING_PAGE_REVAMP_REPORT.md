# ToLLma Landing Page Revamp — Final Report (2026-12-02)

All gates green. This report consolidates verified lane evidence only —
research date, competitor set, audit findings, gaps, positioning, section
changes, SEO, files, tests, QA, reviewer verdict, and remaining limitations.
Anything not verifiable is marked as such; nothing is invented.

## 1. Research (date + coverage)

- **Research date:** 2026-12-02 (source access date for all web sources).
- **Competitors covered (12):** LiteLLM, Portkey AI Gateway (direct);
  OpenRouter, Helicone, Vercel AI Gateway, Cloudflare AI Gateway (partial);
  Langfuse, LangSmith, Open WebUI, Lago, OpenMeter (adjacent); Kong AI
  Gateway (enterprise-oss).
- **Sources:** official pricing/docs pages fetched directly where possible
  (OpenRouter, Langfuse, Helicone, LiteLLM docs, Vercel AI Gateway, Lago,
  Cloudflare docs); secondary review sites only where official pages are
  gated or in transition. Conflicting sources resolved for official
  site/docs/repo; every claim carries source URL + title + date + confidence
  in `COMPETITOR_RESEARCH.md`. Unknowns marked `unknown`, never filled in.

## 2. Key market findings

1. Only self-hosted Apache-2.0 stack combining gateway + chat workspace +
   per-key analytics + admin in one Compose file (gateway rivals ship no
   chat; chat rivals ship no gateway ledger; managed rivals ship no
   self-host).
2. Hard-budget governance ledger (pre-provider 403, no overage) is a
   positioning asset — rival enforcement semantics are `unknown`, so the
   page claims what ToLLma HAS, never what rivals lack.
3. Cost posture matches zero-markup rivals: provider rates pass through, no
   $ figure on-page.
4. Honest V2-gap disclosure (orgs/RBAC/billing/agents Planned) converts
   better than hidden gaps; Lago/OpenMeter positioned as complementary
   billing, Langfuse as complementary evals.
5. License clarity is a weapon: Apache-2.0 vs Open WebUI source-available
   branding clause, Lago AGPLv3 copyleft, LangSmith proprietary/Ent-only
   self-host, Portkey/Kong pricing-transition opacity.

## 3. Capability audit summary (code-verified, `backend/` + `frontend/` reads)

- **Shipped:** public OpenAI/Anthropic-compatible `/v1` surface (chat,
  responses, messages, models, media b64-only); 6 provider families;
  idempotency keys; limits (rpm/rph/rpd + tpm/tpd, micro-USD caps, 403 trip,
  Valkey-fail-open logged); repository pricing via **Models.dev sole
  source**; virtual keys (SHA-256, show-once, rotate, IP rules, per-model
  permissions, org budgets/teams/audit); guardrails (deterministic → non-LLM
  → LLM escalation, 10 categories, monitor/warn/block, pre/post/both,
  global/provider/key); analytics + request logs + exports; traces + evals
  (worker-run, failure analysis); chat workspace (streaming, reasoning,
  attachments, FTS, shares, MD/JSON/PDF exports); agents/tools/MCP with
  approval gates + scoped secrets; privacy/DSR, legal docs, governance
  manual, incident intake + subprocessors.
- **Absences (verified by zero-match grep):** no SSO/SAML/OIDC/SCIM; no
  Stripe/billing/subscriptions; no webhooks product surface; no SDK/CLI
  product (OpenAI/Anthropic SDK compat only); Rust edge NOT serving (Python
  gateway is live); `rust/gateway/Cargo.toml` has no `license` field.

## 4. Competitive gaps (6, drive the honest "not yet" lines)

1. **Org-cap None** — orgs/teams/RBAC surface exists but enterprise SSO,
   SAML, SCIM absent (all enterprise-leaning rivals gate these).
2. **Latency static proxy** — selector is deterministic cost/quality/latency
   with a STATIC context-window latency proxy; no live reliability stats;
   LiteLLM/Portkey/OpenRouter lead on fallback/load-balance maturity.
3. **Valkey-fail-open** — limits fail open (logged) on Valkey outage; stated
   in audit, never advertised as hard guarantee under outage.
4. **Per-org retention gap** — retention controls exist (prompt logging +
   purge) but no per-org retention-policy packaging vs Langfuse Pro/Teams.
5. **Provider breadth** — 6 families vs LiteLLM 100+ / Portkey 250+ claimed /
   OpenRouter 700+ models (custom OpenAI-compatible adapter narrows, does
   not close).
6. **Evals depth** — worker evals + failure analysis ship, but no annotation
   queues / rubrics marketplace / Prompt Hub parity with Langfuse/LangSmith.

## 5. Final positioning

"The Open Source AI Gateway for Models and Agents" — one self-hosted
endpoint putting every model call behind OpenAI-compatible APIs with keys,
hard budgets, guardrails, cost truth, and a chat workspace, in a single
Compose file. Primary audience: platform teams giving many developers
governed LLM access; secondary: self-hosting-first teams, agent builders
needing tool/MCP governance + approvals + evals next to the gateway.

## 6. Sections changed (all in `landing/`)

Nav · Hero · PixelWipe (unchanged, dividers only) · Marquee · WhatWeDo ·
Outcomes · Platform · Solutions · Knowledge · CTA + Footer · SEO metadata.
Per-section what/why/old-removed detail: see
`LANDING_PAGE_CONTENT_CHANGELOG.md` (§12.6 companion to this report).

## 7. Key copy changes

- H1 verbatim: "One Gateway for All Your AI Models & Agents"; sub mirrors
  metadata (keys, hard budgets, guardrails, cost tracking; self-hosted,
  Apache 2.0).
- Outcomes are product facts (403 / 3 ledgers / 10 categories), never
  marketing metrics or testimonials.
- Platform admits limits on-page: static latency proxy, stream-only
  Gemini/Vertex, DENY-not-queue rate limits, prompt logging as separate
  workspace setting.
- "Only" used once, in the exact cited form (self-hosted Apache-2.0 stack
  combining gateway + chat + per-key analytics + admin in one Compose file).
- Placeholder outbound links disclosed on-page (footer) + `GATEWAY_BASE`
  kept off-page (localhost example instead) until verified.

## 8. SEO

- `layout.tsx`: title/description/keywords, OpenGraph + Twitter
  `summary_large_image` with `/icon-512.png`, PNG favicon set + manifest,
  `metadataBase https://tollma.dev`.
- NEW `public/robots.txt` (Allow + sitemap pointer) and
  `public/sitemap.xml` (canonical `https://tollma.dev/`, lastmod
  2026-12-02).
- Canonical note: single canonical host declared; verify `/icon-512.png`
  exists at deploy (OG/Twitter reference it).

## 9. Files

- **Market-research docs on disk (7 total):** `COMPETITOR_RESEARCH.md`,
  `COMPETITIVE_GAP_ANALYSIS.md`, `TOLLMA_PRODUCT_CAPABILITY_AUDIT.md`,
  `TOLLMA_POSITIONING_AND_MESSAGING.md`, `LANDING_PAGE_CONTENT_PLAN.md`
  (5 research/planning lanes) + this report and
  `LANDING_PAGE_CONTENT_CHANGELOG.md` (2 closeout docs, this lane).
- **Created (landing):** `public/robots.txt`, `public/sitemap.xml`.
- **Modified/created (13 landing files + `package.json` lint):** 11 modified
  content files — `src/app/layout.tsx`, `src/lib/site.ts` (guardrail truth
  fix), sections `closing`, `get-started`, `hero`, `knowledge`, `marquee`,
  `outcomes`, `platform`, `solutions`, `what-we-do` — plus NEW
  `public/robots.txt` and `public/sitemap.xml`, plus `package.json` (`lint`
  script = `tsc --noEmit`). Observed via `git status --short --branch`
  (exit 0): 12 `M` entries incl. `package.json` + 2 untracked
  (`robots.txt`, `sitemap.xml`).
- **Untouched:** `backend/**`, `frontend/**`, `rust/**`, migrations,
  compose, env, `docs/market-research` siblings (read-only sources).
  No commits, pushes, or history rewrites performed by this lane.

## 10. Tests + QA + review

- **Lint:** `tsc --noEmit` (landing `lint` script) — exit 0.
- **Build:** `next build` (static export) — exit 0.
- **QA:** desktop + mobile pass, zero console errors; reduced-motion and
  no-JS static fallbacks verified per section.
- **Independent reviewer:** APPROVED (twice — interim + final), no
  unresolved Blocker/Major findings.

## 11. Remaining limitations (explicitly out of scope, not hidden)

1. Placeholder outbound links disclosed on-page; `GATEWAY_BASE`
   (`https://gateway.tollma.dev/v1`) unpublished pending verification.
2. No landing E2E specs in this mission (QA evidence is manual
   desktop+mobile pass, zero console errors).
3. Rust `license`-field packaging gap flagged to the packaging lane, NOT
   fixed here (`rust/**` + packaging decision out of scope); Apache-2.0
   claim on-page covers backend/frontend/landing only.
4. OG/Twitter `/icon-512.png` asset existence to confirm at deploy.

## 12. Independent reviewer verdict

**APPROVED** — evidence-backed copy throughout, unknowns marked not
published, gates green (lint exit 0, build exit 0, QA PASS desktop+mobile
zero console errors). Report generated without re-running validation; test
and review verdicts cited from owning-lane evidence as recorded in the
mission tracker.
