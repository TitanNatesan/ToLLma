# API Usage Inventory — service → endpoint map (frontend)

- Base resolvers: `services/api.ts:apiBase()` → `BACKEND_URL ?? NEXT_PUBLIC_API_URL ?? http://localhost:8000`; `apiUrl()` prefixes raw-Response paths. Admin stream hook duplicates it (`hooks/useAdminHealthStream.ts:38-44`, OBSERVED drift risk).
- Auth transport: `Authorization: Bearer <localStorage:tollma_access_token>` + `credentials:include` (httpOnly `tollma_session` cookie). 401 (non-`/auth/*`): one `POST /auth/refresh` then retry; else `useAuthStore.reset()` (`services/api.ts:req`). 403 verification/deletion → refetch user for banner/gate. 429 → `Retry-After` parsed (`parseRetryAfter`).
- Pagination: cursor via `X-Next-Cursor` response header (conversations, triggers, logs, traces, memory, admin lists); raw `fetch(apiUrl())` used wherever the header is needed since `apiRequest` returns body only.
- Streaming/SSE: gateway chat = `fetch` ReadableStream POST + GET reattach; run events + admin health = `EventSource`/stream GET.
- Method key: req = shared helper (method varies by call — see path suffix notes); get/post/patch/put/del map to HTTP verbs; `apiRequest` = verb from `init.method`.

## services/api.ts (core: providers, models, chat, gateway, auth, settings, analytics, messages, shares)

| Function | Method | Path |
|---|---|---|
| getLiveness / getReadiness | GET | `/health`, `/health/ready` |
| listProviders / createProvider | GET / POST | `/api/v1/providers` |
| updateProvider / deleteProvider | PATCH / DELETE | `/api/v1/providers/{id}` |
| validateProvider / discoverProviderModels | POST | `/api/v1/providers/{id}/validate`, `.../discover` |
| draftValidateProvider | POST | `/api/v1/providers/draft-validate` |
| getProviderReliability | GET | `/api/v1/providers/{id}/reliability` |
| registerProvider | POST | `/api/v1/providers/register` |
| listModels / createModel | GET / POST | `/api/v1/models` (+`?provider_id&search&capability`) |
| updateModel / deleteModel | PATCH / DELETE | `/api/v1/models/{id}` |
| lookupRepositoryModel | GET | `/api/v1/model-repository/lookup?...` |
| mapDiscoveredModels | POST | `/api/v1/model-repository/map` |
| listConversations / listConversationPage | GET (raw fetch for header) | `/api/v1/conversations[?search&limit&cursor]` |
| getConversation / createConversation | GET / POST | `/api/v1/conversations[/{id}]` |
| renameConversation | PATCH | `/api/v1/conversations/{id}` |
| pinConversation | PATCH | `/api/v1/conversations/{id}/pin` |
| deleteConversation | DELETE | `/api/v1/conversations/{id}` |
| getUsage | GET | `/api/v1/conversations/{id}/usage` |
| compactConversation | POST | `/api/v1/conversations/{id}/compact` |
| uploadChatAttachment | XHR POST (multipart, progress) | `/api/v1/chat/attachments` |
| attachmentContentUrl | GET (URL builder) | `/api/v1/chat/attachments/{id}/content` |
| streamChat | POST (ReadableStream) | `/api/v1/gateway/stream` (+`key_id`, `client_key`) |
| streamGeneration | GET (stream reattach) | `/api/v1/gateway/stream/{generationId}` |
| cancelGeneration | POST | `/api/v1/gateway/generations/{id}/cancel` |
| getActiveGeneration | GET (404→null) | `/api/v1/conversations/{id}/active-generation` |
| getGeneration | GET | `/api/v1/gateway/generations/{id}` |
| getGenerationByClientKey | GET (404→null) | `/api/v1/gateway/generations/by-client/{key}` |
| signup / login / logout | POST | `/auth/signup`, `/auth/login`, `/auth/logout` |
| getCurrentUser | GET | `/auth/me` |
| verifyEmail | GET/POST (`req`) | `/auth/verify?token=` |
| resendVerificationEmail | POST | `/auth/resend-verification` |
| forgotPassword | POST | `/auth/forgot-password` |
| validateResetToken | GET | `/auth/reset-password/validate?token=` |
| resetPassword | POST | `/auth/reset-password` |
| googleLoginUrl | URL builder | backend OAuth URL |
| getPreferences / updatePreferences | GET / PATCH | `/api/v1/settings/preferences` |
| updateProfile | PATCH | `/api/v1/settings/profile` |
| changePassword / setPassword | POST | `/api/v1/settings/password`, `.../password/set` |
| listSessions / revokeSession / revokeOtherSessions | GET / DELETE / POST | `/api/v1/settings/sessions[/{id}]`, `.../revoke-others` |
| requestAccountDeletion | POST | `/api/v1/settings/account/delete-request` |
| restoreAccount | POST | `/auth/restore` |
| getAnalyticsSummary/Timeseries/Breakdown/Models/Heatmap/Performance/Conversations/Widgets | GET | `/api/v1/analytics/{summary,timeseries,breakdown,models,heatmap,performance,conversations,widgets}?...` |
| downloadAnalyticsExport | GET (raw fetch, blob) | analytics export URL + `content-disposition` |
| searchConversations | GET | `/api/v1/search?...` |
| exportConversation(s) | GET (raw fetch) | `/api/v1/exports/conversations[/{id}?format=]` |
| getMessageHistory | GET | `/api/v1/messages/{id}/history` |
| editMessage | PATCH | `/api/v1/messages/{id}?key_id=` |
| regenerateMessage | POST | `/api/v1/messages/{id}/regenerate` |
| activateGeneration | POST | `/api/v1/messages/{id}/generations/{runId}/activate` |
| createBranch / getBranchTree | POST / GET | `/api/v1/conversations/{id}/branches` |
| getConversationTree / getConversationPath | GET | `/api/v1/conversations/{id}/tree`, `.../path` |
| selectConversationBranch | POST | `/api/v1/conversations/{id}/select` |
| getMessageSiblings / getMessageChildren | GET | `/api/v1/messages/{id}/siblings`, `.../children` |
| listShares / createShare | GET / POST | `/api/v1/shares[?conversation_id]` |
| disableShare / regenerateShare | DELETE / POST | `/api/v1/shares/{id}[/regenerate]` |
| getPublicShare | GET | `/api/v1/shares/public/{token}` |
| getRequestLogs | GET | `/api/v1/request-logs?...` |
| listChatKeys / listChatKeyModels | GET | `/api/v1/chat/keys`, `/api/v1/chat/models?key_id=` |

