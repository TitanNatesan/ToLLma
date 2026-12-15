# ToLLma — Manual QA Master Report

## 1. Executive summary

A full manual acceptance pass of the local ToLLma application was executed through the internal `browser` MCP (with supplementary curl/API and read-only DB inspection). 116 manual test cases were recorded across all 21 suites (A–U): **93 PASS, 10 FAIL, 4 BLOCKED, 7 NEEDS_INVESTIGATION, 1 NOT_IMPLEMENTED, 1 NOT_APPLICABLE**.

Core platform workflows work well: authentication/session lifecycle, organizations/teams/members/permission sets with real server-side authorization and tenant isolation, provider/model registration with masked credentials, API key lifecycle (show-once, masking, revocation), in-app chat with streaming, stop/regenerate/branch, usage accounting consistency, analytics + export, knowledge-base ingestion and retrieval, guardrails enforcement with trigger audit, audit logs with redaction, and the platform admin console.

**One P1 defect blocks a core workflow**: the authoritative Rust public gateway (`:8101`) rejects **every** chat completion (non-stream and stream) with `503 DATABASE_ERROR "spend ledger unreachable"`, because `SPEND_SNAPSHOT_URL` is not wired in the gateway's compose environment and the documented fail-closed Valkey fallback treats a missing counter (brand-new key) as unreachable. Two P2 defects (provider-wizard toast overlap dismissing the wizard; agent session "Test invoke" always failing with `model_call seam is required` and leaving runs queued) and six P3 / two P4 issues are recorded.

## 2. Verdict

# `MANUAL_ACCEPTANCE_REJECTED`

