# ToLLma — Manual QA Execution Log

Environment: local compose stack + host `next dev` :3000; commit `b61d39a` (rust-dev); date 2026-12-14/15 UTC.
Browser MCP: internal `browser` MCP (tabs.open/navigate/snapshot/click/fill/screenshot/console/network).

| ID | Suite | Action | Expected | Observed | Status | Evidence |
|---|---|---|---|---|---|---|
| A01 | A | Open /login | Login page renders | Rendered; heading "Welcome back", email/password, Google, legal links | PASS | B-authentication/B01-login-page.jpg |
| A02 | A | Sidebar nav sweep across 13 routes (/, /providers, /api-keys, /guardrails, /prompts, /agents, /tools, /knowledge, /memory, /evals, /traces, /prompt-logs, /analytics, /docs, /settings, /health) | Each page renders with content, no console errors | All rendered with headings/empty states; 0 console errors | PASS | A-application/A03-providers-empty.jpg |
| A03 | A | Unknown route /this-page-does-not-exist | Proper not-found page | "Page not found" with Go to Dashboard / Go to Login; one expected 404 resource | PASS | A-application/A02-not-found-page.jpg |
| A04 | A | /admin as non-admin | Access denied UI | "Platform administrator access required", controls disabled | PASS | T-security/T01-admin-access-denied.jpg |
| A05 | A | /health | Frontend + backend health shown | "Frontend health: Next.js app ok / Backend (server-side) ok" | PASS | — |
| B01 | B | Empty login submit | Validation feedback, no request | Native required validation, focus moved to Email; no network POST observed | PASS (minor UX note: relies on native validation) | — |
| B02 | B | Invalid credentials login | Generic error, no enumeration | "Invalid email or password." shown; 401; no email existence leak in message | PASS | B-authentication/B02-invalid-login.jpg |
| B03 | B | Sign up new QA user via UI (qa-manual-1797273125582@tollma.ai) | Account created; verification required | POST /auth/signup 200; redirected to /login (verification required); button "Creating account…" during submit | PASS | B-authentication/B03-signup-page.jpg, B04-signup-submitting.jpg |
| B04 | B | Verify email via /verify?token=… (token minted with documented scripts/mint_verify.py) | Verification success state | "Email verified — your account is active." | PASS | B-authentication/B05-verify-ok.jpg |
| B05 | B | Login as verified QA user | Land in workspace | Redirected to /; sidebar personal nav, workspace menu shows QA user; empty chat state "Start a conversation" | PASS | A-application/A01-dashboard-landing.jpg |
| A06 | A | Command palette Ctrl+K | Opens dialog with workspace actions + Go-To options | Dialog "Command palette" with New chat / Search conversations / Manage providers / Add provider / Theme / Chat; Esc closes | PASS | A-application/A05-command-palette.jpg |
| A07 | A | Collapse/expand sidebar | Collapse hides sidebar, Expand restores | Collapsed → "Expand sidebar" visible; expanded back | PASS | — |
| A08 | A | Light/dark theme toggle | Toggles and persists | Switched to light mode; button flips to "Switch to dark mode"; toggled back | PASS | A-application/A06-light-mode.jpg |
| A09 | A | Notifications panel | Opens, empty state meaningful | /notifications shows "No personal notifications", "You're all caught up" | PASS | — |
| A10 | A | Workspace menu | Lists Personal + New organization | Menu shows identity, Personal (Private to you), New organization | PASS | — |
| A11 | A | Browser back/forward | History navigation works | /providers → /api-keys → back=/providers → forward=/api-keys | PASS | — |
| A12 | A | Reload on protected route while authenticated | Stays logged in, same route | /api-keys reload → still /api-keys, logged in | PASS | — |
| A13 | A | Responsive viewports (390/768/1440) | Usable layouts | NOT TESTED via browser MCP (no viewport emulation); covered by automated e2e mobile-width specs (evals, embedding-service, trust hub) — see coverage matrix | NEEDS_INVESTIGATION (tool limitation) | — |
| B06 | B | Forgot password submit | Generic non-enumerating success | "If an account exists for this email, a password reset link has been sent." (200) | PASS | B-authentication/B06-forgot-password.jpg |
| B07 | B | Wrong password for EXISTING account | Same generic error as unknown | "Invalid email or password." (identical to unknown-user message) | PASS | — |
| B08 | B | Duplicate signup email | Error shown | "email already registered" + toast "Email Already Registered" | PASS (enumeration at signup noted as P3) | — |
| B09 | B | Weak password (3 chars) | Client validation blocks | Native validation: "Please lengthen this text to 8 characters or more" | PASS | — |
| B10 | B | Verify link replay | Idempotent | Re-visiting verify link again → "Email verified — your account is active." | PASS | — |
| B11 | B | Logout + protected route access | Redirect to /login; no protected content | Logout → /login; /api-keys → /login; browser back after logout → /login only | PASS | — |
| B12 | B | Google OAuth login | N/A (no external credentials in env; backend returns 422 "google login is not configured") | Not executed | BLOCKED_EXTERNAL_PROVIDER | — |
| C01 | C | Create organization via Settings → Organizations → New organization | Org created, root role | Dialog fields; create → card QA_MANUAL_ORG_1797273624652 root; toast "Organization Created — You Are The Root." | PASS | C-organizations/C01-create-org-dialog.jpg, C02-org-created.jpg |
| C02 | C | Duplicate organization name | Validation or defined behavior | Second org with identical name was accepted (unique slug suffix -d781ee); no duplicate-name validation (two cards visible) | FAIL (P3 validation gap) | — (observed; duplicate org left in QA data) |
| C03 | C | Empty organization name save | Blocked | Blank name → "Save profile" stays disabled | PASS | — |
| C04 | C | Rename organization + persistence | Rename saved and persists | Name → QA_MANUAL_ORG_1797273624652_RENAMED; toast; reload → persisted | PASS | C-organizations/C03-org-settings.jpg, C04-org-renamed.jpg |
| C05 | C | Organization danger zone | Documented availability | Transfer Root / Suspend / Delete all disabled with "not implemented by the backend yet" | NOT_IMPLEMENTED (explicit) | C-organizations/C05-danger-zone-unavailable.jpg |
| C06 | C | Switch workspace to org | Org nav replaces personal nav | Workspace menu switch → sidebar org sections; org context chip on pages | PASS | — |
| D01 | D | Teams empty state | Meaningful empty | "No teams" + Create team CTA | PASS | D-teams/D01-teams-empty.jpg |
| D02 | D | Create team (wizard name/description → review → create) | Team created | QA_MANUAL_TEAM_1797273789244 created; toast; 1 team row | PASS | D-teams/D02-new-team-dialog.jpg, D03-team-created.jpg |
| D03 | D | Duplicate team name | Error shown | "team name already exists" inside dialog; not created | PASS | D-teams/D04-duplicate-team-error.jpg |
| D04 | D | Team manage drawer: add member | Member added | Second QA user added via combobox → Members (2); toast "Member Added To Team." | PASS | D-teams/D06-team-members-added.jpg |
| D05 | D | Assign system permission set to team | Rejected by design (clone instead) | Toast "System Permission Sets Cannot Be Assigned To Teams; Clone Them Instead" | PASS | D-teams/D05-system-set-rejected.jpg |
| D06 | D | Remove org root from team | Root protected | Dialog error "cannot remove the root from a team; transfer root first"; membership kept | PASS | D-teams/D07-root-remove-blocked.jpg |
| E01 | E | Invite new user via Members → Invite user (review → send) | Invitation pending | Invitation row pending qa-manual-second-…; Resend/Revoke available | PASS | E-users/E01-invite-dialog.jpg, E02-invitation-pending.jpg |
| E02 | E | Invitee accepts via /organizations/invites?token=… UI | Membership active | Landing shows org + pending; Accept → member joins; overview visible as plain member | PASS | E-users/E03-member-joined-overview.jpg |
| E03 | E | Suspend member (owner) | Status suspended; access revoked | List shows suspended; toast; member login: GET org 404, org list empty, UI "Organization not found" | PASS | E-users/E05-suspended-org-denied.jpg |
| E04 | E | Reactivate member | Restored | "Reactivate member" → status active; toast "Reactivated." | PASS | — |
| E05 | E | Root protections (API) | 409 for root mutations | suspend root 409 "cannot suspend the root"; remove root 409; leave root 409 | PASS | — |
| E06 | E | Remove member | Member removed | Confirm dialog → "Member Removed."; list 1 member; API confirms only root | PASS | E-users/E06-member-removed.jpg |
| E07 | E | Invalid/duplicate invite email | Validation | Not separately exercised (wizard review shows recipient); duplicate pending invite not tested | NEEDS_INVESTIGATION | — |
| F01 | F | Permission catalog + create custom set | Set created with selected grants | QA_MANUAL_SET_1797274227572 created (custom, 2 perms: Members.Read, Analytics.ViewUsage); listed with system sets | PASS | F-permissions/F01-permission-sets.jpg |
| F02 | F | Assign custom set to team + save | Effective permissions updated | "Team Permission Sets Updated."; Effective permissions shows QA_MANUAL_SET… (Analytics.ViewUsage, Members.Read); API codes match; member_count 2 | PASS | F-permissions/F02-team-effective-permissions.jpg |
| F03 | F | Member UI after grant | Members + Analytics visible; Teams still forbidden | Members list visible (2 members); Analytics page 200 ("No usage yet", budgets note "You need budget-read permission"); Teams → "You need team-view permission…" | PASS | F-permissions/F03-member-members-visible-after-grant.jpg |
| F04 | F | Server-side authz for plain member (API as member) | All admin ops rejected | GET org 200; listMembers/patchOrg/createInvite/auditList/createTeam/budgetGet/budgetPatch/createSet → 404 "organization not found" (404 oracle) | PASS | F-permissions/F04-member-forbidden-members.jpg |
| R01 | R | Org audit log after lifecycle | Events recorded with actor/action/resource | 11 events: org.created, org.updated, team.created, member.invited, member.accepted, team.member_added ×2, set.created, team.sets_assigned, member.suspended, member.resumed | PASS | R-audit-logs/R01-audit-log.jpg |
| R02 | R | Audit filter by action | Filters to matching | action=member.suspended → 1 row | PASS | — |
| R03 | R | Audit event inspect + redaction | Details shown, sensitive values masked | Drawer shows actor/time/outcome/event id/user_id + "Sensitive values (••••••) are never displayed." | PASS | R-audit-logs/R02-audit-inspect-redaction.jpg |
| G01 | G | Provider wizard step 1: choose Custom / OpenAI-Compatible | Platform selectable | 5 platform cards (OpenAI, Anthropic, Gemini, Bedrock, Custom; Vertex absent by design) | PASS | G-providers/G01-wizard-step2-credentials.jpg |
| G02 | G | Step 2: base URL http://host.docker.internal:4899 (mock), credentials empty | Validate succeeds | "Validation successful — 2 models discovered (17ms) credentials valid"; toast "Credentials Valid — 2 Models Found" | PASS | G-providers/G02-validation-success.jpg |
| G03 | G | Click Next right after validation | Advance to Models step | First click dismissed the modal (toast overlaps footer button) — reproduced twice; DOM click advanced to step 3 | FAIL (P2 DEF-QA-02) | G-providers/G02-validation-success.jpg |
| G04 | G | Step 3→4 review→register 2 models | Provider + models registered | QA_MANUAL_PROVIDER_1797274602697 registered with 2 models; toast; 2 registered rows | PASS | H-models/H01-wizard-step3-discovered-models.jpg, H02-wizard-step4-review.jpg |
| G05 | G | Provider detail credential masking | No secret exposure | Shows base_url only; no api key rendered; no dots/values in inputs | PASS | G-providers/G03-provider-detail-masked.jpg |
| G06 | G | Invalid credential handling | Reported accurately | Not exercised with a failing upstream (mock always succeeds) | NEEDS_INVESTIGATION | — |
| H01 | H | Model discovery + selection + registration in wizard | mock-disc-a/b discovered, selectable, priced $0/1M | 2 of 2 selected; pricing/caps shown; registered on provider | PASS | H-models/H01-wizard-step3-discovered-models.jpg, H02-wizard-step4-review.jpg |
| H02 | H | Manual model creation (slow mock) via API, then UI list | Visible in selector + registered list | Slow Mock created (201); appears in model selector and provider registered list; enable switch On | PASS | — |
| H03 | H | Pricing display consistency | Matches configured values | $0/1M in; $0/1M out for mock models; usage cost $0 consistent | PASS | — |
| I01 | I | Create API key (name, defaults) | Created, raw shown once | "API key created … Shown only once"; raw tma_sk_live_e096… displayed once; "I have copied this key" gate on Done | PASS | I-virtual-keys/I01-create-key-dialog.jpg, I02-raw-key-shown-once.jpg |
| I02 | I | After Done: list + details masking | Raw never shown again | List shows prefix tma_sk_live_e096…; raw absent from page; details show prefix/status/permissions only | PASS | I-virtual-keys/I03-key-list-masked.jpg, I04-key-details-drawer.jpg |
| I03 | I | Key model permissions/limits/network UI | Configurable | Dialog exposes expiry, budget + reset, RPM/RPH/TPM/TPD, spend limits, IP allow/deny, per-model checkboxes, logging override, guardrails | PASS (UI present; not all applied) | I-virtual-keys/I01-create-key-dialog.jpg |
| I04 | I | Revoke key (API DELETE) | Key unusable immediately | 204; soft-deleted; Rust edge /v1/models + /v1/me → 401 invalid API key | PASS | — |
| J01 | J | Rust edge POST /v1/chat/completions (non-stream, valid key, mock-disc-a) | 200 completion + usage | **503 DATABASE_ERROR "spend ledger unreachable"** (SPEND_SNAPSHOT_URL unset → Valkey fallback miss) | FAIL (P1 DEF-QA-01) | — |
| J02 | J | Rust edge streaming request (stream:true) | SSE response | 503 same spend-ledger error | FAIL (P1 DEF-QA-01) | — |
| J03 | J | Rust edge no auth | 401 | 401 UNAUTHENTICATED | PASS | — |
| J04 | J | Rust edge invalid key | 401 | 401 "invalid API key" | PASS | — |
| J05 | J | Rust edge unknown model | 404 | 404 "model not found: no-such-model" | PASS | — |
| J06 | J | Rust edge invalid JSON / missing messages / empty messages | 422 validation | 422 VALIDATION_ERROR ("JSON decode error"; "messages must be a non-empty list") | PASS | — |
| J07 | J | Rust edge /v1/models + /v1/me (valid key) | List + key info | 200: 2 models with provider prefix; /v1/me name/prefix/enabled/models/spend 0/budget null | PASS | — |
| J08 | J | Python fallback :8103 /v1/chat/completions | Media-only by design | 404 Not Found (chat lives on Rust edge after B1 retirement) | NOT_APPLICABLE (by design) | — |
| K01 | K | In-app streaming chat (mock-disc-a via platform) | Streaming response rendered | Incremental render; "Hello from **mock** `code`"; 14 tok, $0, 126ms; URL /c/<id> | PASS | N-conversations/N01-chat-streamed-response.jpg |
| K02 | K | Streaming mid-generation view (Slow Mock) | Chunks stream; Stop available | slow-word-1..9 visible mid-stream; "Stop Generating" button; "Generating response…" | PASS | K-streaming/K01-streaming-mid-generation.jpg |
| K03 | K | Stop mid-stream | Cancelled, partial kept | "Stopped — partial response kept"; status cancelled; partial 84 chars; stream halted | PASS | K-streaming/K02-stop-cancelled-partial.jpg, K03-stopped-banner.jpg |
| K04 | K | Tooltip/label check on Stop button | Accessible | Stop button testid stop-button, aria-label "Stop generating" | PASS | — |
| L01 | L | Usage totals in analytics vs request logs | Reconciled | 4 requests / 147 tokens (108 in + 39 out) personal analytics == sum of request-log rows; slow cancelled recorded 84 in/21 out | PASS | M-analytics/M01-analytics-overview.jpg |
| L02 | L | Per-key analytics after chat | Key-scoped usage | Key details: Enabled, last used, requests 4, tokens 147, success 75%, error 0%, p95 3.08s | PASS | M-analytics/M02-key-analytics.jpg |
| L03 | L | Org budget UI | Readable/configurable | Section renders "BUDGET SUMMARY $0"; budget editing not exercised (requires org traffic) | NEEDS_INVESTIGATION | — |
| L04 | L | Budget enforcement / exhaustion | Reject over-cap requests | Not exercised end-to-end (requires public edge traffic which is blocked by DEF-QA-01; in-app budget pools use key policy) | BLOCKED (by DEF-QA-01) | — |
| M01 | M | /analytics overview | Widgets, insights, totals | Renders KPIs (requests 4, tokens 147, active models 2, avg 1.20s, streaming sessions 4), insights, conversation list | PASS | M-analytics/M01-analytics-overview.jpg |
| M02 | M | Analytics API summary/timeseries/models/request-logs | 200 | All 200; summary consistent with UI | PASS | — |
| M03 | M | Export analytics CSV | File download | `tollma-summary-20261130.csv` (652B) downloaded; toast "Exported Summary As CSV" (filename date is UTC range start) | PASS (P4 observation) | — |
| N01 | N | First chat from draft route | Navigates to /c/<id>; persists | /c/45a28baf…; message persisted; reload still shows both messages | PASS | N-conversations/N01-chat-streamed-response.jpg |
| N02 | N | Regenerate assistant response | New response version | Response 2 of 2 pager; header tokens 28; both versions stored (msgs 3) | PASS | N-conversations/N02-regenerate-version-2.jpg |
| N03 | N | Branch from message | Fork conversation | New conversation c91937c0… "(branch)" with branch chip + "Branch Created" toast; copies up to cutoff (1 user msg when branching from user) | PASS | N-conversations/N03-branch-created.jpg |
| N04 | N | Long/multiline/special chars message | Preserved | Multiline + backticks + <tag> & symbols + emoji preserved in UI and API | PASS | K-streaming/K02-stop-cancelled-partial.jpg |
| N05 | N | Settings model/provider switch between chats | New conversation uses new model | Earlier E2E covers; manual: selector lists models grouped by key with per-key scope | PASS (selector) | — |
| O01 | O | KB creation dialog | Requires embedding model UUID | Dialog asks Name + Embedding model ID; registry empty → cannot select; must create platform embedding row via admin API | FAIL (P3 DEF-QA-10 workflow gap) | O-knowledge-bases/O01-new-kb-dialog.jpg |
| O02 | O | Upload 180-byte .txt document | Indexed/ready | 202 queued → Failed v1: "no page images and no sufficient native text" (MIN_NATIVE_CHARS=200 routed to OCR) | FAIL (P3 DEF-QA-04) | O-knowledge-bases/O02-kb-document-failed-short.jpg |
| O03 | O | Upload >200-char .txt document | Indexed/ready | Ready v1; document listed with Ready badge | PASS | O-knowledge-bases/O03-kb-ready-and-failed.jpg |
| O04 | O | Retrieval test query for secret phrase | Hit returned | 1 citation · 165 ms · baai-bge-small-en-v1.5; chunk #0 score 0.830 contains blue-otter-42 | PASS | O-knowledge-bases/O04-kb-retrieval-hit.jpg |
| O05 | O | Delete KB/document | Removes | Not executed (QA KB kept as evidence fixture; delete button visible) | NEEDS_INVESTIGATION | — |
| P01 | P | Create agent + draft version (instructions, model config) | Version drafted | QA_MANUAL_AGENT_1797274602697 created; v1 draft with instructions/model mock-disc-a | PASS | P-agents-tools/P01-new-agent-version-dialog.jpg, P02-agent-version-drafted.jpg |
| P02 | P | Publish v1 | Confirmation then published | "Publish version 1?" dialog → v1 published·current, header "v1 active" | PASS | P-agents-tools/P02-agent-version-drafted.jpg |
| P03 | P | Test invoke from agent UI | Run executes/succeeds | Inline error "model_call seam is required (gateway or test fake)"; run e9c8e3cc stuck queued | FAIL (P2 DEF-QA-03) | P-agents-tools/P03-agent-test-invoke-seam-error.jpg |
| P04 | P | Public agent invoke via API key | 202 + run succeeded | POST platform :8000 /v1/agents/{id}/invoke → 202, status succeeded; Rust edge :8101 → 404 (platform-only route) | PASS (platform) / DEF-QA-09 P3 | — |
| P05 | P | Tools/MCP registry | CRUD/test | Page renders registry + MCP servers + secrets; creation/test not exercised | NEEDS_INVESTIGATION | — |
| Q01 | Q | Guardrail templates gallery | Templates listed | 8 templates (Content Safety, Prompt Injection, Secret Leakage, PII, Unsafe Output, Structured Validation, Tool Safety, Org Boundary) | PASS | Q-guardrails/Q01-guardrail-templates.jpg |
| Q02 | Q | Create policy from Prompt Injection Guard template | Created disabled by default | Created via toast; Policies row HIGH/block/pre/laya/Global, status Off | PASS | Q-guardrails/Q02-policy-created-off.jpg |
| Q03 | Q | Enable policy | Enabled | Switch toggles; "On"; toast `"Prompt Injection Guard" Enabled.` | PASS | Q-guardrails/Q03-policy-enabled.jpg |
| Q04 | Q | Chat with benign injection prompt | Blocked pre-provider | POST /api/v1/gateway/stream → 403; UI "Blocked: guardrail_blocked: Prompt Injection Guard: prompt_injection" with Show full reason | PASS | Q-guardrails/Q04-chat-blocked-by-guardrail.jpg |
| Q05 | Q | Trigger history | Recorded | Triggers tab lists Prompt Injection Guard / prompt_injection / HIGH / blocked / timestamp | PASS | Q-guardrails/Q05-trigger-history.jpg |
| R04 | R | Platform admin console (promoted QA owner) | 13 telemetry sections + compliance | Overview KPIs (265 requests, 209 active users, 3.8k tokens, $0.017 spend, 3.5% error), 13 nav sections + 6 compliance sections | PASS | T-security/T02-admin-console-authorized.jpg |
| S01 | S | Background job execution (KB ingest) | Job lifecycle visible | Document upload created ingest job (stage failed/ready per doc); failed visible with error; ready → searchable | PASS | O-knowledge-bases/O03-kb-ready-and-failed.jpg |
| S02 | S | Worker restart recovery | — | Not tested (shared services not restarted) | BLOCKED (safety) | — |
| T01 | T | Unauthenticated access | Redirect | Login redirect for /api-keys; API without auth 401 | PASS | — |
| T02 | T | Cross-tenant probes as second QA user | 404/403, no oracle | conv GET/DELETE/messages, branch, provider GET/DELETE, key/key analytics/export/insights, agent GET/runs, kb GET/docs, org GET → all 404; admin/dashboard/users, platform analytics, security audit → 403 FORBIDDEN | PASS | T-security/T01-admin-access-denied.jpg |
| T03 | T | Secret masking in UI | Raw key never re-displayed | Verified in I02; provider credentials show base_url only; audit inspect shows masked values note | PASS | — |
| T04 | T | Org-side member authz | 404 oracle | Verified in F04 (all admin ops 404 for plain member) | PASS | F-permissions/F04-member-forbidden-members.jpg |
| T05 | T | Signup enumeration | Generic error | "email already registered" returned (enumeration at signup) | FAIL (P3 DEF-QA-11) | — |
| T06 | T | Stale org context after suspension | Clean context | Sidebar shows "Organization … / Overview" for suspended member while page shows "Organization not found" | FAIL (P4 DEF-QA-07) | E-users/E05-suspended-org-denied.jpg |
| U01 | U | Refresh persistence (chat) | Messages persist, no duplicates | Reload keeps both messages; regenerate versions intact | PASS | — |
| U02 | U | Repeated/live double-submit idempotency | No duplicate message | In-app client_key idempotency exists; not independently double-clicked with slow model | NEEDS_INVESTIGATION | — |
| U03 | U | Network/dependency outage handling | Graceful error | Not executed (services not stopped) | BLOCKED (safety) | — |
| U04 | U | Console noise on conversation load | No console errors | GET active-generation returns 404 as "none" → recurring console errors | FAIL (P3 DEF-QA-06) | — |