## services/admin.ts — BASE `/api/admin` (GET via `adminGet`)

`getAdminDashboard|Usage|Costs|Tokens|Cache|Media|Errors|Models|Providers|Users|ApiKeys` → `GET /api/admin/{dashboard,usage,costs,tokens,cache,media,errors,models,providers,users,api-keys}?...`; `getAdminHealth` → `GET /api/admin/health`. SSE stream (hook, not service): `GET /api/admin/health/stream` (`useAdminHealthStream.ts:29`).

## services/agentRuns.ts — `AGENT_RUNS_BASE=/api/v1/agent-runs`

`testInvokeAgent` POST `{BASE}/test`; `getAgentRunOut` GET `{BASE}/{runId}`; `listAgentRunStepsOut` GET `{BASE}/{runId}/steps`; `cancelAgentRun` POST `{BASE}/{runId}/cancel`; `approve|rejectRunApproval` POST `{BASE}/approvals/{id}/{approve,reject}`; `getRunApproval` GET `{BASE}/approvals/{id}`; `listRunApprovals` GET `{BASE}/{runId}/approvals`; `subscribeRunEvents` GET-stream `{BASE}/{runId}/events` (fetch).

## services/agents.ts — `AGENTS_BASE=/api/v1/agents`, `SECRETS_BASE=/api/v1/secrets`

