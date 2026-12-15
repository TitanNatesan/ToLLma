# ToLLma — Manual QA Coverage Matrix

Feature → frontend route → backend capability → test IDs → status → evidence.
Status legend: PASS / FAIL / BLOCKED / NOT_IMPLEMENTED / NOT_APPLICABLE / NEEDS_INVESTIGATION.

| Feature | Frontend route | Backend capability | Test IDs | Status | Evidence |
|---|---|---|---|---|---|
| App shell, navigation, command palette, theme, notifications, workspace menu | `/` + all | static + session | A01–A10 | PASS | A-application/A01,A02,A03,A05,A06; B-authentication/B01 |
| Responsive layout | all | n/a | A13 | NEEDS_INVESTIGATION (tool) | automated e2e mobile specs |
| Not-found route | unknown path | n/a | A03 | PASS | A-application/A02-not-found-page.jpg |
| Login / logout / session / reload / back | `/login`, `/auth/*` | `/auth/login`, `/auth/logout`, `/auth/me`, `/auth/refresh` | B01–B02, B10–B11 | PASS | B-authentication/B01,B02,B10 |
| Signup + email verification + replay | `/signup`, `/verify` | `/auth/signup`, `/auth/verify` | B03–B04, B10 | PASS | B-authentication/B03,B04,B05 |
| Duplicate signup enumeration | `/signup` | `/auth/signup` | B08, T05 | FAIL (P3 DEF-QA-07) | — |
| Weak password validation | `/signup` | client + server | B09 | PASS | — |
| Forgot password flow | `/auth/forgot-password` | `/auth/forgot-password` | B06 | PASS | B-authentication/B06-forgot-password.jpg |
| Google OAuth | `/auth/callback` | `/auth/google/*` | B12 | BLOCKED_EXTERNAL_PROVIDER | — |
| Organizations CRUD/rename/validation/danger zone | `/settings#organizations`, `/organizations/[id]?section=settings` | `/api/v1/orgs`, `PATCH /{id}` | C01–C06 | PASS (C05 NOT_IMPLEMENTED by design; C02 FAIL P3) | C-organizations/C01–C05 |
| Workspace switching / org nav | sidebar + workspace menu | `/api/v1/orgs` | C06, F03 | PASS | A-application/A07 |
| Teams create/validate/manage/members/sets | `/organizations/[id]?section=teams` | `/api/v1/orgs/{id}/teams*` | D01–D06 | PASS | D-teams/D01–D07 |
| Permission sets (catalog, create, assign, effective) | `?section=sets` | `/api/v1/orgs/{id}/sets*` | F01–F03 | PASS | F-permissions/F01–F03 |
| Members invite/accept/suspend/reactivate/remove | `?section=members`, `?section=operations`, `/organizations/invites` | `/api/v1/orgs/{id}/members*`, `/invitations*` | E01–E06 | PASS | E-users/E01–E06 |
| Root protection | `?section=members` (API) | members leave/remove/suspend | E05 | PASS | — |
| Member/admin authorization (UI + API) | org pages | 404 oracle / 403 | F04, T02, T04 | PASS | F-permissions/F04 |
| Audit log list/filter/inspect/redaction | `?section=audit` | `/api/v1/orgs/{id}/audit` | R01–R03 | PASS | R-audit-logs/R01,R02 |
| Provider credentials (add/validate/discover/register/mask) | `/providers` | `/api/v1/providers/*` | G01–G05 | PASS (G03 FAIL P2 DEF-QA-02; G06 NEEDS_INVESTIGATION) | G-providers/G01–G03 |
| Model registration/pricing/capabilities | `/providers`, wizard | `/api/v1/models`, repository | H01–H03 | PASS | H-models/H01,H02 |
| API keys create/mask/details/revoke | `/api-keys` | `/api/v1/keys*` | I01–I04 | PASS | I-virtual-keys/I01–I04 |
| Public gateway non-streaming | API only (`:8101`) | Rust `/v1/chat/completions` | J01, J03–J07 | FAIL (P1 DEF-QA-01) | — |
| Public gateway streaming | API only (`:8101`) | Rust SSE | J02 | FAIL (P1 DEF-QA-01) | — |
| In-app chat + streaming | `/`, `/c/[id]` | platform `/api/v1/gateway/stream` | K01–K04, N01–N05 | PASS | N-conversations/N01–N03; K-streaming/K01–K03 |
| Stop generation / cancel | chat | `/api/v1/gateway/stream/{id}/cancel` | K03 | PASS | K-streaming/K02,K03 |
| Regenerate/branch | chat | `/api/v1/messages/*`, `/api/v1/conversations/{id}/branches` | N02–N03 | PASS | N-conversations/N02,N03 |
| Usage accounting consistency | `/analytics`, `/api-keys` detail | `/api/v1/analytics/*`, `/api/analytics/api-keys/*`, request-logs | L01–L02, M01–M02 | PASS | M-analytics/M01,M02 |
| Analytics filters/export | `/analytics` | `/api/v1/analytics/export` | M01–M03 | PASS (M03 P4 observation) | M-analytics/M01 |
| Budgets enforcement | org budget card; key policy | budgets pools/holds + internal seams | L03–L04 | NEEDS_INVESTIGATION / BLOCKED | — |
| Knowledge bases CRUD/upload/ingest/retrieval | `/knowledge`, `/knowledge/[id]` | `/api/v1/kb/*`, embd/TEI/Qdrant | O01–O05 | FAIL partial (P3 DEF-QA-04, DEF-QA-05) + PASS retrieval | O-knowledge-bases/O01–O04 |
| Agents create/version/publish/test-invoke | `/agents`, `/agents/[id]` | `/api/v1/agents*`, `/api/v1/agent-runs*` | P01–P04 | FAIL (P2 DEF-QA-03 test invoke; P3 DEF-QA-09 edge route) | P-agents-tools/P01–P03 |
| Tools / MCP / secrets registry | `/tools` | `/api/v1/tools`, `/mcp-servers`, `/secrets` | P05 | NEEDS_INVESTIGATION (UI renders) | — |
| Guardrails templates/policies/enable/enforce/triggers | `/guardrails` | `/api/v1/guardrails/*`, `/internal/v1/guardrail-eval` | Q01–Q05 | PASS | Q-guardrails/Q01–Q05 |
| Platform admin console | `/admin` | `/api/admin/*`, `/api/analytics/platform*`, compliance | R04, T02 | PASS (admin 200 / non-admin 403/UI denied) | T-security/T01,T02 |
| Background jobs (KB ingest) | KB detail | `kb_ingest_jobs` | S01 | PASS | O-knowledge-bases/O03 |
| Worker restart recovery | — | — | S02 | BLOCKED (safety) | — |
| Tenant isolation (conversations/providers/keys/agents/KB/org/analytics) | all | ownership checks | T02, F04 | PASS | — |
| Secret masking (keys, credentials, audit) | keys/providers/audit | masking/redaction | T03 | PASS | I-virtual-keys/I03,I04; R-audit-logs/R02 |
| Error handling / console noise | conversations | `/active-generation` | U04 | FAIL (P3 DEF-QA-08) | — |
| Refresh persistence | chat, settings, keys, org | all | A12, U01 | PASS | — |
| Double-submit / network outage | chat | idempotency / error states | U02–U03 | NEEDS_INVESTIGATION / BLOCKED | — |
| Prompt logs | `/prompt-logs` | `/api/v1/prompt-logs/*` | — | NOT_APPLICABLE (disabled by default in env) | — |
| Legal/trust pages | `/legal`, `/trust/*` | `/api/v1/legal`, `/api/v1/subprocessors`, intake | — | Covered by automated E2E (manual smoke: links in footer only) | — |
| Shares / exports / search / evals / prompts / memory / traces | routes render (A02) | APIs exist | — | NOT_EXERCISED manually (automated E2E covers) | — |
| Internal seams (`/internal/v1/*`) | none | service auth | — | NOT_APPLICABLE (not user-facing; covered by backend/Rust suites) | — |
