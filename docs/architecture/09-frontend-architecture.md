# 09 — Frontend Architecture

## Stack and structure

- **Next.js 16.5.1** App Router, React 19.2.8, TypeScript 5.x, Tailwind CSS v4, `reactCompiler: true`, `output: "standalone"` (`frontend/next.config.mjs`).
- State/data: **zustand** stores (`frontend/src/store/`: auth, chat, org, settings, glass), **TanStack Query** (`lib/query.tsx`), typed service modules (`src/services/*.ts`), hooks (`src/hooks/*.ts`), UI primitives (`src/components/ui/`), chat primitives (`src/components/ai-elements/`), charts (`src/components/charts/`), shell/sidebar (`components/Shell.tsx`, `components/Sidebar/`), auth (`components/auth/`), theme (`components/theme/`), trust/legal (`components/trust/`), logging (`components/logging/`).
- Compose `frontend` runs the dev server (`target: dev`) and SSR targets `BACKEND_URL=http://platform-workspace:8000`. Every browser API call — auth/app/admin APIs, generation streaming/reattach/cancel/status, chat attachments upload/content, chat key/model pickers, provider/model data — uses `apiBase()` (`BACKEND_URL ?? NEXT_PUBLIC_API_URL ?? http://localhost:8000`) targeting `platform-workspace :8000`. The previous legacy gateway base (`gatewayBase`/`NEXT_PUBLIC_GATEWAY_URL`/`:8103`) was removed; `api.test.ts` pins that a stale `NEXT_PUBLIC_GATEWAY_URL` is ignored. The frontend never calls the Rust gateway `:8101`; in-app `/docs` pages show external SDK chat examples at `http://localhost:8101/v1` and public media examples at `http://localhost:8000/v1`.
- Local development may run host `next dev :3000`; unit tests use Vitest; E2E uses Playwright serial (`workers: 1`, `retries: 0`).

## Routes (`frontend/src/app/`)

| Route | Purpose |
|---|---|
| `/` | Chat workspace (new conversation), `/c/[conversationId]` existing conversation |
| `/login`, `/signup`, `/verify`, `/auth/forgot-password`, `/auth/reset-password`, `/auth/callback`, `/invite/[token]` | Authentication, verification, password reset, OAuth callback, org invitation acceptance |
| `/providers` | Provider management wizard, detail drawers, validation/discovery, model registration |
| `/api-keys` | API key list/create/rotate/revoke, policies, IP rules, model permissions, per-key analytics/routing |
| `/analytics` | User analytics (KPIs, timeseries, breakdowns, heatmap, performance, exports; range label explicitly UTC per DEF-QA-11) |
| `/organizations/[id]`, `/organizations/invites` | Org overview/settings/members/teams/permissions/providers/keys/budgets/audit/invites |
| `/knowledge`, `/knowledge/[id]` | Knowledge bases, document upload/status, retrieval test, embedding migration; KB dialog selects servable embedding models (DEF-QA-05) |
| `/agents`, `/agents/[id]` | Agent definitions/versions/grants/bindings/runs/test invoke |
| `/tools` | Tools registry, MCP servers, tool credentials, approvals |
| `/prompts`, `/prompts/[id]` | Prompt templates/versions/associations/render/test/compare |
| `/guardrails` | Guardrail policies/templates/evaluators/triggers |
| `/evals`, `/evals/[id]` | Eval datasets/runs/results/compare/failures |
| `/memory` | User/org/agent memory facts, recall preview, correction |
| `/prompt-logs`, `/traces`, `/traces/[id]` | Prompt-log exploration (configuration in Settings → Logging), trace/span inspector |
| `/settings` | Profile, appearance, chat, account, sessions, logging, privacy, retention, cookies, data rights, organizations, danger zone |
| `/admin` | Platform admin dashboard (aggregate analytics, health SSE, users, keys, models, providers, cache, media, errors, tokens) — gated client + server-side 403 |
| `/health` | Service health status view |
| `/notifications` | Inbox |
| `/share/[token]` | Public read-only conversation share (complete tree view, local-only navigation, no mutation controls) |
| `/legal`, `/legal/[slug]`, `/trust`, `/trust/security`, `/trust/disclosure`, `/trust/subprocessors` | Public legal/trust pages |
| `/docs`, `/docs/openai`, `/docs/anthropic`, `/docs/authentication`, `/docs/advanced` | In-app API usage documentation |

## API clients and auth handling

