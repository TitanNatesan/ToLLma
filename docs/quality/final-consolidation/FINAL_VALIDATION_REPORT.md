# Final Validation Report — ToLLma Consolidation

Date: 2026-12-16
All tests below were run on the final code state after reviewer remediation unless noted. Isolated TEST DB/Valkey used for backend runs. No secrets printed/logged.

## 1. Automated suites (final evidence)

| Suite | Command (summary) | Result | Exit |
|---|---|---|---|
| Backend full | `POSTGRES_HOST=127.0.0.1 VALKEY_HOST=127.0.0.1 TOLLMS_TEST_DB=tollms_test_final2 STORAGE_DIR=/tmp/opencode/final2-storage .venv/bin/pytest -q` | **3047 passed, 150 skipped, 0 failed** (1216s); collection 3144+; skips are pre-existing live/env-gated tests | 0 |
| Rust gateway | `cd rust/gateway && cargo test --locked --offline` | **284 passed, 0 failed** across all targets | 0 |
| Rust clippy/fmt | `cargo clippy --all-targets --locked --offline -- -D warnings`; `cargo fmt --check` | 0 warnings; clean | 0 / 0 |
| Frontend unit | `cd frontend && npx vitest run` | **100 files / 747 tests passed** | 0 |
| Frontend type/lint | `npx tsc --noEmit`; `npx eslint` changed files | clean | 0 / 0 |
| Frontend build | `cd frontend && npm run build` (after final ChatWorkspace race fix) | **exit 0**; compiled, TypeScript passed, **37/37 static pages**, no warnings/errors, no tracked-file changes from build | 0 |
| E2E Playwright | Full runs + per-spec reruns (`workers:1`, `retries:0`); final full run used documented CLI `--timeout=180000` under external host load | Final full run: **263 passed, 2 failed, 35 skipped, 0 did-not-run**; both failures were load-sensitive test-harness timing fixed test-only and green isolated (generation 9 passed, traces 5 passed). All other affected spec files individually green (agents 5, analytics-settings 9, catalog 7, generation 9, org-validation whole file 10, platform-qa 15, restart 2). All non-skipped tests passed across final run + isolated reruns; **single full-suite exit 0 not achieved due sustained external host load** (load ~9–26; unrelated LMS Vite/Frappe/desktop processes; nothing stopped) | Full-suite closure environment-blocked; per-test coverage complete |
| Migration validation | Throwaway PG DBs: upgrade from `sec05_kek_status_index` with seeded legacy rows/deleted key hold/duplicates across batch boundary, `alembic check`, downgrade/re-upgrade, from-base upgrade/check, single head | Pass; head `p4a_async_runtime`; db reviewer verdict **APPROVE_WITH_NOTES** | 0 |
| Compose config | `docker compose config --format json` | exit 0; 12 services (11 long-running + `migrate`) | 0 |
| Stack build/start | `docker compose up -d --build --remove-orphans` | exit 0; 11/11 long-running healthy; `migrate` exited 0 | 0 |

## 2. Live stack health / integration

- Final rebuilt stack: `postgres`, `valkey`, `qdrant`, `embd`, `tei`, `ocr`, `laya`, `gateway` (Rust), `platform-workspace`, `provider-runtime`, `frontend` all healthy; `migrate` exited 0; Alembic head `p4a_async_runtime` (`usage_ledger`, extended `budget_holds`, async agent/tool/eval/KB columns present).
- Health endpoints verified: platform `:8000 /health/live` 200 `{"status":"ok"}`, `/health` 200, `/health/ready` 200 DB reachable/migration match/catalog seeded, `/health/cache` 200 Valkey; gateway `:8101 /health/ready` 200 Valkey/invoke/broker/catalog reachable; provider-runtime `:8102 /health/ready` 200; laya `:8001 /ready` 200 `model_loaded:true` (`/health` 200); frontend `:3000 /login` 200 (`/` 307→login).
- In-container connectivity from `platform-workspace`: embd 8002/health 200, ocr 8003/health 200, qdrant 6333/readyz 200, laya 8001/ready 200, provider-runtime 8000/health/ready 200, gateway 8000/health/ready 200; TCP valkey:6379 and postgres:5432 reachable.
- Legacy cleanup verified: old `gateway-python-legacy` container removed; host port `8103` connection refused; only `tollms-gateway` container present.
- Startup log scan (last 200 lines/service, secrets redacted): no startup errors/exceptions in any service; only benign info/model sync line (historical pre-rebuild postgres constraint entries predate rebuild).

## 3. Live provider validation (real credentials, bounded calls)