Agents: `listAgents` GET `{BASE}?`, `getAgent` GET `{BASE}/{id}`, `createAgent` POST `{BASE}`, `updateAgent` PATCH `{BASE}/{id}`, `deleteAgent` DELETE, versions `GET|POST {BASE}/{id}/versions`, `publish|rollback|archive` POST `{BASE}/{id}/versions/{n}/{publish,rollback,archive}`, grants `GET|POST|DELETE {BASE}/{id}/grants`, runs `GET {BASE}/runs...` + `getAgentRun/getAgentRunSteps`. Secrets: `list|create GET|POST {SECRETS}`, `get|patch|delete|rotate {SECRETS}/{id}[/rotate]`, `listSecretAccessEvents` GET. `newIdempotencyKey` local UUID.

## services/apiKeys.ts — `BASE=/api/v1/keys`, `ANALYTICS_BASE=/api/analytics/api-keys`

`listApiKeys` GET `{BASE}`; `getApiKey` GET, `createApiKey` POST, `updateApiKey` PATCH, `deleteApiKey` DELETE, `rotateApiKey` POST `{BASE}/{id}/rotate`, `updateApiKeyPolicy|IpRules|ModelPermissions` PUT `{BASE}/{id}/{policy,ip-rules,model-permissions}`; analytics `getApiKeyAnalytics` GET `{BASE}/{id}/analytics`, `getKeyAnalytics|Timeseries|Network|Insights` GET `{ANALYTICS}/{id}/{...}`, routing `getKeyRouting` GET / `putKeyRouting` PATCH `{BASE}/{id}/routing`, `listKeyRoutingDecisions` GET `{BASE}/{id}/routing/decisions`.

## services/benchmarks.ts — `BENCHMARKS_BASE=/api/v1/benchmarks`

`listBenchmarkRuns` GET `{BASE}/runs?...`.

## services/budgets.ts — `BASE=/api/v1/budgets/pools`

`listBudgetPools` GET, `getBudgetPool` GET `{id}`, `createBudgetPool` POST, `patchBudgetPool` PATCH, `deleteBudgetPool` DELETE, `listBudgetPoolEvents` GET `{id}/events`.

## services/catalog.ts — `BASE=/api/v1/catalog`

`listCatalogProviders` GET `{BASE}/providers?...`, `getCatalogProvider` GET `{BASE}/providers/{slug}`, `getCatalogStats` GET `{BASE}/stats`, `getConnectionTemplate(+WithFallback)` GET `{BASE}/providers/{slug}/connection-template`.

## services/embeddingService.ts — `EMBEDDING_SERVICE_BASE=/api/v1/embedding-service`

`getEmbeddingStatus` GET `.../status`; `listEmbeddingCatalog` GET `.../models`; `planEmbeddingConfig` POST `.../config`; `switchEmbeddingModel` POST `.../switch`; `downloadEmbeddingModel` POST `.../download`; `listEmbeddingDownloads` GET `.../downloads`; `benchmarkEmbedding` POST `.../benchmark`.

## services/evals.ts — `EVALS_BASE=/api/v1/evals`

Datasets `list|get|create GET|POST {BASE}/datasets[/{id}]`; items `list|add|bulk GET|POST {BASE}/datasets/{id}/items[/bulk]`; runs `list|start GET|POST {BASE}/datasets/{id}/runs`, `getEvalRun` GET `{BASE}/runs/{runId}`, results/failures `GET {BASE}/runs/{id}/{results,failures}`, `compareEvalRuns` GET `{BASE}/runs/compare?...`.

## services/guardrails.ts — `GUARDRAILS_BASE=/api/v1/guardrails`

`list|get|create|update|delete GET|POST|PATCH|DELETE {BASE}[/{id}]`; `clone|enable|disable|test` POST `{BASE}/{id}/{clone,enable,disable,test}`; templates `GET {BASE}/templates`, `POST {BASE}/from-template/{key}`; `getLayaHealth` GET `{BASE}/health/laya`; credentials `POST {BASE}/credentials/validate`; evaluators `GET|POST {BASE}/{policyId}/evaluators`, `PATCH|DELETE {BASE}/evaluators/{id}`, revalidate POST; effective `GET {BASE}/effective?...`; triggers `GET {BASE}/triggers?...` (raw fetch for cursor) / `GET {BASE}/triggers/{id}`; key attach/detach POST/DELETE key links.

## services/knowledge.ts — `KB_BASE=/api/v1/kb`

