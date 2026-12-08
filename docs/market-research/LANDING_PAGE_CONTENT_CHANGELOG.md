# ToLLma Landing Page — Content Changelog (Revamp Mission, 2026-12-02)

Scope: copy + truth-source changes in `landing/**` only. Every item below was
driven by a numbered finding in the research/audit docs; nothing was invented.
Old claims removed are listed explicitly so reviewers can confirm absence.

## 0. Truth source fix — `landing/src/lib/site.ts` (drives all sections)

- **What changed:** `EVALUATORS` → `["deterministic", "laya",
  "openai_moderation", "jev", "llm"]`; `ENFORCEMENT` →
  `["monitor", "warn", "block"]`; `POLICY_SCOPE` → `["global", "provider",
  "key"]`.
- **Why:** audit §3 proved the old values (`internal` evaluator, missing
  `warn`, `global`/`api_key` scope) contradicted
  `backend/src/tollms/models/guardrail.py:29-81`. All section copy now reads
  guardrail truth from `site.ts`, which matches the backend.
- **Old removed:** `internal` evaluator name, `api_key` scope wording.

## 1. Hero (`hero.tsx`)

- **What changed:** proof chips pinned to verifiable facts only — "Open source
  · Apache 2.0", "OpenAI + Anthropic compatible", "Self-hosted gateway";
  sub-copy mirrors `layout.tsx` metadata ("One OpenAI-compatible endpoint for
  every provider — with keys, hard budgets, guardrails, and cost tracking.
  Self-hosted, Apache 2.0."). Floating pills derive counts from `site.ts`
  (`PROVIDERS.length` adapters, `GUARDRAIL_CATEGORIES.length` categories,
  per-key scope) via one-line context tooltips — provider names appear only
  as tooltips, never as superiority claims.
- **Why:** positioning doc §Identity + content plan §2 (headline verbatim,
  max 3 verifiable chips, no "only/fastest/best").
- **Old removed:** any numeric reach claims; provider-name badges as proof.

## 2. Marquee (`marquee.tsx`)

- **What changed:** 12 capability nouns only — Chat Completions · Responses ·
  Messages · Images · Video · Keys · Budgets · Guardrails · Analytics · Evals
  · Agents · MCP.
- **Why:** content plan §4 (ticker, not claims; each item maps to a shipped
  router surface in the audit).
- **Old removed:** "+7 ADAPTERS" note and any adapter-count framing.

## 3. WhatWeDo (`what-we-do.tsx`)

- **What changed:** 3 pillars — Secure (virtual keys shown once, SHA-256,
  IP/model allow-lists, personal-or-org scope), Govern (hard-budget 403s +
  guardrails with monitor/warn/block, global/provider/per-key scope), Observe
  (per-key analytics, request + prompt logs with retention, exports). Lede
  names the 5 pains in user words.
- **Why:** content plan §5; pains→answers each resolve to an audit
  `file:line` (`api/keys`, `services/gateway/limits`, `models/guardrail`,
  `api/analytics` + `api/exports`, `api/repository`).
- **Old removed:** "200+" / "9000+" style metrics; DraftNote-style draft copy.

## 4. Outcomes (`outcomes.tsx`)

- **What changed:** 3 code-backed stats replace marketing metrics — **403**
  (pre-provider deny status), **3** (metadata/cost/token ledgers), **10**
  (guardrail categories). Quotes are capability statements, not testimonials;
  mini-visuals are abstract and `aria-hidden`.
- **Why:** content plan §6 (show, don't tell; zero numeric outcomes; no seed-
  state screenshots).
- **Old removed:** "∞ slides" stat; any invented percentages or customer
  quotes.

## 5. Platform (`platform.tsx`)

- **What changed:** 8-layer scroll diagram (Register → Issue keys →
  Authenticate → Rate limit → Guardrails → Route/translate → Provider/
  normalize → Observe) with audited copy per layer: deterministic selector
  with allow-list supremacy + static latency proxy admitted (L06); over-limit
  DENY with Retry-After, no queue (L04); 10 categories, monitor/warn/block,
  default warn, global/provider/key scope (L05); 6 provider families,
  Gemini/Vertex stream-only (L06); metadata/cost/token ledgers, analytics
  reads ledgers (L08); prompt logging as a separate workspace tap off L01.
- **Why:** audit §§1–4 + content plan §7 (every claim code-pinned).
- **Old removed:** "Six-families" wording (now "6 families"); Rust-edge
  serving claims (Python gateway is the live path); Gemini/Vertex tool-calling
  specifics (unverified — stream-only stated instead).

## 6. Solutions (`solutions.tsx`)

- **What changed:** provider grid reads name + API type from `site.ts` (6
  verified adapters + "Don't see yours?" catch-all on the `custom`
  OpenAI-compatible adapter); audience cards mirror positioning (platform
  teams / self-hosters / agent builders) each with one honest "not yet" line
  (SSO, provider breadth, framework-coupled deploy vs LangSmith).
- **Why:** positioning §§Audience/Differentiators + content plan §8
  (banned: "enterprise-ready", "any model").
- **Old removed:** "tOllMA" miscasing (now "ToLLma" everywhere); "Providers"
  aria-label (now "Capability ticker" on marquee / accurate labels per
  section).

## 7. Knowledge (`knowledge.tsx`)

- **What changed:** 4 guide cards (Routing / Governance / Ledger themes) with
  meta line "Guide • topic" (no invented dates); code fence uses localhost
  self-host example — `GATEWAY_BASE` (`https://gateway.tollma.dev/v1`)
  deliberately NOT published until verified.
- **Why:** content plan §9 (route to depth; banned: outbound links, rival $
  tables, unverified `GATEWAY_BASE`).
- **Old removed:** icon.svg entry from any asset/copy list (icons now served
  via PNG manifest entries declared in `layout.tsx`).

## 8. CTA + Footer (`closing.tsx`, `get-started.tsx`)

- **What changed:** CTA copy "Run your own gateway." + Get Started / Docs
  (no urgency tricks, no "free forever" framing — "Apache 2.0, your infra").
  Footer carries the on-page honesty line: "GitHub, docs, and roadmap links
  are placeholders until the public repository exists." License pill
  "Apache 2.0 · Self-hosted".
- **Why:** content plan §10 + positioning §Banned claims (placeholder-aware
  footer; trust pages labeled honestly, never faked).
- **Old removed:** "ledger label" footer wording that overstated ledger scope.

## 9. SEO (`layout.tsx`, `public/robots.txt`, `public/sitemap.xml`)

- **What changed:** metadata (title/description/keywords, OpenGraph +
  Twitter `summary_large_image` with `/icon-512.png`, PNG favicon set +
  manifest) + new `robots.txt` (Allow + sitemap pointer) + new `sitemap.xml`
  (single canonical URL `https://tollma.dev/`, lastmod 2026-12-02).
- **Why:** revamp SEO requirement; canonical host `https://tollma.dev`
  declared once via `metadataBase`.
- **Note:** OG/Twitter images reference `/icon-512.png`; verify the asset
  exists at deploy (flagged in final report, not blocking).

## 10. Build hygiene (`landing/package.json`)

- **What changed:** `lint` script = `tsc --noEmit` (typecheck gate for the
  landing lane).
- **Why:** mission verification gates (lint exit 0).

## Verification pointers

- Old-claim grep over `landing/src` (2026-12-02): no `200+`/`9000+`,
  `DraftNote`, `internal` evaluator, `api_key` scope, `ADAPTERS` note,
  `tOllMA` casing, or ∞ stat remain. (The `∞` fallback branch in
  `outcomes.tsx` is dead code — all three stats carry non-null `countTo`.)
- `site.ts:100-105` guardrail truth matches
  `backend/src/tollms/models/guardrail.py:29-81` (deterministic engines,
  monitor/warn/block, global/provider/key).
- `IS_PLACEHOLDER_LINKS=true` (`site.ts:15`) + footer disclosure line both
  present — no visitor can mistake placeholders for live links.
