# ToLLma Product Capability Audit

Date: 2026-12-02. Method: direct file reads (package is `tollms`, not `tollma`). Every shipped claim carries a `file:line`; every limit names the file that proves it.

## 1. Gateway core — SHIPPED (Python; Rust staged, NOT live)

- In-app chat pipeline: `POST /api/v1/chat` (chat), `POST /api/v1/stream` + `GET /api/v1/stream/{generation_id}` reattach + `POST /api/v1/generations/{id}/cancel` + by-client-key/status reads. Streaming is subscriber-model (drop ≠ stop; reattach replays). — `backend/src/tollms/api/gateway/router.py:68,81,100,111,118,125`
- Public OpenAI/Anthropic-compatible surface: `POST /v1/chat/completions`, `POST /v1/responses`, `POST /v1/messages`, `GET /v1/me`, `GET /v1/models`, `POST /v1/images/generations`, `POST /v1/images/edits`, `POST /v1/videos/generations`. `anthropic-version` accepted, not required. Media returns b64-only payloads. — `backend/src/tollms/api/public_gateway/router.py:216,233,250,269,278,299,314,329`; b64 at `:191-199,202-213`
- Provider families: OpenAI (+ responses/chat/embeddings/images/audio/video via `CustomAdapter`-capable OpenAI family), Anthropic Messages, Gemini, Vertex AI, Bedrock Converse, Custom/OpenAI-compatible. — `backend/src/tollms/services/gateway/factory.py:28-47`; adapters in `backend/src/tollms/services/gateway/adapters/` (`openai.py`, `anthropic.py`, `gemini.py`, `bedrock.py`, `base.py`). NOTE: `landing/src/lib/site.ts:29-84` claims Gemini/Vertex `tools: false` ("function calling not yet mapped") — NOT re-verified in adapter code here; treat tool-mapping per family as the adapter files say, and keep the site.ts caveat until an adapter read confirms.
- Idempotency: `Idempotency-Key` header adopts body `client_key` semantics; conflicts 422; fingerprints cover endpoint+model+body; winner-replay with zero provider I/O. — `backend/src/tollms/api/gateway/router.py:51-65`; `backend/src/tollms/api/public_gateway/idempotency.py:52-83,265-292`
- Limits: per-key windows rpm/rph/rpd + tpm/tpd, per-model rpm/tpm overrides, lifetime + daily + monthly spend caps in micro-USD, over-budget 403 trip flag; Valkey outage fails open (logged). — `backend/src/tollms/services/gateway/limits.py:1-47,376-460,563-601`
- Costing: pure engine (input/output/cache-read/cache-write/reasoning, per-1M rates; repository wins per-field; unpriced rows stay NULL with `pricing_pin`). Media rate card: OpenAI image tables + token fallback + Sora per-second, provenance-tagged (`official`/`derived`/`model`/`unknown`). — `backend/src/tollms/services/gateway/costing.py:84-135`; `backend/src/tollms/services/cost_estimator.py:1-20,208-230,330-346`
- Routing: deterministic selector — allow-list → capability filter → strategy (cost/quality/latency) → explicit override (never beats allow-list); total-order tie-breaks; latency strategy is a documented STATIC context-window proxy. Per-key routing config + decision audit trail. — `backend/src/tollms/services/routing/selector.py:1-12,71-79,82-169`; `backend/src/tollms/api/keys/router.py:170-203`
- Providers: CRUD + draft-validate (no persist) + atomic register + validate + discover + credential-security + reliability (breaker/health, never probes). — `backend/src/tollms/api/providers/router.py:49-55,74-101,104-121,113-121,124-142`
- **Limitation — Rust edge is NOT serving**: `rust/gateway/src/routes.rs:1-14` (chat-first; images/video → 422), `rust/gateway/src/lib.rs:1-22` (remote evaluators stay remote; cutover seam staged). Python gateway is the live path. Do not position Rust as live.
- **Limitation — `rust/gateway/Cargo.toml:5-8` has NO `license` field** (packaging gap vs `LICENSE:190` Apache-2.0 holder Titan Natesan). Do not advertise until fixed.

