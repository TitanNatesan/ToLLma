# ToLLma — Manual QA Remediation Report

Companion to the baseline manual QA reports (`MANUAL_QA_MASTER_REPORT.md`, verdict `MANUAL_ACCEPTANCE_REJECTED`). Those baseline files and their evidence are preserved unmodified; all re-test evidence lives under `docs/quality/manual-qa/evidence/retest/`.

Environment: local compose on `rust-dev` (working tree on top of `b61d39a`), 2026-12-15 UTC. Mock LLM (`:4899`) for all inference; no external/paid credentials. No commits, pushes, resets, or destructive DB operations.

## 1. Summary

Every defect in the original register (P0 0 · P1 1 · P2 2 · P3 6 · P4 2) was fixed and re-tested. All fixes are minimal, in-place, and preserve the Rust-first edge, tenant isolation, ledger accounting, and existing migrations.

| ID | Sev | Baseline | Remediation | Regression tests | Re-test |
|---|---|---|---|---|---|
| DEF-QA-01 | P1 | Rust edge 503 on every chat/stream: `SPEND_SNAPSHOT_URL` unset + Valkey fallback treated missing counter as outage; live retest then exposed a second P1: runtime wired `LocalCredentialProvider` only, rejecting gateway `vault:s3-cred:*` refs with 502 | 1) `SPEND_SNAPSHOT_URL` wired in compose + documented in `.env.example`; 2) Rust `fallback_spend`: missing counter = zero, corrupt counter still 503, read failure still 503; 3) `CredentialProviderRouter` dispatches `vault:s3-cred:` → broker provider, local → `LocalCredentialProvider`, wired as runtime default | Rust `live.rs` + `tests/valkey_faults.rs` (renamed outage test, 3 new fallback tests, snapshot polarity test); `backend/tests/runtime_contract/test_credential_dispatch.py` (5 tests) | PASS — live 200 non-stream, 200 SSE, exact settlement, budget deny, 401/404 |
| DEF-QA-02 | P2 | Success toast overlayed wizard footer "Next"; pointer click dismissed dialog | Toasts moved into a `z-40` stacking context in `GlassToaster.tsx` (below `z-50` dialogs, still above page content) | `frontend/src/app/providers/components/__tests__/wizardToastOverlap.test.ts` | PASS — Next clicked 150 ms after validation advanced to step 3 |
| DEF-QA-03 | P2 | Agent session `test_invoke` passed `DEFAULT_MODEL_CALL=None` → "model_call seam is required"; run stayed queued | `test_invoke` resolves via `_gateway_model_call` (same as `public_invoke`); `_start_run` failures transition the run to `failed` (`error_code="invocation_failed"`) | `backend/tests/test_agent_test_invoke_fix.py` (7 tests) | PASS — run `92bfe065` succeeded, 14 tokens |
| DEF-QA-04 | P3 | Short plain-text KB docs were OCR-routed (<200 chars) → misleading OCR failure | Non-PDF native formats use `native-text` directly; `_finalize(enforce_sufficiency=False)` accepts non-empty native text and rejects empty docs with clear `VALIDATION_ERROR`; PDF/OCR sufficiency floor unchanged | `backend/tests/test_kb_text_ingest_fix.py` | PASS — 103-byte `short-retest.txt` Ready v1 in UI and API |
| DEF-QA-05 | P3 | KB dialog required pasting an embedding model UUID; no registry UI | KB create dialog fetches embedding registry + platform default and renders a select (`kb-embedding-model`), preselecting the default / first active row; empty registry shows admin notice + disables Create | `frontend/src/app/knowledge/__tests__/kbCreateEmbeddingModel.test.ts` | PASS — dialog preselected `baai-bge-small-en-v1.5 · local` |
| DEF-QA-06 | P3 | Duplicate org names indistinguishable in switcher | Org names remain display labels (slug unique); workspace menu already renders the unique `/<slug>` secondary line — regression test added to pin it | `frontend/src/components/Sidebar/__tests__/workspaceMenuSlug.test.ts` | PASS — both duplicate-name orgs show distinct slug tails |
| DEF-QA-07 | P3 | Duplicate signup returned 422 "email already registered" | Signup returns generic `200 {accepted, verification_sent, message}` with no cookies for duplicates and for all new signups in production (`environment` starting `prod`); non-prod new-signup keeps `AuthResponse` + debug token; validation runs before duplicate lookup; frontend shows generic message and routes to `/login` | `backend/tests/test_signup_enumeration_fix.py`; `frontend/src/components/auth/__tests__/authCardSignupAccepted.test.ts`; `test_auth.py` pin updated | PASS — browser duplicate signup showed generic message → `/login`, no Set-Cookie |
| DEF-QA-08 | P3 | `GET …/active-generation` returned 404 for "none" (console noise) | Returns `200 JSON null` when conversation exists and no active/terminal generation; ownership/unknown conversation still 404; router `response_model=ActiveGenerationRead \| None`; frontend type `ActiveGeneration \| null` | `backend/tests/test_active_generation_null_fix.py`; `test_generations.py` pin updated; frontend typecheck | PASS — API 200 `null`; conversation page console 0 errors / 0 active-generation 404s |
| DEF-QA-09 | P3 | `POST /v1/agents/{id}/invoke` exists only on Python platform (Rust edge 404) | Documented route ownership: Rust edge owns chat/responses/messages/models/me; `/v1/agents/{id}/invoke` is platform-origin only (no duplicate Rust route planned); media edges 422-by-design | docs-only | PASS — `docs/architecture/API_CONTRACTS.md` §1 + cross-ref in `04_TARGET_ARCHITECTURE.md` |
| DEF-QA-10 | P4 | Sidebar kept stale "Organization …/Overview" after org 404/403 | `Sidebar.tsx` applies the URL org fallback only while `useOrgs()` is pending or the org id is present in the loaded org list; otherwise personal nav renders (no context/store rewrite) | `frontend/src/components/Sidebar/__tests__/sidebarOrgScope.test.ts` | PASS — `/organizations/<unknown>` shows "Organization not found" + Personal navigation |
| DEF-QA-11 | P4 | Analytics page showed local-time range while API/export use UTC boundaries | Header range label formatted in UTC from API range (`Nov 30 – Dec 15, 2026 · UTC`); data/export unchanged | `frontend/src/app/analytics/__tests__/analyticsUtcRange.test.ts` | PASS — label shows UTC explicitly |