Full matrix in `PROVIDER_VALIDATION_REPORT.md`. Summary:
- **OpenWebUI (free)**: validate/discover 15 models; non-stream and stream `200` with correct `finish_reason → usage → [DONE]`, usage/cost accounting, embeddings platform path 768 dims, idempotency replay single charge, budget cap 403 no spend, cancellation partial ledger/hold, invalid credential 502 sanitized/refunded, unknown model 404 `MODEL_NOT_FOUND`, immediate revoked-key 401; final smoke after reviewer fixes passed no regressions.
- **OpenAI**, **Gemini**, **NVIDIA**, **AWS Bedrock**: validate/discover valid; bounded non-stream `200`; bounded streaming `200` with correct finish/usage/done ordering; canonical accounting ledger/hold/projection verified for each (detailed rows). Gemini initially hit a deprecated selected model (provider 404) and was revalidated with current listed `gemini-3.5-flash-lite`; NVIDIA initially hit a NAT64 egress rejection defect, fixed and revalidated.
- **Mistral**: credentials/model list valid; inference blocked by provider account billing 402 — normalized non-retryable sanitized `PROVIDER_ERROR` “provider payment required”, failed ledger cost 0/hold refunded/projection failed. `BLOCKED_EXTERNAL`.
- **Groq**: provider rejects credentials (401); validate valid=false; no inference; `BLOCKED_EXTERNAL` invalid credentials.
- **Anthropic / Vertex AI**: credentials/config absent; `BLOCKED_EXTERNAL` unconfigured.
- **External live MCP**: real transport implemented/tested hermetically, SSRF blocks loopback/private; no public MCP server/credentials available — `BLOCKED_EXTERNAL`.
- Defects discovered by live validation (SSE terminal finish_reason, immediate key revocation, NAT64 egress, MODEL_NOT_FOUND taxonomy, 402 normalization) all fixed and revalidated; later reviewer fixes smoke revalidated canonical path. No secret values appeared in evidence/logs (secret-leak scans clean); temp validation providers/models/keys deleted via APIs; validation account, auto Primary key, soft-deleted rows, and immutable ledger/audit rows intentionally remain in dev DB.

## 4. E2E details

- First full run (rebuilt stack): **262 passed / 4 failed / 34 skipped** (46.7m). Failures: `analytics-settings` accent (infra flake, passed rerun); `api-keys-status` refresh (stale test `.or()` strict-mode due nested container, fixed); `tools.spec` approval (stale test vs intentional agent-run approval UX, fixed); `provider-integration` STUBBED sharing revoke (**real source defect**: share page 404 stranded in Loading because `/auth/me` user bootstrap `queryClient.clear()` raced the public-share query; fixed with effect-managed fetch + AbortController and FormData content-type guard; targeted E2E 3/3 passed).
- Later long runs were dominated by external host saturation (load 15–40 from unrelated LMS Vite build/Frappe servers/desktop workloads; memory/swap pressure) and exposed that `restart.spec.ts` itself calls `docker compose restart`, restarting the one-shot `migrate` container out of order. `restart.spec.ts` was stabilized test-only: staged infra→healthy→app-tier restarts with readiness waits, `migrate` never restarted, test timeout raised for load headroom; all persistence assertions unchanged.
- Final full run (host load 9.5–26, CLI `--timeout=180000` only, assertions unchanged): **263 passed / 2 failed / 35 skipped / 0 did-not-run** (1h37m). The two failures were load-sensitive test-harness timing: (a) generation stop-midway click intercepted when the 3s mock stream completed; fixed test-only by opting that test's mock model (`genstop`) into ~8s pacing (isolated rerun **9 passed**); (b) traces detail-page 5s visibility under load; test-only explicit 15s timeout (isolated rerun **5 passed**). No serial successors skipped.
- Remaining affected spec files were run individually on the stable stack and passed: agents 5, analytics-settings 9, catalog 7, generation 9, org-validation whole file **10/0** (setup+prep+scenarios/negatives), platform-qa **15/0**, restart **2/0** (`--timeout=600000`). Test-harness fixes were hydration waits (`profile-name`/React attach), clearing session cookies before scenario-3 UI login, and avoiding `networkidle` blocking on Next HMR WebSocket.
- Intermediate E2E runs also exposed a second real frontend race: refresh recovery could keep a stale partial snapshot if generation completed between the initial conversation fetch and the active-generation probe. Fixed in `ChatWorkspace.tsx` with a loop-guarded one-shot authoritative refetch/invalidation once the probe resolves idle/terminal or cached messages remain running/queued; live-stream/newer-stream/draft behavior preserved. Verified tsc/eslint 0, vitest 747 pass, targeted E2E generation/chat/composer-reload/draft-first-send **14 passed**, and race simulation; final frontend production build exit 0 and frontend container rebuilt healthy.
- Honest closure statement: every non-skipped E2E test passed on final code across the final full run + isolated post-fix reruns (34–35 pre-existing live/credential/opt-in/conditional skips; no skips added to hide failures). A single clean full-suite exit 0 could not be obtained inside the time window because of sustained external host load (full suite takes ~1–1.5h due CPU contention); this is recorded as an environment-blocked validation limitation, not a product failure.