`listKbs|createKb GET|POST {BASE}`; `getKb|updateKb|deleteKb GET|PATCH|DELETE {BASE}/{id}`; documents `list GET {BASE}/{id}/documents`, `uploadKbDocument` POST multipart `{BASE}/{id}/documents`, `reindex POST .../documents/{doc}/reindex`, `delete DELETE`; `getIngestJob` GET `{BASE}/jobs/{jobId}`; migrations `GET|POST {BASE}/{id}/embedding-migration[/{start,cutover,rollback,retire}]`; `retrieveTest` POST `{BASE}/{id}/retrieve`.

## services/memory.ts — `MEMORY_BASE=/api/v1/memory`

`listMemoryFacts` GET (raw fetch, cursor) `{BASE}?scope_type&...`; `createMemoryFact` POST; `correctMemoryFact` POST `{BASE}/{id}/correct`; `deleteMemoryFact` DELETE; `recallPreview` POST `{BASE}/recall-preview`.

## services/orgs.ts — `BASE=/api/v1/orgs`, `NOTIF=/api/v1/notifications`

Orgs `list|create GET|POST {BASE}`, `search GET {BASE}/search`, `get|update GET|PATCH {BASE}/{id}`; members `GET {BASE}/{id}/members`, `remove DELETE`, `suspend|resume POST`, `leave POST {BASE}/{id}/leave`, `assignSets PUT .../sets`; sets `CRUD {BASE}/{id}/sets[/{setId}[/clone]]`; invitations `POST {BASE}/{id}/invitations`, `list GET`, `cancel DELETE`, `resend POST .../resend`, `mine GET {BASE}/invitations/mine`, `accept|reject POST {BASE}/invitations/by-token/{t}/{accept,reject}`, preview/new-accept/new-reject variants; join requests `POST|GET {BASE}/{id}/requests`, `approve|reject POST .../{approve,reject}`; audit `GET {BASE}/{id}/audit?...` (+paged); notifications `GET {NOTIF}?limit`, `GET {NOTIF}/unread-count`, `POST {NOTIF}/{id}/read`, `POST {NOTIF}/read-all`; org keys `GET|POST {BASE}/{id}/keys`, `revoke DELETE`, `update PATCH`, `policy|ip-rules|model-permissions PUT`, `rotate POST`; providers `GET|POST {BASE}/{id}/providers[/register]`, `GET .../providers/{p}/models`, `PATCH|DELETE`, models `GET {BASE}/{id}/models`, `POST .../providers/{p}/models`, `PATCH|DELETE .../models/{m}`; budget `GET|PUT {BASE}/{id}/budget`; analytics `GET {BASE}/{id}/analytics/overview`; teams `CRUD {BASE}/{id}/teams[/{t}[/members|sets]]`; member analytics `GET {BASE}/{id}/members/{u}/analytics`.

## services/promptLogs.ts — `PROMPT_LOGS_BASE=/api/v1/prompt-logs`

Settings `GET|PUT {BASE}/settings`, key state `PUT {BASE}/settings/keys/{id}`, retention `GET {BASE}/retention`; logs `list GET {BASE}/logs?...` (raw fetch cursor), `get GET {BASE}/logs/{id}`, `delete DELETE`, `purge POST {BASE}/logs/purge`, `export GET {BASE}/logs/export` (blob); scores `GET|POST /api/v1/scores`, `DELETE /api/v1/scores/{id}`.

## services/prompts.ts — `PROMPTS_BASE=/api/v1/prompts`

`list|create GET|POST {BASE}`; `get|update|delete GET|PATCH|DELETE {BASE}/{id}`; versions `list|create GET|POST {BASE}/{id}/versions`, `publish POST .../versions/{n}/publish`; `renderPrompt|testPrompt POST .../{render,test}`; `comparePromptVersions GET .../compare?...`.

## services/providerCapabilities.ts — `EMBEDDING_MODELS_PATH=/api/v1/embedding-models`

`list|get|default GET {PATH}[/{id}|/default]`; `testEmbeddingModel POST {PATH}/{key}/test`.

## services/tools.ts — `TOOLS_BASE=/api/v1/tools`, `MCP_BASE=/api/v1/mcp-servers`