## 2. Files changed

Backend
- `backend/apps/runtime_app/credentials.py` — `CredentialProviderRouter`.
- `backend/apps/runtime_app/main.py` — router wired as default credential provider (injected seam preserved).
- `backend/src/tollms/api/agent_runs/service.py` — gateway model call in `test_invoke`; failed-run transition.
- `backend/src/tollms/api/auth/{router,schemas,service}.py` — generic `SignupAccepted` contract.
- `backend/src/tollms/api/conversations/router.py`, `backend/src/tollms/api/gateway/stream_service.py` — active-generation `200 null`.
- `backend/src/tollms/services/kb/ingestion.py` — native-text routing + relaxed sufficiency for native text.
- `backend/tests/test_auth.py`, `backend/tests/test_generations.py` — updated pins for changed contracts.
- New tests: `test_credential_dispatch.py`, `test_agent_test_invoke_fix.py`, `test_kb_text_ingest_fix.py`, `test_active_generation_null_fix.py`, `test_signup_enumeration_fix.py`.

Rust
- `rust/gateway/src/live.rs` — `fallback_spend` zero/corrupt/outage polarity.
- `rust/gateway/tests/valkey_faults.rs` — outage test renamed; 4 new fallback/polarity tests.

Frontend
- `frontend/src/components/ui/GlassToaster.tsx` — `z-40` toast stacking wrapper.
- `frontend/src/app/knowledge/page.tsx` — embedding model select with default preselection and empty-registry guard.
- `frontend/src/app/analytics/page.tsx` — UTC range label.
- `frontend/src/components/Sidebar/Sidebar.tsx` — org-membership-checked URL fallback.
- `frontend/src/components/auth/AuthCard.tsx`, `frontend/src/services/api.ts`, `frontend/src/services/trust.ts` — generic signup acceptance + active-generation nullable type.
- New tests: `wizardToastOverlap.test.ts`, `kbCreateEmbeddingModel.test.ts`, `analyticsUtcRange.test.ts`, `sidebarOrgScope.test.ts`, `workspaceMenuSlug.test.ts`, `authCardSignupAccepted.test.ts`.
- `frontend/e2e/knowledge.spec.ts` — updated to mock the embedding registry/default and drive the new embedding-model Select (asserts created body carries `embedding_model_id`).

Deployment / docs
- `docker-compose.yml` — gateway `SPEND_SNAPSHOT_URL: http://platform-workspace:8000/internal/v1/spend-snapshot`.
- `.env.example` — documented the variable.
- `docs/architecture/API_CONTRACTS.md`, `docs/architecture/04_TARGET_ARCHITECTURE.md` — edge route ownership note.

No dependency added; no migration added (`alembic check`: no new upgrade operations); single Alembic head unchanged.

## 3. Root-cause notes

- **DEF-QA-01** required both fixes: the gateway's documented cutover source is the broker snapshot endpoint, so compose wiring removes the fallback path; the fallback polarity fix still stands on its own because an absent Valkey counter cannot overestimate spend (only a present corrupt/unreadable counter or a failed read stays 503). The live retest then surfaced a latent P1 in the runtime credential layer: the gateway minted `vault:s3-cred:*` references, while `runtime_app` defaulted to `LocalCredentialProvider` (local refs only). The router dispatches by prefix to the pre-existing `BrokerCredentialProvider` / `LocalCredentialProvider` without duplicating crypto/HTTP logic.
- **DEF-QA-07**: non-production new signups keep the `AuthResponse` + debug token so the existing dev/e2e verification flow remains intact; production returns the generic acceptance for every signup (no session cookies). Duplicate emails never touch the account or send mail.
- **DEF-QA-08**: API returns literal `null` (not `{"generation": null}`) because the existing payload is a nullable object; the frontend already tolerated the nullable union. Unknown/foreign conversations remain 404 to preserve the authorization oracle.
- **DEF-QA-04**: `text_sufficiency` (200 chars, alpha ratio) still governs OCR/PDF results; native text extraction succeeds for any non-empty trimmed content, and truly empty native documents fail with `VALIDATION_ERROR`.

