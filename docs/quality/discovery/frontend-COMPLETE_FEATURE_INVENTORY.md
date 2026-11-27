# Complete Feature Inventory (UI-visible behaviors only, code-evidenced)

Scope: what a user can see/do in the browser. Each bullet names the surface + the code that renders/calls it. Backend-only behavior excluded.

## Chat (`/`, `/c/[conversationId]`)

- New/transient chat + open conversation (`app/page.tsx:9 Home`, `app/c/[conversationId]/page.tsx` server → `ChatWorkspace.tsx:1218 main#main-content`).
- Composer (`chat/ChatComposer.tsx:117`): provider/model/key pickers, reasoning-level control (`ReasoningSelector/ReasoningPanel`), attachment picker w/ 25MB + max-count guards (`:441-445`), XHR upload progress (`services/api.ts:uploadChatAttachment`), send disabled until `ready` (`:190,926-937`) with fix banners (`:625-749`), Enter/Shift+Enter per preference, `/` focus, `Alt+R` regenerate, `Alt+X` stop.
- Streaming: `POST /gateway/stream` + reattach `GET /gateway/stream/{id}` + cancel (`streamChat/streamGeneration/cancelGeneration`); conflict-adopt on 409 (`onConflict`); refresh recovery via `getActiveGeneration/getGenerationByClientKey`; idempotency `client_key`.
- Message features: markdown + citations (`ResponseMarkdown`, `InlineCitation`, `Sources`), code blocks, Mermaid (`MermaidBlock`), HTML preview (`HtmlPreview`), thinking blocks (`thinkBlocks`, `reasoning.ts`), tool calls (`tools/ToolCall`), edit (`editMessage`) / regenerate (`regenerateMessage`) / activate-generation / branch create-switch-tree-path (`createBranch/getBranchTree/getConversationTree/getConversationPath/selectConversationBranch`), message history pager (`MessageHistoryDialog`), siblings/children pagers.
- Conversation ops: create/rename/pin/delete (`listConversations/listConversationPage/getConversation/...`), usage meter (`getUsage`), manual compact (`compactConversation`, 409/422 surfaced), share create/disable/regenerate + public view (`ShareDialog`, `share/[token]`), export (`exportConversation(s)`), search (`searchConversations`, `SearchModal`, `useWorkspaceSearch`), benchmarks drawer (`BenchmarksDrawer` + `benchmarkLogic`), media generation cards/viewer/skeleton (`media/*`), model-capability gating (`capabilities.ts`, `useModelCapabilities`, `scopedModels`, `chatKeyStore` problem flow).
- Panels: `ChatHeader`, `ChatSettingsPanel`, left conversations list (search/pin), right intelligence portal (`SidebarPanelPortal`).

## Providers & Models (`/providers`)

- Provider CRUD + validate/discover/draft-validate/register (`providers/page.tsx:100`, `ProviderWizardModal`, `ModelForm`, `RegisterModelDrawer`, `CatalogBrowser`, `fields.ts`, `ConnectionTemplateFields`).
- Model CRUD + repository lookup/map (`lookupRepositoryModel/mapDiscoveredModels`), capability flags (`capability-flags.test`, `CapabilitySections`), reasoning metadata (`modelform-reasoning`), reliability card (`ReliabilityCard`, `getProviderReliability`), per-model detail drawer.
- Observed states: unconfigured empty, validating spinner, discovery results, field errors, toasts.

## API Keys (`/api-keys`)

- Personal keys table (`KeyTable`): create (`KeyForm` → `RawKeyDialog` one-time secret + copy), edit (`KeyEditDrawer`), delete/rotate (confirm), policy (`PolicyForm`), endpoint perms (`EndpointPermissions`), model perms (`ModelPermissionsEditor/Chips`), IP rules (`IpRulesEditor`), budget attach (`BudgetBar`), key health (`KeyHealthSection`), status pill (`StatusPill`), logging toggle (`KeyLoggingField`).
- Org keys (`OrgKeysPanel/OrgKeyEditDrawer/OrgKeyDetailsPanel`, `orgKeyStatus`).
- Routing (`RoutingPanel`): get/put config + decisions list.
- Analytics tab: 25 widgets (`analytics/*`: spend trend/volume/heatmap/gauge/burn-rate/donut/endpoint table+trend/latency/token/model/provider/top-consumers/insights). Range presets + export.

## Budgets (`/budgets`)

- Pool list → create/edit (`PoolForm` + `poolValidation.ts`) / delete (confirm) / detail drawer (`PoolDetail`: events list). Loading + error boundaries.

## Guardrails (`/guardrails`)

- Policies table → create (`GuardrailFormDialog`) / edit (`GuardrailEditDrawer`) / clone/enable/disable/delete/test (`TestInvokePanel`-style result). Templates gallery → instantiate. Key attach/detach (`KeyGuardrailsSection`). Evaluators CRUD + credential validate/revalidate. Trigger history (`TriggerHistoryPanel`) + Laya health (`getLayaHealth`).

## Prompts (`/prompts`, `/prompts/[id]`)

- Template list + create/edit/delete; versions (create/publish/compare); playground (variables form → render/test with missing-var hints `extractVariables/findMissingVariables`).

## Agents (`/agents`, `/agents/[id]`)

- Agent CRUD; versions (publish/rollback/archive); grants (user/key scoping); secrets (CRUD/rotate/bind + access events); runs (list/get/steps timeline via SSE `subscribeRunEvents`, cancel, test-invoke with idempotency key); approvals inbox (approve/reject + comment).

