# ToLLma — Manual QA Re-Test Results

Re-test performed 2026-12-15 UTC on the local compose stack after remediation (compiled gateway rebuilt/recreated; `platform-workspace` and `provider-runtime` restarted). Mock LLM on host `:4899`. Browser re-tests via the internal `browser` MCP; screenshots in `docs/quality/manual-qa/evidence/retest/` (`R01`–`R09`). Baseline reports and evidence are unchanged.

## 1. Live public gateway (DEF-QA-01 + budget/ledger)

Gateway boot log after recreate: `spend source: platform-workspace snapshot endpoint`. Internal endpoint healthy: `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=…` → 200.

| Check | Request | Result |
|---|---|---|
| Non-stream chat | `POST :8101/v1/chat/completions` key `QA_RETEST_KEY_20261215`, `mock-disc-a` | **200** `chatcmpl-55cbc40eca0243aa9faa9198`, content `Hello from **mock** \`code\``, usage 8/6/14 |
| Streaming chat | same, `"stream": true` | **200** SSE: 2 content deltas + usage chunk (8/6/14) + `data: [DONE]` |
| Ledger settlement | `api_request_logs` for key `1eac49b3-…` | 2 pre-fix `failed` rows + 2 post-fix `success` rows (8/6/14, stream f/t) |
| Priced request settlement | `mock-disc-b` PATCH input 2.5 / output 10 per 1M; key `a710c78a-…` | 200; spend-snapshot `spent_micros: 80`, `spent_usd: "0.00008"` (= 8×2.5 + 6×10) |
| Fresh capped key over actual cap | `QA_RETEST_K4` daily limit 0.00005 | req1 **200** (admitted on pre-flight estimate 20 µ); req2 **403** `{"code":"FORBIDDEN","message":"daily_spend"}` |
| Exactly-at-limit | `QA_RETEST_K5` daily limit 0.00008 | req1 **200** (settles to 80 µ = limit); req2 **403** `daily_spend` |
| Concurrent burst | `QA_RETEST_K6` daily limit 0.00016, 4 parallel requests | 4× **200**; settled 320 µ (`0.00032`); req5 **403** `daily_spend` |
| Revoked key | DELETE key → 204, then chat | **401** |
| Unknown model | valid key, `definitely-unknown` | **404** `model not found: definitely-unknown` |
| Auth-first | no/invalid key | **401** (unchanged) |

Observations (existing design, documented): policy edits via `PUT /api/v1/keys/{id}/policy` take up to the gateway in-process key-context cache TTL (~30 s) to take effect (verified: after 35 s the same request returned 403 `daily_spend`). Budget admission is based on pre-flight reservations; a concurrent burst admitted within reservation headroom can settle above the cap (`K6`: 4×80 µ = 320 µ vs 160 µ cap), after which all subsequent requests are denied. This is the baseline reservation design, not a new regression.

## 2. Defect re-test table

