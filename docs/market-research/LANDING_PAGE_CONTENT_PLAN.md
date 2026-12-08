# Landing Page Content Plan

Date: 2026-12-02. Scope: copy strategy ONLY — no implementation (a separate lane owns `landing/**`). Section order follows the live tree (`landing/src/app/page.tsx:22-40`), NOT the stale `landing/README.md:88-103` list.

Global rules: every proof point resolves to a code `file:line` (audit doc) or stays out. Voice: plain,ledgers-over-adjectives. Banned page-wide: $ figures, metrics, testimonials, benchmarks, rival prices, roadmap dates, "only/fastest/best" (one exception in §Hero), SSO/billing/webhook/Rust-live claims, unverified `GATEWAY_BASE`, guardrail engine names until `site.ts` is fixed.

## 1. Nav

- Goal: orient + convert in one glance. Copy: brand + 4 anchors (Product, Govern, Workspace, Docs) + GitHub + Get Started buttons.
- Proof: none needed; links stay placeholder until repo exists (`landing/src/lib/site.ts:8-15`).

## 2. Hero

- Goal: state identity in <10s. Copy strategy: H1 = headline verbatim ("One Gateway for All Your AI Models & Agents"); sub = one sentence: "One OpenAI-compatible endpoint for every provider — with keys, hard budgets, guardrails, and cost tracking. Self-hosted, Apache 2.0." (mirrors `landing/src/app/layout.tsx:26-27` metadata).
- Proof chips (max 3, all verifiable): "Apache 2.0" (`LICENSE:190`) · "OpenAI + Anthropic compatible" (`backend/src/tollms/api/public_gateway/router.py:216,250`) · "Self-hosted Compose" (Compose packaging; do not name services until verified — `site.ts:114` `STACK` is unverified here).
- CTA: Get Started (primary), GitHub + Docs (secondary). "Only" allowed once, in the exact cited form from positioning differentiator #1 context — otherwise banned.

## 3. PixelWipe (dividers)

- No copy. Keep as visual rhythm only.

## 4. Marquee

- Goal: capability ticker, not claims. Allowed items (single nouns, no verbs of superiority): Chat Completions · Responses · Messages · Images · Video · Keys · Budgets · Guardrails · Analytics · Evals · Agents · MCP. Each maps to a router file in the audit; drop any item whose lane isn't shipped (all 12 are).

## 5. WhatWeDo (problem → unify)

- Goal: 5 pain points, each answered by one shipped surface. Copy strategy: pain in user words, answer as feature + file pointer (pointer stays in plan, not on page).
- Pains→answers: key sprawl → virtual keys + rotation (`api/keys/router.py:66-123`); surprise spend → hard budgets 403 (`services/gateway/limits.py`); unsafe outputs → guardrails (`models/guardrail.py`); blind spend → per-key analytics + exports (`api/analytics/router.py`, `api/exports/router.py`); model chaos → Models.dev-synced repository (`api/repository/router.py`).
- Banned: naming rivals; implying SSO/billing coverage.

## 6. Outcomes (proof band)

- Goal: show, don't tell. Copy strategy: 3 outcome cards, each with a UI-mockup-style visual labeled "UI mockup — illustrative" (README convention `landing/README.md:95`) and a code-backed caption: "Budgets that 403 before spend" · "Every request on the ledger" · "Policies enforced pre-provider".
- Banned: real screenshots of seed/empty states (trust pages are honest empty states — do not screenshot as populated); any numeric outcome ("cut spend 40%").

## 7. Platform (how it works: Route / Govern / Ground)

- Goal: architecture in 3 tabs. Copy strategy per tab, each claim code-pinned:
  - **Route**: one endpoint, 6 families; deterministic selector (cost/quality/latency) with allow-list supremacy; admit the static latency proxy (`services/routing/selector.py:1-12`). Mention custom/OpenAI-compatible backends (vLLM/Ollama-class) via `factory.py:46`.
  - **Govern**: keys → IP rules → budgets → guardrails → ledger; Idempotency-Key replays free (`public_gateway/idempotency.py:265-292`).
  - **Ground**: Models.dev sync + per-model overrides (`services/model_repository/sync.py:91`); cost pins travel with rows (`services/gateway/costing.py:21-36`).
- Banned: Rust edge (staged), fallback-maturity parity claims, Gemini/Vertex tool-calling specifics (unverified).

## 8. Solutions (audiences)

- Goal: 3 audience cards mirroring positioning (platform teams / self-hosters / agent builders). Copy strategy: each card = job + 3 shipped bullets + 1 honest "not yet" line (SSO for platform teams; provider breadth for self-hosters comparing managed; framework-coupled deploy for agent builders vs LangSmith). Honest gaps convert better than hidden ones.
- Banned: "enterprise-ready" (no SSO); "any model" (6 families + OpenAI-compatible).

## 9. Knowledge (docs/proof links)

- Goal: route to depth. Copy strategy: 4 cards — Capability audit (this plan's sibling doc), Gap analysis, Positioning, Competitor research — plus API shape examples (`/v1/chat/completions`, `/v1/messages`, `/v1/me`, `/v1/models`). Code fence shows `GATEWAY_BASE` ONLY after it verifies for publication (currently `site.ts:24` unverified — ship with `http://localhost` self-host example instead).
- Banned: external outbound links (all placeholders); rival $ tables.

## 10. CTA + Footer

- CTA copy: "Run your own gateway." + Get Started (primary) + Docs (secondary). No urgency tricks, no "free forever" $ framing — say "Apache 2.0, your infra."
- Footer: License (Apache 2.0, `LICENSE`), GitHub, Docs, Roadmap, Community — all placeholder-aware (`site.ts:8-15`); Trust/Security/Subprocessors/Legal links map to shipped surfaces (`api/legal`, `api/privacy`, `api/incidents`) but pages render empty/seed states — label accordingly, never fake content.

## Verification checklist (plan acceptance)

- [ ] Every section's proof points resolve to audit `file:line`s.
- [ ] Zero $ figures, zero metrics/testimonials, zero rival prices on-page.
- [ ] V2 items (SSO, billing, webhooks, SDK/CLI, Rust-live) appear only as "Planned", undated.
- [ ] `site.ts` guardrail naming fixed before §Platform ships engine names.
- [ ] `GATEWAY_BASE` verified before any code fence uses it; otherwise localhost example.
- [ ] Outbound links un-placeholdered before launch (footer honesty line removed).