## 2. Model intelligence — SHIPPED

- Catalog (provider-level entries) + repository (model-level rows) + canonical views + lookup/suggest + sync + map: `backend/src/tollms/api/catalog/router.py:20-52` (list/get/connection-template/stats); `backend/src/tollms/api/repository/router.py:42-148` (stats/models/canonical/lookup/sync/map/sync-history)
- **Models.dev is the sole source** (backend policy; LiteLLM/OpenRouter grandfathered upstream ids accepted at mapping time — grandfathering NOT re-verified in code here, keep as policy claim): `backend/src/tollms/services/model_repository/sync.py:91`; `backend/src/tollms/services/model_repository/sources.py:21-23`
- **Limitation**: catalog breadth is 6 gateway families; breadth gap vs LiteLLM/Portkey/OpenRouter is real (see gap analysis B1).

## 3. Governance — SHIPPED, with explicit absences

- Keys: create (raw shown once), list/get/patch/delete, rotate (old dies immediately), policy upsert (all-null = unlimited), IP rules replace (`[]` clears), model-permission replace, per-key analytics, routing config + decisions. — `backend/src/tollms/api/keys/router.py:66-203`
- Budgets: pools CRUD + events ledger; org budgets under orgs surface. — `backend/src/tollms/api/budgets/router.py:17-62`; `backend/src/tollms/api/orgs/router.py:29-55` (orgs/members/permissions/teams/invitations/requests/audit/keys/providers/budgets/analytics composition)
- Guardrails: policies CRUD/clone/enable/test, templates + from-template, evaluators CRUD + revalidate, credentials-validate, effective-policy, triggers list/get; engines `deterministic/laya/openai_moderation/jev/llm` (`backend/src/tollms/models/guardrail.py:48-53`), 10 categories (`:56-66`), enforcement `monitor/warn/block` (`:29-32`), stages pre/post/both (`:35-38`), scope global/provider/key (`:81`). CONFLICT: `landing/src/lib/site.ts:87-105` lists `EVALUATORS` with `internal` (code says `deterministic`), `ENFORCEMENT` without `warn`, `POLICY_SCOPE` as `global/api_key` (code says `global/provider/key`) — site.ts must be corrected before publishing guardrail claims.
- Prompt logging + retention + purge + CSV/JSONL export. — `backend/src/tollms/api/prompt_logging/router.py:28-152`
- **ABSENT (verified by zero-match grep over `backend/src/tollms`)**: SSO/SAML/OIDC/SCIM; Stripe/billing/subscriptions (`billing` hits are abuse-category labels, ledger comments, and eval fixtures only — no billing product); webhooks (only Lago-style third-party DX, not a ToLLma surface).
- Auth is email/password + Google OAuth only: signup/login/refresh/logout + verify/resend + forgot/reset + restore + `/me`. — `backend/src/tollms/api/auth/router.py:65-130,132-178,181-220`

## 4. Observability — SHIPPED

- Analytics (user dashboards: summary/timeseries/breakdown/models/heatmap/performance/conversations/widgets + CSV/XLSX/JSON exports). — `backend/src/tollms/api/analytics/router.py:43-131`; `backend/src/tollms/api/exports/router.py:59-77`
- Request-log ledger (list/summary; success/failed/cancelled/regenerated). — `backend/src/tollms/api/request_logs/router.py:19-49`
- Conversation exports (MD/JSON/PDF) + export history. — `backend/src/tollms/api/exports/router.py:19-86`
- Traces API surface present (`backend/src/tollms/api/traces/`); evals: datasets/items/runs (202-queued worker runs)/compare/failure-analysis. — `backend/src/tollms/api/evals/router.py:56-184`
- **Limitation**: no Langfuse-grade annotation queues / rubrics marketplace / Prompt Hub; evals are worker-run, not a hosted eval cloud.

## 5. Workspace / DX — SHIPPED except SDK/CLI