## 4. Verification

| Check | Command / scope | Result |
|---|---|---|
| Rust unit+integration | `cargo test --locked --offline` (`rust/gateway`) | **298 passed**, 0 failed |
| Rust lint/format | `cargo clippy --all-targets`, `cargo fmt --check` | clean |
| Backend full suite | `docker compose exec -T -e TOLLMS_TEST_DB=tollms_test_final -e VALKEY_DB=15 platform-workspace python -m pytest tests/ -q --tb=line --continue-on-collection-errors --ignore=tests/e2e -p no:randomly` | **2979 passed, 98 skipped, 0 failed, exit 0** (23:00) |
| Frontend typecheck | `npx tsc --noEmit` | exit 0 |
| Frontend lint | `npm run lint` | exit 0 |
| Frontend unit | `npx vitest run` | **100 files / 739 tests passed** |
| Playwright targeted specs | 15 affected specs (auth, providers/wizard, KB, agents, orgs/sidebar, generation, analytics, budgets) | **83 passed, 6 skipped, 2 initially failed**; both resolved (`knowledge.spec.ts` updated for the new model Select → 6/6 green; sharing test passed isolated re-run as timing flake) |
| Compose config | `docker compose config -q` | exit 0 |
| Migrations | `docker compose exec -T platform-workspace alembic check` | No new upgrade operations |
| Stack health | `docker compose ps` | 11/11 running healthy |

Live checks executed against the running compose stack (`:8000`, `:8101`, `:8102`, `:3000`) are detailed in `RETEST_RESULTS.md`.

## 4a. Independent review

A read-only `reviewer` pass reviewed the frozen remediation diff and returned `REQUEST CHANGES` with 0 Blocker, 1 Major, 5 Minor, 3 Nit. The Major and the two actionable backend minors plus the KB frontend minor were fixed and re-reviewed:

- **M1 (Major, Rust)** — `fallback_spend` used a second `cache.get` after `Some([None])`, so a corrupt counter observed under a Valkey outage onset could become zero. Fixed by adding `Cache::read_many_raw` (single MGET round trip distinguishing outage / missing / corrupt) and using it exclusively in `fallback_spend`; race-pinned tests assert zero second reads.
- **m1 (Minor, backend)** — native-text shortcut now honors `force_ocr` (`and not force_ocr`) with a three-arm test.
- **m2 (Minor, backend)** — concurrent signup duplicate hitting the unique index now rolls back and returns the generic `(None, None, False)` instead of 500, with a deterministic race test.
- **m5 (Minor, frontend)** — KB dialog selects/preselects only servable embedding models (`is_active && status === "active" && dimensions != null`), disables unservable options, shows distinct empty / unservable / error notices, and disables Create accordingly; tests extended.

Re-review verdict: **APPROVE — 0 Blocker, 0 Major, 0 Minor** (4 non-blocking nits noted). Accepted residuals (documented, not blocking):
- `m3` — platform spend-snapshot endpoint returns zero on internal DB failure (pre-existing fail-open shape; not introduced by this diff; gateway key resolution normally fails first during an outage).
- `m4` — agent `test_invoke` resolves the gateway model seam before the idempotent replay path; a retry after the model was deleted returns an inline error instead of replaying (narrow edge; no queued run is stranded).
- `n1/n2/n3` — locale hardcode for UTC label; toasts under dialog overlay are intentionally dimmed/unclickable while a dialog is open (accepted DEF-QA-02 trade-off); compose hard-pins `SPEND_SNAPSHOT_URL` and overrides `.env` (documented in `.env.example`).
- New nits from re-review: loading notice aria-live; error notice has no retry control; short raw MGET reply arity; swallowed IntegrityError unlogged. None block landing.

## 5. Limitations / notes (not defects)

- Pre-fix orphaned run `e9c8e3cc-73bd-4361-a7ec-74a80f4cbec3` remains `queued` in the local QA database (historical baseline artifact; not migrated by design). New failed invocations transition to `failed`; new successful ones succeed.
- The gateway's in-process key-context cache can lag policy edits by up to ~30 s (existing design; platform invalidates its own Valkey cache immediately). Budget enforcement was verified with fresh keys and after TTL expiry.
- Production-only paths (SMTP delivery, Google OAuth, real providers, production signup cookies-off flow) remain untested live because no production environment/credentials exist; the production signup branch is covered by a monkeypatched test.
- CSV export filename intentionally reflects the UTC range start; the UI now labels the range in UTC so the filename matches what the user sees.
- Host reboot occurred mid-validation at 09:34:45 IST (systemd stopped Docker and host `next dev`); the stack auto-recovered healthy, `next dev` was restarted, and the full backend suite plus targeted Playwright specs were completed on the final tree afterwards (see `RETEST_RESULTS.md` §3).