| Defect | Baseline evidence | Re-test action | Result | Retest evidence |
|---|---|---|---|---|
| DEF-QA-01 (P1) | J01/J02 503 | Fresh key non-stream + stream via `:8101`; ledger + spend snapshot; budget/revocation/404 matrix above | **PASS** | live curl outputs (below); `RETEST_RESULTS.md` §1 |
| DEF-QA-02 (P2) | G03 wizard dismissed by toast | Providers → Add → step 1 name `QA_RETEST_PROVIDER_20261215` → step 2 base URL `http://host.docker.internal:4899` → Validate → clicked Next **150 ms** after Next enabled (toast on screen) | **PASS** — advanced to step 3 `3. Models` with dialog open, `mock-disc-a` auto-selected; registered 2 models | `R02-wizard-step3-after-next-during-toast.jpg`, `R03-provider-registered.jpg` |
| DEF-QA-03 (P2) | P03 seam error + queued run | Agents → QA agent → publish v2 with explicit model `QA_MANUAL_PROVIDER_1797274602697/mock-disc-a` → Test invoke → Run test | **PASS** — run `92bfe065` **succeeded**, 14 tokens, result visible; earlier unqualified-model attempt showed inline ambiguity error with **no queued row** | `R04-agent-test-invoke-succeeded.jpg`; DB `agent_runs` row |
| DEF-QA-04 (P3) | O02 short `.txt` failed OCR | Uploaded 103-byte `short-retest.txt` (text/plain) to `QA_MANUAL_KB_1797274602697`; opened KB in UI | **PASS** — 202 accepted → `short-retest.txt` **Ready v1** (baseline failed doc still shown as historical) | `R05-kb-short-txt-ready.jpg` |
| DEF-QA-05 (P3) | O01 raw UUID required | Knowledge → New knowledge base dialog | **PASS** — combobox `Embedding model` preselected `baai-bge-small-en-v1.5 · local` (empty-registry notice/disabled-Create covered by unit test) | `R06-kb-dialog-embedding-picker.jpg` |
| DEF-QA-06 (P3) | C02 duplicate org names | Open workspace menu with the two same-named QA orgs | **PASS** — both entries render unique slug line (`/qa-manual-org-1797273624652-c…` vs `…-d…`) | `R09-workspace-switcher-org-slugs.jpg` |
| DEF-QA-07 (P3) | B08 "email already registered" | Signup form with existing QA email + password + age checkbox → Create Account | **PASS** — generic alert "If this email can be used, a verification link has been sent", routed to `/login`; response `200 {"accepted":true,"verification_sent":true,...}` with no `Set-Cookie` | `R01-signup-generic-duplicate.jpg`; curl output |
| DEF-QA-08 (P3) | U04 404 console noise | `GET /api/v1/conversations/45a28baf-…/active-generation` with session; load `/c/45a28baf-…` and read browser console | **PASS** — HTTP **200 `null`**; console 4 entries, **0 errors**, 0 active-generation 404s | curl + browser console capture |
| DEF-QA-09 (P3) | P04 edge 404 | Code/doc review | **PASS** — ownership documented in `docs/architecture/API_CONTRACTS.md` §1 ("Edge route ownership") + cross-ref in `04_TARGET_ARCHITECTURE.md`; behavior unchanged by design | docs diff |
| DEF-QA-10 (P4) | T06 stale sidebar | Navigate to `/organizations/11111111-2222-3333-4444-555555555555` (not a member) | **PASS** — page "Organization not found"; sidebar renders `Personal navigation` only | `R07-org-not-found-personal-sidebar.jpg` |
| DEF-QA-11 (P4) | M03 UTC filename vs local label | Open `/analytics` | **PASS** — header shows `Nov 30 – Dec 15, 2026 · UTC`; export unchanged (UTC filename now matches labeled range) | `R08-analytics-utc-range-label.jpg` |

Key curl transcript (2026-12-15 ~03:19–03:28 UTC):

```
POST /v1/chat/completions (non-stream) -> STATUS:200
{"id":"chatcmpl-55cbc40eca0243aa9faa9198",...,"model":"mock-disc-a","usage":{"prompt_tokens":8,"completion_tokens":6,"total_tokens":14}}

POST /v1/chat/completions (stream) -> STATUS:200
data: {"choices":[{"delta":{"content":"Hello from **mock** "}}]}
data: {"choices":[{"delta":{"content":"`code`"}}]}
data: {"choices":[],"usage":{"prompt_tokens":8,"completion_tokens":6,"total_tokens":14}}
data: [DONE]

spend-snapshot K3 -> {"spent_micros":80,"spent_usd":"0.00008","ledger_micros":80,"open_holds_micros":0}
K5 req1 200 -> req2 403 {"code":"FORBIDDEN","message":"daily_spend"}
revoked K4 -> 401; unknown model -> 404 {"message":"model not found: definitely-unknown"}

POST /auth/signup (existing email) -> HTTP/1.1 200 OK (no Set-Cookie)
{"accepted":true,"verification_sent":true,"message":"If this email can be used, a verification link has been sent."}

GET /api/v1/conversations/45a28baf-.../active-generation -> 200
null

POST /api/v1/kb/b31e2bdb-.../documents (short-retest.txt, 103 B) -> 202
document status after ingest: short-retest.txt ready
```

## 3. Automated validation

