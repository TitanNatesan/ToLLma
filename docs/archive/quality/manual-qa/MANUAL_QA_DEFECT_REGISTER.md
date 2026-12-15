# ToLLma — Manual QA Defect Register

Environment: local compose (`rust-dev` @ `b61d39a`, 2026-12-14/15 UTC), GAIA-free local manual QA via internal `browser` MCP + supplementary curl/API and read-only DB inspection.
Severity: P0 Critical · P1 High · P2 Medium · P3 Low · P4 Cosmetic.

Counts: **P0 0 · P1 1 · P2 2 · P3 6 · P4 2**

---

## DEF-QA-01 — P1 High — Rust edge rejects every chat request: 503 "spend ledger unreachable"

- **Component**: deployment configuration (`docker-compose.yml` gateway env) + `rust/gateway/src/live.rs` fallback polarity.
- **Preconditions**: local compose stack; any valid, enabled API key with a registered model; `SPEND_SNAPSHOT_URL` unset (current compose env).
- **Steps**:
  1. Create an API key and register a provider/model (mock `http://host.docker.internal:4899`).
  2. `curl -X POST http://127.0.0.1:8101/v1/chat/completions -H "Authorization: Bearer <key>" -H 'content-type: application/json' -d '{"model":"mock-disc-a","messages":[{"role":"user","content":"hi"}]}'`.
  3. Repeat with `"stream": true`.
- **Expected**: 200 JSON completion / SSE stream with usage.
- **Actual**: `503 {"success":false,"error":{"code":"DATABASE_ERROR","message":"spend ledger unreachable","retryable":true}}` for both non-stream and stream. Gateway log: `WARN spend fallback active: Valkey lifetime counter read`, boot log: `WARN SPEND_SOURCE fallback active: platform-workspace spend endpoint not configured; … Set SPEND_SNAPSHOT_URL at cutover.` The fallback (`live.rs:417-433`) treats a missing Valkey counter as an error; a brand-new key has no counter, so the **first request can never succeed** (deadlock).
- **Evidence**: J01/J02 in execution log; inline curl outputs; `docker logs tollms-gateway` excerpts; `rust/gateway/src/live.rs:186-215,417-433`; `docker-compose.yml` gateway `environment:` block (no `SPEND_SNAPSHOT_URL`).
- **Scope/impact**: Public AI gateway inference (non-stream + stream) completely unavailable through the authoritative Rust edge in the current local topology. `/v1/models`, `/v1/me`, auth-first, validation and revocation all work. In-app chat (platform `:8000`) works because it uses the Python budget path.
- **Recommended remediation**: add `SPEND_SNAPSHOT_URL: http://platform-workspace:8000/internal/v1/spend-snapshot` to the gateway environment (the endpoint is live: `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=…` → 200 `{"spent_usd":"0"}`), and/or treat a missing Valkey counter as zero spend for never-used keys in the fallback (an absent counter cannot overestimate spend). Re-test with the same curl.
- **Reproducibility**: 100%.

## DEF-QA-02 — P2 Medium — Provider wizard: success toast overlaps "Next"; clicking Next dismisses the wizard

- **Component**: frontend `ProviderWizardModal` footer + toast placement (sileo).
- **Preconditions**: provider wizard step 2 (Credentials & Validation).
- **Steps**: fill valid base URL → click "Validate credentials" → wait for the success toast "Credentials Valid — 2 Models Found" → click the footer "Next" button promptly.
- **Expected**: advance to step 3 (Models).
- **Actual**: the wizard closes (returns to `/providers`; draft restored to step 2 on reopen; validation result is in-memory only and must be redone). Reproduced twice with pointer clicks; a DOM `button.click()` on the same `Next` advances correctly, and geometry sampling confirmed the toast overlays the footer's right side where Next sits (button rect x≈765–849, y≈809–845 at 1075×864; toast occupies bottom-right of the same band while visible).
- **Evidence**: G03; `G-providers/G02-validation-success.jpg`; geometry probe in session notes.
- **Recommended remediation**: raise the wizard footer above toasts (`z-index`) or offset toasts while a dialog is open; hide toast on dialog close.
- **Reproducibility**: high (twice in a row; timing-dependent on the ~5 s toast lifetime).