## Tools & MCP (`/tools`)

- Tool registry: CRUD, patch, credential bind, test-invoke, approval approve/reject. MCP servers: CRUD, discover → discovered-tools, patch. Secrets section mirrors agent secrets.

## Knowledge (`/knowledge`, `/knowledge/[id]`)

- KB CRUD; documents (upload w/ type/size guard, list, reindex, delete, ingest-job status); retrieval config editor (top_k/threshold validation); retrieve playground (query → scored hits); embedding migration panel (start/cutover/rollback/retire + `migrationProgress`).

## Memory (`/memory`)

- Facts by scope tab (user/org/agent) + status filter + search; create dialog; correct-in-place; delete (confirm); recall-preview playground.

## Evals (`/evals`, `/evals/[id]`)

- Datasets CRUD; items add/bulk-add (JSON error inline); runs start/get; results/failures/comparison views; run-status helpers (`isEvalRunTerminal`).

## Traces (`/traces`, `/traces/[id]`)

- Trace list w/ scope/status/latency/search filters + cursor pages; detail span tree (`buildSpanTree`), span detail, flatten/normalize helpers.

## Prompt Logs & Scores (`/prompt-logs`)

- Logs: filters + cursor pages, detail drawer, delete/purge (confirms), export download, retention display, per-key logging toggles, org settings form. Scores: definitions CRUD. Hierarchy/observability pinned by tests.

## Analytics (`/analytics`)

- Summary/timeseries/breakdown/models/heatmap/performance/conversations/widgets (`getAnalytics*`); KPI cards; range selector + org chip; CSV exports (`downloadAnalyticsExport` w/ truncation notice); tables + charts.

## Admin (`/admin`)

- 13 sections (overview/health/usage/costs/tokens/cache/media/errors/models/providers/users/api-keys/compliance) + live SSE health charts (`useAdminHealthStream`, 60-sample window, backoff, 403 terminal + `ForbiddenState`); per-section skeletons + error retry; compliance case queues (`complianceApi.ts`, `trust.ts` admin fetch).

## Organizations (`/organizations/[id]`, `/organizations/invites`, `/invite/[token]`)

- Settings edit; members (invite/suspend/resume/remove/assign-sets); teams CRUD + members + sets; permission sets CRUD/clone + picker; invitations/requests approve/reject/resend/cancel; providers/models/org-keys/budget/audit/analytics/operations panels; member analytics. Join flows: preview → accept/reject; my-invitations list.

## Settings (`/settings`)

- Profile; password (local) vs provider card (`authProvider.ts:accountSecurityMode`); sessions (revoke one/all); orgs (create/join); chat preferences (persisted, server-synced `usePreferencesSync`); privacy consents/cookies; retention; data rights (DSR submit, full export); danger zone (delete-request/restore w/ password confirm); age confirm; embedding service (status/catalog/plan/switch/download/benchmark w/ explicit-confirm + dims-change warning).

## Auth (bare pages)

- Login/signup (`AuthCard`), verify + resend, OAuth callback, forgot/reset password (3 states), Google entry (`googleLoginUrl`). Session: httpOnly cookie + `localStorage:tollma_access_token` (`store/auth.ts:TOKEN_KEY`); 401 refresh-once (`services/api.ts:req`); logout clears stores + `tollma_session` cookie (`clearAuthAndCredentialCache/reset`).

## Sharing (public, no shell)

- `share/[token]` read-only conversation view (`PublicConversationView`); invalid-token empty. No composer, no auth.

## Docs (`/docs*`)

- Index + authentication + OpenAI (`/v1/chat/completions`) + Anthropic (`/v1/messages`) + advanced (responses/media/limits). `DocsNav` + `DocBlock` copy buttons.

## Legal & Trust

- `/legal` list → `/legal/[slug]` viewer + acceptance action; `/trust` hub → `/trust/security` controls table + provider policies, `/trust/subprocessors` table, `/trust/disclosure` vuln-report form → receipt (`submitVulnReport`).

## Notifications (`/notifications`)

- List + unread filter; mark one/all read; counts (`unreadCount`); empty + error retry.

## Health (`/health`)

- Server-rendered status cards: Next.js ok + backend `GET /health` result; home link. No shell, no auth.

## Cross-cutting UI

- Search: `SearchModal`/`CommandPalette` (Ctrl+K) over conversations + commands; `useWorkspaceSearch`; conversation search (`Ctrl+Shift+F`).
- Shortcuts overlay (Ctrl+/), 19 shortcuts, `tollma:*` events.
- Offline banner (`role=alert`), verification banner, deletion gate screen.
- Toasts (`sileo` via `lib/notify.ts`): CRUD success, `toastApiError` w/ retry when `retryable`, promise/upload toasts, sticky loading, contrast mode for critical events.
- Errors: per-route `error.tsx` + `ErrorState` retry; 429 `Retry-After` parse; 403/404/409/422 surfaced in human copy (`lib/errors.ts:FALLBACK_MESSAGES`).
- Responsive: card/stat grids collapse (`Grids.tsx`), sidebar off-canvas `<md`, tables horizontal-scroll, dialogs `max-w-lg inset-x-4`.
- Motion: `data-animations=off` switch + `prefers-reduced-motion` CSS; streaming cursor/shimmer gated.