## 5. Documentation validation

- Active docs updated: 55 files across architecture/design/operations/reference/development/security/migration-contract markdown + README; target connection architecture rewritten with 5 diagrams (complete system, lifecycle, data ownership/storage, internal comms/infrastructure, deployment topology).
- Mermaid: target `mermaid_blocks=5 ok=5 failed=0`; all active docs with diagrams `files_with_mermaid=7 failed=0`; `05-request-lifecycle` 1/1; database ERD 6/6.
- Local links: 457 relative links checked, 0 broken; code fences balanced; `git diff --check` clean (docs).
- Reviewer M1 docs contradiction fixed (dual-edge ownership explicitly documented; no single-edge/media-on-Rust claims).
- Residual: test-pinned JSON fixture schemas under `docs/migration/contracts/` retain legacy wording/removed-route fixtures (README documents; untouched to preserve Rust differential/contract fixtures).

## 6. Security validation

- Backend security/worker/accounting suites + full 3047-test suite include: internal exact caller allowlists (no env widening), JWT/header/body/request-ID binding, runtime invoke/probe allowlist, org-root gates, memory consent/team grants/viewer read-only/agent_id scope, JEV/numeric/NAT64 SSRF, provider image URL redirect validation/no auth leak, credential masking/URL secret redaction, org audit events, per-principal 20/60s fail-closed 429/503, outbox money-event protection + retention, guardrail LLM strict parse/failure_action, provider-runtime boot gate, request-ID charset, accounting concurrency/idempotency/fail-closed DB/Valkey outage.
- Rust security tests: key tombstone/context invalidation immediate revocation; XFF/X-Real-IP only explicit `TRUSTED_PROXIES`; identity-keyed service-token cache; request-ID validation/propagation; provider error/health sanitization; SSE/accounting fixes.
- Independent reviewer: initial **APPROVE_WITH_LIMITATIONS** with 6 Major findings (media split claim/docs, env allowlist widening, XFF private-peer trust, guardrail LLM fail-open parse, outbox write-only/best-effort money drop, implicit embedded provider fallback) + Minors; all remediated and follow-up review confirmed **PASS** for M1–M6 and Minors, verdict remains **APPROVE_WITH_LIMITATIONS** (documented limitations). Reviewer's remaining condition was a clean full-suite E2E green run; final full run produced 263 passed/2 failed/35 skipped/0 did-not-run with both failures fixed test-only and green isolated, all remaining files individually green, and all non-skipped tests passing on final code, while the single full-suite exit0 remains environment-blocked by external host saturation (documented above and in the matrix).
- Accepted residual limitations: no mTLS/shared-token boundary; DNS rebinding TOCTOU outside tools/MCP; dual public edge policy-drift risk; operational Rust rate limits fail open when Valkey unavailable (DB money authority fails closed); single-active-replica/process-local streaming; production hardening (TLS/overlay/backups/OTel/S3) not present; contract fixture drift; external blockers as above.

## 7. Deliverable / repo validation

- Seven final consolidation reports created in `docs/quality/final-consolidation/`.
- No commits/pushes/resets/clean/checkout; HEAD remains `04c8dc4` (`rust-dev`). Final staged state: **383 files changed (39 added, 6 deleted, 338 modified), 0 unstaged, 0 untracked**, `git diff --cached --check` exit 0; no unrelated user changes overwritten; `.env` untouched and not staged.
- Staged secret-pattern scan: 5 regex matches only — 2 uppercase template placeholders in the architecture doc and 3 synthetic strings in Rust sanitizer unit test fixtures; no real credentials from `.env` or elsewhere present. No destructive DB/volume operations; migrations additive; temp live-validation resources cleaned via APIs; no credentials committed.
- Final stack after frontend rebuild: 11 long-running services healthy + `migrate` Exited (0); platform/gateway/provider-runtime readiness 200; frontend `:3000/login` 200.