- Frontend routes verified in `frontend/src/app/`: `admin/ agents/ analytics/ api-keys/ auth/ budgets/ c/[conversationId]/ docs/ evals/ guardrails/ health/ invite/ knowledge/ legal/ login/ memory/ notifications/ prompt-logs/ prompts/ providers/ settings/ share/ signup/ tools/ traces/ trust/ verify/ organizations/` (+ `components/`). Chat = `c/[conversationId]`; conversations listing page NOT separately confirmed (chat composer + `api/conversations` + analytics `conversations` widget cover history).
- Trust pages: `trust/` (overview) + `trust/security/`, `trust/subprocessors/`, `trust/disclosure/` — honest empty/seed-fallback states per frontend lane (verify before screenshotting).
- **ABSENT**: no SDK/CLI product in `backend/src` (only third-party `npm` package metadata inside catalog fixtures, e.g. `backend/tests/test_catalog_template.py:36-59`). DX is OpenAI/Anthropic SDK compat over `/v1`, not a ToLLma SDK.

## 6. Agents / tools / knowledge — SHIPPED (bounded)

- Agents: CRUD + versions/publish/rollback/archive + grants + runs/steps inspector; secrets write-only (never echoed) + rotate + access-events. — `backend/src/tollms/api/agents/router.py:37-292`
- Tools + MCP: tools CRUD + credential-bind + test-invoke + approval approve/reject (no self-approval); MCP servers CRUD + discover. — `backend/src/tollms/api/tools/router.py:39-183`
- Embeddings: platform-admin `embd` service management (status/config/switch/download/catalog/benchmark) — `backend/src/tollms/api/embedding_service/router.py:26-85`. It is an admin-managed service, NOT a public `/v1` embeddings proxy; do not copy the "proxy via sidecar" phrasing without the admin-only qualifier.
- OCR: thin HTTP client over internal OCR service (`POST /v1/extract`, models, health/ready) — `backend/src/tollms/services/ocr/client.py:1-40`; routing in `backend/src/tollms/services/ocr/routing.py`. Thin routing client, not an OCR engine.
- Privacy: consents, retention, DSR submit/list/transition, full export, erasure. — `backend/src/tollms/api/privacy/router.py:69-160`
- Legal: public docs + versioned bodies; platform-admin upserts; authed acceptances + reaccept checks. — `backend/src/tollms/api/legal/router.py:15-57`
- Governance-manual: provider policies (platform-admin writes) + abuse reports/appeals. — `backend/src/tollms/api/governance/router.py:30-126`
- Incidents: public intake (vuln/complaint/legal-contact, rate-limited, unauthenticated by design) + public subprocessors feed + platform-admin review queues. — `backend/src/tollms/api/incidents/router.py:30-67,82-288`

## 7. Packaging / license / DB

- `LICENSE:2-190`: Apache-2.0, holder Titan Natesan. Backend/frontend/landing packaging Apache-2.0; `rust/gateway/Cargo.toml:5-8` missing `license` — gap, flag to packaging lane, never advertise.
- Single alembic head `db02_db11_missing_fk_indexes` (dir `backend/alembic/versions/` lists it last; live DB at head, 93 tables per DB lane). Downgrades documented-lossy; soft-delete + user/org ownership scoping.
- Landing current (read-only reference): section order `Nav/Hero/PixelWipe/Marquee/WhatWeDo/Outcomes/Platform/Solutions/Knowledge/CTA/Footer` (`landing/src/app/page.tsx:22-40`); ALL outbound links placeholder (`landing/src/lib/site.ts:8-15`, `IS_PLACEHOLDER_LINKS=true`) with `GATEWAY_BASE=https://gateway.tollma.dev/v1` (`:24`) — verify before publishing; metadata strong (`landing/src/app/layout.tsx:23-89`, title+description+OG/Twitter/icons/manifest) but NO robots/sitemap/og-image under `landing/`; `landing/README.md:88-103` section list is STALE vs `page.tsx` (old 10-section list vs current components) — do not copy README sections into the plan.