Reasons (per the mission's acceptance criteria: unresolved P0/P1 defects reject):
- **DEF-QA-01 (P1)** — public gateway inference (non-streaming + streaming) is unusable through the Rust edge in the current local topology; budget enforcement end-to-end could not be verified for the same reason (BLK-02).
- **DEF-QA-03 (P2)** — agent session test-invoke broken; run left queued.
- **DEF-QA-02 (P2)** — provider wizard Next dismisses the dialog on the first fast click after validation.

Not a P0: no cross-tenant exposure, no auth bypass, no credential leak was found. A fix-and-reverify pass (compose env + fallback zero-treatment; test_invoke gateway model call; toast/footer layering) is expected to convert the verdict to APPROVED_WITH_LIMITATIONS after re-testing J01/J02, K, L04, P03 and G03.

## 3. Environment tested

| Item | Value |
|---|---|
| Repo / branch / commit | `/home/ond/Projects/ToLLms`, `rust-dev` @ `b61d39a` (dirty worktree preserved; no commits/pushes by QA) |
| Date | 2026-12-14/15 UTC (local IST) |
| Frontend | http://localhost:3000 (host `next dev`, Next.js 16.5.1) |
| Platform-workspace | http://localhost:8000 (container healthy) |
| Rust gateway (live edge) | http://localhost:8101 |
| Provider-runtime | http://localhost:8102 |
| Python fallback edge | http://localhost:8103 |
| Compose stack | 11/11 containers running healthy (postgres, valkey, qdrant, embd, tei, ocr, laya, gateway, gateway-python-legacy, provider-runtime, platform-workspace) |
| Mock LLM provider | repo `frontend/e2e/mock-server.ts` on host `:4899` (reachable from platform as `host.docker.internal:4899`) — all inference in this QA used the mock, not external providers |
| Browser MCP | internal `browser` namespace: tabs.open/navigate/snapshot/click/fill/check/select/scroll/screenshot/console/network.list/evaluate/files.list (no viewport emulation) |

## 4. Scope & method

- Real UI interaction via the browser MCP; session-authenticated `fetch` from the page context only where the native OS file chooser or bulk probes required it (stated per case); supplementary `curl` for the public gateway; read-only SQL for verification/IDs.
- Dedicated QA data only: `QA_MANUAL_*` org, team, invitee, second user, permission set, provider, models, key, KB, documents, agent, guardrail policy. Existing users/orgs untouched. No destructive operations; services were not restarted.
- Evidence: screenshots saved under `docs/quality/manual-qa/evidence/<suite>/`; execution log with per-case status; defect register; blockers; coverage matrix; security and UX reports.

## 5. Suites executed (A–U)

| Suite | Result summary |
|---|---|
| A Application/navigation | All nav routes render cleanly, command palette, theme, sidebar, workspace menu, 404, admin denial — PASS (responsive not verified via MCP) |
| B Authentication/session | Signup→verify→login, logout redirects, reload persistence, back-after-logout, generic login error, forgot password generic, verify replay, weak password, duplicate signup — PASS except signup enumeration (P3) and Google OAuth BLOCKED |
| C Organizations | Create/rename/persist/validation/switch PASS; duplicate name accepted (P3); danger zone NOT_IMPLEMENTED by design |
| D Teams | Create wizard, duplicate name error, member add, system-set rejection toast, root removal block — PASS |
| E Users/members | Invite → accept via UI link → member joins → suspend (blocked) → reactivate → remove; root protection 409 — PASS (invalid/duplicate invite not exercised) |
| F Roles/permissions | Custom set create, assign to team, effective permissions, member UI changes, server-side 404 oracle for all admin ops — PASS |
| G Providers | Wizard validate/discover/register, masked detail — PASS except Next-after-toast defect (P2) |
| H Models | Discovery selection, registration, pricing display, manual model — PASS |
| I Virtual keys | Create (raw once), masking, details, revoke live 401 — PASS |
| J Public gateway | Auth-first 401s, validation 422s, unknown model 404, `/v1/models` + `/v1/me` 200 — PASS; valid chat/stream 503 spend ledger — **FAIL P1**; fallback `/v1/chat/completions` 404 by design |
| K Streaming | In-app streaming incremental render, Stop mid-stream (cancelled, partial kept) — PASS |
| L Usage/accounting | Analytics == request-log totals (4 req / 147 tok); key analytics match — PASS; budget enforcement BLOCKED by J |
| M Analytics | Overview, insights, conversation list, API 200s, CSV export — PASS |
| N Conversations | Persistence, regenerate (v2 pager), branch (fork + chip + toast), multiline/special chars — PASS |
| O Knowledge bases | KB create (requires admin-API embedding row — P3), short-txt upload fails (P3), long-txt Ready, retrieval hit score 0.830 — partial FAIL |
| P Agents/tools | Agent + version draft + publish — PASS; session Test invoke fails P2 and leaves run queued; public invoke 202 succeeded on platform (Rust edge 404 — P3); tools/MCP not exercised |
| Q Guardrails | Templates, create from template (disabled), enable, live block 403 pre-provider, trigger history — PASS |
| R Audit/admin | Org audit 11 events, filter, inspect redaction; admin console renders for promoted admin (reverted) — PASS |
| S Background jobs | KB ingest job lifecycle visible (failed/ready) — PASS; restart recovery BLOCKED |
| T Security/isolation | 14 cross-tenant probes all 404, admin APIs 403, revocation 401, masking — PASS (signup enumeration P3; stale sidebar P4) |
| U Reliability | Reload persistence PASS; double-submit and outage handling not executed (BLOCKED/NEEDS_INVESTIGATION); active-generation console 404 noise (P3) |

Totals: **116 cases — PASS 93 · FAIL 10 · BLOCKED 3 (+1 BLOCKED_EXTERNAL_PROVIDER) · NEEDS_INVESTIGATION 7 · NOT_IMPLEMENTED 1 · NOT_APPLICABLE 1.**

## 6. Critical findings

1. **DEF-QA-01 (P1)** — Rust edge `503 spend ledger unreachable` on every chat/stream request; root cause compose lacks `SPEND_SNAPSHOT_URL` + fallback treats missing counter as unreachable even for a zero-spend key. Evidence: J01/J02, gateway logs, `rust/gateway/src/live.rs:186-215,417-433`.
2. **DEF-QA-02 (P2)** — toast overlaps wizard Next → click dismisses modal. G03.
3. **DEF-QA-03 (P2)** — agent session test-invoke `model_call seam is required`; run stuck queued. P03, `api/agent_runs/service.py:39,379`.
4. **DEF-QA-04/05/06/07/08/09 (P3)** — short txt KB fails via OCR routing; no UI for embedding model registry; duplicate org names; signup enumeration; active-generation 404 console noise; agent invoke Python-only route.
5. **DEF-QA-10/11 (P4)** — stale org context in sidebar after suspension; CSV export filename UTC date.

## 7. Major risks

- The public API is the product's core promise; with DEF-QA-01 the documented OpenAI/Anthropic-compatible gateway cannot answer a request in the current local deployment. Any external SDK smoke against `:8101` will fail until fixed.
- Budget enforcement via the public edge is therefore unverified live (BLK-02).
- Native file-chooser upload and responsive layouts were not manually verifiable with this MCP; the equivalent automated coverage passes.

## 8. External-provider limitations

Google OAuth, SMTP delivery, real OpenAI/Anthropic/Gemini/Bedrock calls, live embedding downloads, and live moderation/Laya credentials are unavailable in this environment. All inference was exercised against the in-repo mock LLM (`:4899`); no external provider or paid call was made. Live-provider cases are `BLOCKED_EXTERNAL_PROVIDER` and were not counted as passes.

## 9. Evidence references

- Execution log: `docs/quality/manual-qa/MANUAL_QA_EXECUTION_LOG.md` (116 rows)
- Defect register: `MANUAL_QA_DEFECT_REGISTER.md` (P0 0 · P1 1 · P2 2 · P3 6 · P4 2)
- Blockers: `MANUAL_QA_BLOCKERS.md`
- Coverage matrix: `MANUAL_QA_COVERAGE_MATRIX.md`
- Security: `MANUAL_QA_SECURITY_REPORT.md`
- UX: `MANUAL_QA_UX_REPORT.md`
- Screenshots: `docs/quality/manual-qa/evidence/{A-application,B-authentication,C-organizations,D-teams,E-users,F-permissions,G-providers,H-models,I-virtual-keys,K-streaming,M-analytics,N-conversations,O-knowledge-bases,P-agents-tools,Q-guardrails,R-audit-logs,T-security}/*.jpg`
- Session-verified API/curl outputs are quoted inline in the execution log and defect register.

## 10. Git changes made during QA

Only QA evidence/report files were added under `docs/quality/manual-qa/` (plus this session's temporary browser-export copies). No application source, config, compose, migrations or tests were modified. No commits, pushes, resets or destructive DB operations were performed. The pre-existing worktree state was preserved. (The temporary platform-admin promotion of the QA owner was reverted; the extra disposable QA embedding-model row, org/team/invitee/KB/agent/keys/guardrail remain as `QA_MANUAL_*` local test data.)

## 11. Remaining work and recommended next steps

1. Fix DEF-QA-01 (compose `SPEND_SNAPSHOT_URL` and/or zero-miss fallback) then re-run J01/J02 and L04 (budget exhaustion/refund) end-to-end through `:8101`.
2. Fix DEF-QA-03 (test_invoke gateway model call + terminal failure for orphaned queued runs) and re-test P03.
3. Fix DEF-QA-02 (toast layering vs modal footer) and re-test G03.
4. Address P3/P4 items; add a UI path/seed for the platform embedding model; route native text formats away from OCR.
5. Complete the not-exercised items: invalid-provider failure, invite negatives, KB delete, tools/MCP, budget editing, worker restart recovery, double-submit idempotency, responsive manual pass.
6. Re-run a targeted manual regression over J/K/L/P/G after fixes; expect APPROVED_WITH_LIMITATIONS (production-only validations remain untested, no prod env exists).