| Suite | Command | Result |
|---|---|---|
| Rust tests | `cd rust/gateway && cargo test --locked --offline` | **298 passed** (incl. 12 valkey_faults, fallback raw-read race tests), 0 failed |
| Rust clippy | `cargo clippy --all-targets` | exit 0 |
| Rust fmt | `cargo fmt --check` | exit 0 |
| Backend targeted — agent test-invoke | 36 passed (`test_agent_test_invoke_fix.py`, `test_agent_runs_p5b.py`, `test_agents_phase5.py`) | exit 0 |
| Backend targeted — runtime credentials | 76 passed (`tests/runtime_contract`, isolated DB/Valkey 11) + 20 passed (`test_internal_auth_gates.py`) | exit 0 |
| Backend targeted — KB / active-gen / signup | 85 passed (new 3 files + `test_auth.py` + `test_generations.py`), 41 passed / 22 skipped (KB/conversations/OCR), 55 passed (cross-share/compaction) | exit 0 |
| Backend targeted — reviewer follow-ups | 64 passed (`test_kb_text_ingest_fix.py`, `test_signup_enumeration_fix.py`, `test_auth.py`, `test_kb_p4_services.py`; isolated DB `tollms_test_fixminor`, Valkey 13) | exit 0 |
| Backend full suite | `TOLLMS_TEST_DB=tollms_test_final VALKEY_DB=15 python -m pytest tests/ -q --tb=line --continue-on-collection-errors --ignore=tests/e2e -p no:randomly` inside `platform-workspace` | **2979 passed, 98 skipped, 0 failed, exit 0** (23:00; after host recovery, final tree) |
| Frontend typecheck | `npx tsc --noEmit` | exit 0 |
| Frontend lint | `npm run lint` | exit 0 |
| Frontend unit | `npx vitest run` | **100 files, 739 tests passed** |
| Playwright targeted | 15 affected specs (`auth`, `auth-provider`, `providers`, `discovery`, `wizard`, `provider-integration`, `knowledge`, `agents`, `organizations`, `org-sidebar-key-models`, `navigation`, `sidebar-header`, `generation`, `analytics-settings`, `budgets`) | **83 passed, 6 skipped, 2 failed** first run → both resolved: `e2e/knowledge.spec.ts` updated for the new embedding-model Select (DEF-QA-05) and re-run **6/6 passed**; `provider-integration.spec.ts` sharing test passed on isolated re-run (timing flake, `retries: 0` preserved; log `/tmp/opencode/remed-e2e2.log`); exit 0 after fixes |
| Compose config | `docker compose config -q` | exit 0 |
| Alembic | `docker compose exec -T platform-workspace alembic check` | No new upgrade operations |
| Stack health | `docker compose ps` | 11/11 running healthy |

## 4. Not re-run / limitations

- Playwright full E2E suite (300 tests) not re-run in full; targeted 15 affected specs were run after host recovery (see above). The only spec change was `frontend/e2e/knowledge.spec.ts`: it now mocks the embedding registry/default and drives the DEF-QA-05 model Select (asserting the created KB carries `embedding_model_id`), replacing the obsolete raw-UUID textbox fill. `provider-integration.spec.ts` sharing test was a one-off timing flake (passed on single isolated re-run, consistent with the earlier pre-remediation full-suite pass).
- Host shutdown note: `docker.service` was stopped gracefully by systemd at 2026-12-15 09:34:45 IST while the host rebooted, interrupting an earlier full-suite run (65%, 0 failures) and an earlier E2E attempt (connection refused). After reboot (09:37 IST) the 11-container stack recovered healthy automatically, the host `next dev` server was restarted, and both the full backend suite and the targeted E2E run were completed on the final tree. All live re-tests in §§1–2 completed before the reboot and remain valid.
- Production-only flows (SMTP, Google OAuth, real providers) remain external blockers; production signup branch verified by monkeypatched unit test.
- Native OS file chooser upload not exercisable via the browser MCP; short-text ingestion exercised through the same HTTP upload endpoint the UI uses and confirmed visually in the KB document list.
- Pre-existing baseline artifact: run `e9c8e3cc-73bd-4361-a7ec-74a80f4cbec3` (queued before the fix) remains in the local DB for historical traceability.