## DEF-QA-03 — P2 Medium — Agent "Test invoke" always fails with "model_call seam is required" and leaves the run queued

- **Component**: backend `api/agent_runs/service.py::test_invoke` (line 379 passes `model_call or DEFAULT_MODEL_CALL`, `DEFAULT_MODEL_CALL = None` at line 39) vs `public_invoke` which builds the gateway model call (`:416-444`).
- **Preconditions**: a published agent version with a valid model config (`{"mode":"explicit","model_id":"mock-disc-a"}`).
- **Steps**: Agents → open agent → publish v1 → Test invoke with input "Say hello to the QA test" → Run test.
- **Expected**: run starts, executes via the gateway, reaches a terminal status with output.
- **Actual**: inline error `model_call seam is required (gateway or test fake)`; run `e9c8e3cc-73bd-4361-a7ec-74a80f4cbec3` stays `queued` indefinitely (orphaned). Public invoke with an API key (`POST :8000/v1/agents/{id}/invoke`) does succeed (202, `status: succeeded`), confirming the gap is specific to the session test-invoke path.
- **Evidence**: P03; `P-agents-tools/P03-agent-test-invoke-seam-error.jpg`; `backend/src/tollms/api/agent_runs/service.py:39,355-383,416-444`.
- **Recommended remediation**: in `test_invoke`, resolve the provider/model and build the gateway model call (mirror `public_invoke`'s provider branch), or fail the request synchronously before creating a run; also transition newly-created runs to `failed` when the executor seam is absent.
- **Reproducibility**: 100%.

## DEF-QA-04 — P3 Low — Short plain-text KB documents fail ingestion with a misleading OCR error

- **Component**: backend KB ingestion routing (`services/ocr/routing.py:17-18` `MIN_NATIVE_CHARS = 200`, used by `services/kb/ingestion.py:403`) + OCR engine `ocr/src/ocr/engine/service.py:175-179`.
- **Steps**: upload a 180-byte `.txt` file (plain text, `text/plain`).
- **Expected**: small plain-text documents are accepted and indexed (or a clear "too short" validation error).
- **Actual**: accepted (202) then Failed: `no page images and no sufficient native text` — because <200 chars routes the document into OCR, which then rejects a text file for having no page images. A 300+ char `.txt` uploads and indexes fine (`Ready v1`, retrieval hit).
- **Evidence**: O02/O03; `O-knowledge-bases/O02-kb-document-failed-short.jpg`, `O03-kb-ready-and-failed.jpg`.
- **Recommended remediation**: never OCR-route explicitly native text formats (`.txt`, `.md`, `.csv`, `.json`, `.html`); only apply the sufficiency gate to paginated formats (PDF/DOCX) and images.
- **Reproducibility**: 100%.

## DEF-QA-05 — P3 Low — No UI path to register the platform embedding model (blocks KB creation on a fresh install)

- **Component**: KB creation dialog requires an "Embedding model ID (required)" UUID; the embedding-model registry is empty; the provider detail EMBEDDING card only says "register a row via POST /api/v1/embedding-models first"; the registry has an API (admin for platform rows) but no UI form.
- **Steps**: fresh player → Knowledge → New knowledge base → embedding model ID required; gateway `/api/v1/embedding-models` returns `[]`.
- **Actual**: KB creation is impossible via UI alone until an admin calls `POST /api/v1/embedding-models` (verified: after creating `baai-bge-small-en-v1.5` as platform admin, KB creation worked and embeddings returned 384 dims).
- **Evidence**: O01; `O-knowledge-bases/O01-new-kb-dialog.jpg`; API responses in session log.
- **Recommended remediation**: admin "Embedding models" UI or a KB form that resolves the platform default; or seed the platform embedding row in bootstrap with the configured `EMBEDDING_MODEL`.
- **Reproducibility**: 100% on a fresh install.

## DEF-QA-06 — P3 Low — Duplicate organization names are accepted without validation

- **Component**: org creation flow (`POST /api/v1/orgs`); names are not unique (slug is suffixed `-<hash>`).
- **Steps**: create `QA_MANUAL_ORG_1797273624652`; create another organization with the identical name.
- **Actual**: both accepted; two org cards with the same displayed name (slugs `/qa-manual-org-1797273624652-c57a1a` and `…-d781ee`). The second card is hard to distinguish in the switcher.
- **Evidence**: C02; C02 org-created screenshot and post-create list.
- **Recommended remediation**: either reject duplicate names within the user's reachable set (409/422) or surface the slug visibly in the switcher.
- **Reproducibility**: 100%.

## DEF-QA-07 — P3 Low — Signup returns "email already registered" (account enumeration)

- **Component**: `api/auth/service.py:133-134` via `/auth/signup`; UI maps server error verbatim.
- **Steps**: sign up with an email that exists.
- **Actual**: alert "email already registered" plus toast "Email Already Registered" (login and forgot-password are correctly generic).
- **Evidence**: B08.
- **Recommended remediation**: return the generic "check your email" response for existing addresses (idempotent signup flow) and send a "you already have an account" email instead.
- **Reproducibility**: 100%.

## DEF-QA-08 — P3 Low — `GET …/active-generation` 404 used as "none" produces recurring console errors

- **Component**: frontend conversation load (`ChatWorkspace`/`useChat` polling) + backend `GET /api/v1/conversations/{id}/active-generation` semantics.
- **Steps**: open any completed conversation or refresh → browser console logs `Failed to load resource: 404` repeatedly (2 per load).
- **Actual**: 404 is the "no active generation" signal; functionally harmless but noisy in the console and indistinguishable from a real missing-resource error in error tracking.
- **Evidence**: U04; network list shows `GET /api/v1/conversations/<id>/active-generation → 404` after every reload.
- **Recommended remediation**: return 200 `{"generation": null}` (or 204) for "none".
- **Reproducibility**: 100%.

## DEF-QA-09 — P3 Low — Agent public invoke path exists only on the Python platform, not on the Rust `/v1` edge

- **Component**: route ownership: `POST /v1/agents/{agent_id}/invoke` is mounted in `platform_app` (`api/agent_runs/router.py:62`); the Rust gateway (`:8101`) returns `404 Not Found`.
- **Steps**: `POST http://127.0.0.1:8101/v1/agents/<id>/invoke` → 404; `POST http://127.0.0.1:8000/v1/agents/<id>/invoke` → 202 + succeeded.
- **Evidence**: P04 transcript.
- **Recommended remediation**: document that agent invoke remains on the platform origin (or route `/v1/agents/*` from the Rust edge once its Python-side agents API is migratable).
- **Reproducibility**: 100%.

## DEF-QA-10 — P4 Cosmetic — Stale organization context in sidebar for a suspended/removed member

- **Component**: frontend org store context (`setContext`) not cleared when the org becomes inaccessible.
- **Steps**: suspend a member; log in as the member; open the org URL.
- **Actual**: page correctly shows "Organization not found", but the sidebar keeps a stale "Organization … / Overview" entry.
- **Evidence**: T06; `E-users/E05-suspended-org-denied.jpg`.
- **Recommended remediation**: clear the org context when `/api/v1/orgs/{id}` returns 404/403.
- **Reproducibility**: 100%.

## DEF-QA-11 — P4 Cosmetic — Analytics CSV export filename uses the UTC range start (previous day label)

- **Component**: `/api/v1/analytics/export` `Content-Disposition` filename (`tollma-summary-20261130.csv` for a local "Dec 1 – Dec 15" range in IST, i.e. 2026-11-30T18:30Z).
- **Evidence**: M03; `files.list` shows `tollma-summary-20261130.csv`, 652 B.
- **Recommended remediation**: name the file after the local range or the UTC range explicitly; harmless.