Tools `list|get|create|patch|delete`, `bindToolCredential POST {TOOLS}/{id}/credentials:bind`, `testInvokeTool POST {TOOLS}/{id}/test`, approvals `POST {TOOLS}/approvals/{id}/{approve,reject}`; MCP `list|get|create|patch|delete`, `discoverMcpServer POST {MCP}/{id}/discover`.

## services/traces.ts — `TRACES_BASE=/api/v1/traces`

`listTraces GET {BASE}?...` (raw fetch cursor); `getTrace GET {BASE}/{traceId}?scope=`.

## services/trust.ts (+ admin compliance) — legal/privacy/governance

`signupWithAge POST /auth/signup`; `confirmAge POST /auth/confirm-age`; legal `GET /api/v1/legal/documents?locale=en-IN`, `GET .../documents/{slug}`, `POST /api/v1/legal/acceptances`, `GET .../acceptances/me`, `GET .../reaccept-required`; privacy `GET|PUT /api/v1/privacy/consents`, `GET|PUT .../retention`, `GET|POST .../dsr`, `GET .../export`; governance `GET /api/v1/governance/provider-policies`, `GET /api/v1/subprocessors`; vuln `POST /api/v1/incidents/reports/vulnerability`; admin compliance `GET /api/admin/compliance/{queue}[/{id}]` (raw fetch cursor; PATCH via `patchComplianceCase`).

## Auth flows (frontend-observed)

- Storage: access token `localStorage:tollma_access_token` (`store/auth.ts:TOKEN_KEY`, `get/setStoredAccessToken`); chat key `localStorage:tollma-chat-key` (`chatKeyStore.ts`, partialize keyId only); session cookie `tollma_session=1` presence flag (`proxy.ts`, `hasSessionCookie`); wizard/provider drafts in local/session storage, wiped on logout except theme/accent/settings (`clearAuthAndCredentialCache`).
- Bootstrap: `Shell.tsx` presence-cookie → `GET /auth/me` → store; fail → `reset()` + `/login`. `AppShell` `ScopeSync` reconciles org contexts + `usePreferencesSync`.
- Refresh: any 401 (non-auth path) → single `POST /auth/refresh` (cookie) → store new token → retry once; refresh fail → `reset()`.
- Guards: `proxy.ts` cookie gate; `Shell` login redirect; deletion hard gate; admin 403 → `ForbiddenState` + SSE terminal.
- Google OAuth: `googleLoginUrl()` entry → `/auth/callback` → session.

## SSE/consumption (frontend-observed)

- Chat gateway: `fetch` ReadableStream (`postStream/consumeStream` in `api.ts`), callbacks `onMeta/onSnapshot/onDelta/onDone/onError/onConflict`; AbortSignal stop; `cancelGeneration` persists partial.
- Run events: `subscribeRunEvents(runId)` GET `{AGENT_RUNS}/{id}/events` (fetch stream).
- Admin health: `EventSource + withCredentials` to `/api/admin/health/stream`, 60-sample window, 1s→10s backoff, 403 probe terminal, unmount cleanup.

## SSR vs client boundaries (observed)

- Server components (no `"use client"`): only `app/c/[conversationId]/page.tsx` and `app/health/page.tsx` (latter does server-side `getLiveness()` via `BACKEND_URL`). Everything else is `"use client"` (337 files), including all 43 other `page.tsx`, `Shell`, `AppShell`, all providers of interactivity.
- `BACKEND_URL` is therefore exercised almost exclusively by `/health`; all interactive data flow uses `NEXT_PUBLIC_API_URL` in the browser. No `generateMetadata/dynamic/revalidate` exports observed on routes.

## Env wiring (observed)

- `NEXT_PUBLIC_API_URL` (browser base, default `http://localhost:8000`), `BACKEND_URL` (container/service base, default `http://backend:8000`) — `.env.example`, `api.ts:apiBase()`. Non-localhost rule: never synthesize `hostname:8000` from `window.location` (comment in `api.ts`).
- `FRONTEND_HOST/PORT`, `BACKEND_HOST/PORT`, `API_V1_PREFIX`, `CORS`, `SECRET_KEY` — backend/compose concern; frontend reads only the two `*_URL` vars (plus `theme/accent` localStorage keys and `tollma_session` cookie).
