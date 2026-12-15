# ToLLma — Updated Manual QA Coverage Matrix (Post-Remediation)

Baseline matrix: `MANUAL_QA_COVERAGE_MATRIX.md` (preserved). Rows unchanged from baseline are marked "unchanged"; rows affected by remediation carry the re-test result and `evidence/retest/*` references.
Status legend: PASS / FAIL / BLOCKED / NOT_IMPLEMENTED / NOT_APPLICABLE / NEEDS_INVESTIGATION.

| Feature | Frontend route | Backend capability | Test IDs | Status | Evidence |
|---|---|---|---|---|---|
| App shell, navigation, command palette, theme, notifications, workspace menu | `/` + all | static + session | A01–A10 | PASS (unchanged; workspace menu now carries slug regression test) | A-application/A01,A02,A03,A05,A06; `workspaceMenuSlug.test.ts` |
| Responsive layout | all | n/a | A13 | NEEDS_INVESTIGATION (tool; no viewport emulation in browser MCP) | automated e2e mobile specs |
| Not-found route | unknown path | n/a | A03 | PASS (unchanged) | A-application/A02-not-found-page.jpg |
| Login / logout / session / reload / back | `/login`, `/auth/*` | `/auth/login`, `/auth/logout`, `/auth/me`, `/auth/refresh` | B01–B02, B10–B11 | PASS (unchanged) | B-authentication/B01,B02,B10 |
| Signup + email verification + replay | `/signup`, `/verify` | `/auth/signup`, `/auth/verify` | B03–B04, B10 | PASS (non-prod debug-token path preserved) | B-authentication/B03,B04,B05; `test_signup_enumeration_fix.py` |
| Duplicate signup enumeration | `/signup` | `/auth/signup` | B08, T05 | **PASS (DEF-QA-07 resolved)** — generic 200, no cookies; UI generic message → `/login` | `retest/R01-signup-generic-duplicate.jpg` |
| Weak password validation | `/signup` | client + server | B09 | PASS (unchanged) | — |
| Forgot password flow | `/auth/forgot-password` | `/auth/forgot-password` | B06 | PASS (unchanged) | B-authentication/B06-forgot-password.jpg |
| Google OAuth | `/auth/callback` | `/auth/google/*` | B12 | BLOCKED_EXTERNAL_PROVIDER (unchanged) | — |
| Organizations CRUD/rename/validation/danger zone | `/settings#organizations`, `/organizations/[id]?section=settings` | `/api/v1/orgs`, `PATCH /{id}` | C01–C06 | **PASS (C02 duplicate-name ambiguity resolved via slug surfacing; danger zone NOT_IMPLEMENTED by design)** | C-organizations/C01–C05; `retest/R09-workspace-switcher-org-slugs.jpg` |
| Workspace switching / org nav | sidebar + workspace menu | `/api/v1/orgs` | C06, F03 | **PASS** — duplicate-name orgs distinguished by unique slug; stale org sidebar fixed | `retest/R09-workspace-switcher-org-slugs.jpg`, `retest/R07-org-not-found-personal-sidebar.jpg` |
| Teams create/validate/manage/members/sets | `/organizations/[id]?section=teams` | `/api/v1/orgs/{id}/teams*` | D01–D06 | PASS (unchanged) | D-teams/D01–D07 |
| Permission sets (catalog, create, assign, effective) | `?section=sets` | `/api/v1/orgs/{id}/sets*` | F01–F03 | PASS (unchanged) | F-permissions/F01–F03 |
| Members invite/accept/suspend/reactivate/remove | `?section=members`, `?section=operations`, `/organizations/invites` | `/api/v1/orgs/{id}/members*`, `/invitations*` | E01–E06 | PASS (unchanged) | E-users/E01–E06 |
| Root protection | `?section=members` (API) | members leave/remove/suspend | E05 | PASS (unchanged) | — |
| Member/admin authorization (UI + API) | org pages | 404 oracle / 403 | F04, T02, T04 | PASS (unchanged) | F-permissions/F04 |
| Audit log list/filter/inspect/redaction | `?section=audit` | `/api/v1/orgs/{id}/audit` | R01–R03 | PASS (unchanged) | R-audit-logs/R01,R02 |
| Provider credentials (add/validate/discover/register/mask) | `/providers` | `/api/v1/providers/*` | G01–G05 | **PASS (DEF-QA-02 resolved)** — Next click during toast advances to step 3 and registration succeeds | `retest/R02-wizard-step3-after-next-during-toast.jpg`, `retest/R03-provider-registered.jpg`; `wizardToastOverlap.test.ts` |
| Model registration/pricing/capabilities | `/providers`, wizard | `/api/v1/models`, repository | H01–H03 | PASS (unchanged) | H-models/H01,H02 |
| API keys create/mask/details/revoke | `/api-keys` | `/api/v1/keys*` | I01–I04 | PASS (unchanged); policy edit cache lag ≤30 s noted | I-virtual-keys/I01–I04 |
| Public gateway non-streaming | API only (`:8101`) | Rust `/v1/chat/completions` | J01, J03–J07 | **PASS (DEF-QA-01 resolved)** — 200 completion + usage; 401/404/422 unchanged | `RETEST_RESULTS.md` §1 |
| Public gateway streaming | API only (`:8101`) | Rust SSE | J02 | **PASS (DEF-QA-01 resolved)** — 200 SSE chunks + usage + `[DONE]` | `RETEST_RESULTS.md` §1 |
| In-app chat + streaming | `/`, `/c/[id]` | platform `/api/v1/gateway/stream` | K01–K04, N01–N05 | PASS (unchanged) | N-conversations/N01–N03; K-streaming/K01–K03 |
| Stop generation / cancel | chat | `/api/v1/gateway/stream/{id}/cancel` | K03 | PASS (unchanged) | K-streaming/K02,K03 |
| Regenerate/branch | chat | `/api/v1/messages/*`, `/api/v1/conversations/{id}/branches` | N02–N03 | PASS (unchanged) | N-conversations/N02,N03 |
| Usage accounting consistency | `/analytics`, `/api-keys` detail | `/api/v1/analytics/*`, `/api/analytics/api-keys/*`, request-logs | L01–L02, M01–M02 | PASS (unchanged); public-edge settlement now verified (80 µ = 8×2.5 + 6×10) | M-analytics/M01,M02; `RETEST_RESULTS.md` §1 |
| Analytics filters/export | `/analytics` | `/api/v1/analytics/export` | M01–M03 | **PASS (DEF-QA-11 resolved)** — header range labeled in UTC, matching export boundaries | `retest/R08-analytics-utc-range-label.jpg`; `analyticsUtcRange.test.ts` |
| Budgets enforcement | org budget card; key policy | budgets pools/holds + internal seams | L03–L04 | **PASS (public-edge enforcement verified)** — over-cap/exact-cap/after-settle deny 403; concurrent reservation semantics documented | `RETEST_RESULTS.md` §1; Rust limits tests 295 run |
| Knowledge bases CRUD/upload/ingest/retrieval | `/knowledge`, `/knowledge/[id]` | `/api/v1/kb/*`, embd/TEI/Qdrant | O01–O05 | **PASS (DEF-QA-04, DEF-QA-05 resolved)** — short `.txt` Ready v1; embedding picker defaults to platform model | `retest/R05-kb-short-txt-ready.jpg`, `retest/R06-kb-dialog-embedding-picker.jpg`; `test_kb_text_ingest_fix.py`, `kbCreateEmbeddingModel.test.ts` |
| Agents create/version/publish/test-invoke | `/agents`, `/agents/[id]` | `/api/v1/agents*`, `/api/v1/agent-runs*` | P01–P04 | **PASS (DEF-QA-03 resolved; DEF-QA-09 documented)** — session test-invoke run succeeded 14 tokens; platform public invoke unchanged | `retest/R04-agent-test-invoke-succeeded.jpg`; `test_agent_test_invoke_fix.py`; `API_CONTRACTS.md` §1 |
| Tools / MCP / secrets registry | `/tools` | `/api/v1/tools`, `/mcp-servers`, `/secrets` | P05 | NEEDS_INVESTIGATION (UI renders; unchanged) | — |
| Guardrails templates/policies/enable/enforce/triggers | `/guardrails` | `/api/v1/guardrails/*`, `/internal/v1/guardrail-eval` | Q01–Q05 | PASS (unchanged) | Q-guardrails/Q01–Q05 |
| Platform admin console | `/admin` | `/api/admin/*`, `/api/analytics/platform*`, compliance | R04, T02 | PASS (unchanged) | T-security/T01,T02 |
| Background jobs (KB ingest) | KB detail | `kb_ingest_jobs` | S01 | PASS (unchanged; short-text ingest job now succeeds) | `retest/R05-kb-short-txt-ready.jpg` |
| Worker restart recovery | — | — | S02 | BLOCKED (safety; unchanged) | — |
| Tenant isolation (conversations/providers/keys/agents/KB/org/analytics) | all | ownership checks | T02, F04 | PASS (unchanged) | — |
| Secret masking (keys, credentials, audit) | keys/providers/audit | masking/redaction | T03 | PASS (unchanged) | I-virtual-keys/I03,I04; R-audit-logs/R02 |
| Error handling / console noise | conversations | `/active-generation` | U04 | **PASS (DEF-QA-08 resolved)** — 200 `null`; conversation page console 0 errors | `test_active_generation_null_fix.py`; console capture in `RETEST_RESULTS.md` |
| Workers credential dispatch (internal) | n/a | provider-runtime → broker/local credential providers | new | **PASS** — router default, prefix dispatch, fail-closed errors | `tests/runtime_contract/test_credential_dispatch.py` (76 passed) |
| Refresh persistence | chat, settings, keys, org | all | A12, U01 | PASS (unchanged) | — |
| Double-submit / network outage | chat | idempotency / error states | U02–U03 | NEEDS_INVESTIGATION / BLOCKED (unchanged) | — |
| Prompt logs | `/prompt-logs` | `/api/v1/prompt-logs/*` | — | NOT_APPLICABLE (disabled by default in env; unchanged) | — |
| Legal/trust pages | `/legal`, `/trust/*` | `/api/v1/legal`, `/api/v1/subprocessors`, intake | — | Covered by automated E2E (unchanged) | — |
| Shares / exports / search / evals / prompts / memory / traces | routes render (A02) | APIs exist | — | NOT_EXERCISED manually (automated E2E covers; unchanged) | — |
| Internal seams (`/internal/v1/*`) | none | service auth | — | NOT_APPLICABLE (not user-facing; covered by backend/Rust suites) | — |

## Remediation coverage summary

All 11 baseline defects (1 P1, 2 P2, 6 P3, 2 P4) have a named regression test or docs change and a live re-test where user-visible (see `RETEST_RESULTS.md`). Baseline coverage gaps that were environment- or tool-blocked (Google OAuth, SMTP, live providers, worker restart recovery, double-submit/outage, responsive viewport) remain unchanged and are listed as limitations in `REMEDIATION_REPORT.md` §5.