- `src/services/api.ts` is the central fetch wrapper: base URL selection, credentials/cookies, Bearer handling, JSON error envelope parsing, silent refresh retry on 401, and typed helpers. Per-domain service modules (`providers.ts`, `agents.ts`, `knowledge.ts`, `orgs.ts`, `guardrails.ts`, `prompts.ts`, `tools.ts`, `memory.ts`, `traces.ts`, `promptLogs.ts`, `evals.ts`, `benchmarks.ts`, `catalog.ts`, `apiKeys.ts`, `budgets.ts`, `embeddingService.ts`, `providerCapabilities.ts`, `trust.ts`, `admin.ts`, `agentRuns.ts`) wrap endpoints and normalize errors.
- `store/auth.ts` holds user/session state and scopes persisted state on login/logout; `store/org.ts` holds active workspace/org context. `Sidebar.tsx` applies URL org fallback only while org list is loading or org id exists in loaded orgs; unknown org URLs show "Organization not found" plus personal navigation (DEF-QA-10).
- Signup UI uses generic accepted response (`AuthCard.tsx`, `services/api.ts`, `services/trust.ts`): duplicate/production signups show generic toast and route to `/login` with no session establishment.
- Active generation type is `ActiveGeneration | null` matching API `200 null` (DEF-QA-08).
- Toasts (`components/ui/GlassToaster.tsx`) are wrapped in a `z-40` stacking context beneath `z-50` dialogs, preventing wizard toast overlap from intercepting Next clicks (DEF-QA-02).

## Chat and streaming

- Chat page composes conversation tree/path queries, active-path rendering, message version pagers (`request-version-nav-*`, `generation-nav-*`), `ConversationFlow.tsx` intelligence graph (custom SVG/HTML, cycle-safe layout, zoom 50–200%, active-path highlight, keyboard accessible), composer with capability-aware upload/reasoning controls, and stream consumption over the custom SSE endpoint (`POST /api/v1/gateway/stream`, reattach `GET /api/v1/gateway/stream/{id}`, cancel).
- History is built from the active path returned by `/api/v1/conversations/{id}/path`; model context and new sends target `active_leaf_message_id`.
- Compaction UI: `/compact` exact-match intercept (single-flight, never sent to LLM), summary nodes styled distinctly, context-window meter with manual compact action.
- Public share viewer reuses read-only graph/list rendering with local selection state; no mutation hooks render or fire.

## Settings, logging, and admin UX

- Settings sections use hash navigation and follow sidebar order; prompt logging configuration (global toggle, capture flags, per-key overrides, retention, effective summary, precedence) lives in Settings → Logging; `/prompt-logs` is exploration only (old `?tab=settings` redirects to `/settings#logging`).
- Prompt-log browser supports filters (trace/session/status/level/cost/token), encrypted body view gated by permission, CSV/JSONL metadata export, scores panel; retention count display.
- Admin page renders 11 sections (Overview, Usage, Costs, Tokens, Providers, Models, Users, Media, Cache, Errors, Health) with Recharts and live health SSE (`useAdminHealthStream`); client-side `platform_role` gate is defense in depth only (server returns 403).

## UI system and accessibility

- Glass design tokens in `src/app/globals.css` (`--glass-bg/border/blur/shadow`); `Card`/`Dialog`/`Dropdown` default to glass surface with solid option for dense tables/forms; single blur layer, no nested/animated blur. Theme studio + accent picker persisted per user.
- Brand: Space Grotesk sans / JetBrains Mono accents; square-corner ToLLma mark; dark-first with light-mode review parity.
- Accessibility: Radix primitives for dialogs/dropdowns/tooltips, focus states, keyboard shortcuts overlay, reduced-motion aware graph controls, labelled test ids for E2E, no colour-only status signals.

## Testing

- Vitest unit/component tests under `src/**/__tests__` and `*.test.ts(x)` (services, hooks, lib, components, analytics UTC label, KB embedding picker, sidebar org scope, wizard toast overlap, auth signup accepted).
- Playwright E2E (`frontend/e2e/*.spec.ts`) runs against live dev stack with mock LLM; serial (`workers:1`, `retries:0`); targeted specs cover auth, providers/wizard, keys, org/teams/permissions, KB, agents/tools, guardrails, generation/streaming, analytics, shares, legal/trust, admin health.
- Typecheck/lint: `npx tsc --noEmit`, `npm run lint`.

## Known limitations

- Compose frontend runs the Next dev server; production image/build hardening (`next build` standalone, non-root, TLS/reverse proxy) is not shipped.
- Frontend is client-heavy; SSR is minimal (shell/settings routes targeting `BACKEND_URL`), and backend `NEXT_PUBLIC_*` values are build/dev-time inlined.
- Large exports are synchronous/capped; background job queue UI is deferred.
- Some admin/legal/trust UI surfaces depend on external credentials or production-only configuration (Google OAuth/SMTP) and are exercised via mocks/fakes locally.
- Design docs under `docs/design/` define API contracts the UI relies on; backend remains authoritative for validation/authz.
