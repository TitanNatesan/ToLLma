# Source Comment Review — Consolidated Change Log

Consolidated per-file and per-batch change record from all 16 dedicated comment-review batches (Muse Ember 1.1 Free, thinking variant `max`).
Each section records original comment purpose → new purpose and reason for important changes. Counts use comment blocks as recorded by the reviewing subagent.
Detailed machine-readable per-file rows are in `FILE_COVERAGE_MATRIX.md` and the original batch ledgers (scratch `/tmp/opencode/comment-reviews/`).


---

## Batch `backend-api-1`

# backend-api-1 changelog

Batch: `backend-api-1` — 71 files under `backend/src/tollms/api` (admin, agent_runs, agents,
analytics, analytics_api, attachments, auth, benchmarks, budgets, catalog, conversations,
embedding_models, embedding_service, evals, exports, gateway).
All files read individually in full. Model: Muse Ember 1.1 Free
(`opencode-go/muse-ember-1.1-free#max`, per orchestrator/runtime metadata).

## Totals (from ledger)

- REVIEWED_NO_CHANGE: 59
- COMMENTS_REWRITTEN: 8
- COMMENTS_ADDED: 3
- COMMENTS_REMOVED: 1
- Comments added: 4 · rewritten: 9 · removed: 1

## Changes (12 files; comment/docstring lines only)

| File | Kind | Original purpose | New purpose / reason |
|---|---|---|---|
| `api/agent_runs/router.py` | ADD (1 block) | `read_events._frames` SSE poll loop had no comment | Documents the bounded poll (~30×0.2s), `run.finished`/`run.parked` terminal frames, `interrupted` on bound exhaustion, and read-only nature — verified from the generator body (lines 102–126 pre-edit) |
| `api/agent_runs/service.py` | REWRITE (1) | `_start_run` docstring described auth-first/replay only | Added failure-handling paragraph: gate/guardrail/executor raise after row creation marks run `failed`/`invocation_failed` before re-raise; failed status write logged+swallowed. Matches pre-existing uncommitted try/except (preserved untouched) |
| `api/agents/schemas.py` | REWRITE (1) | Module docstring cited external `contracts §6/§7b` | Replaced with source-verified write-only secret semantics (material accepted on create/rotate, never echoed; reads = metadata + masked hint) |
| `api/analytics/service.py` | REWRITE (2) | Ticket-coded BE-07/BE-08 process note on dead `_sql_tz_cache` shim | Durable fact: nothing consults the dict, `sql_timezone` delegates to `services/analytics/aggregations`, do not repopulate. Verified by grep (definition site only) |
| `api/auth/router.py` | ADD (2 blocks) | `signup` anti-enumeration/prod branches uncommented | Inline comments: duplicate email → generic `SignupAccepted`, no cookies/tokens; prod → same generic response, no session at signup (verification+login establish it). Pre-existing uncommitted code preserved |
| `api/auth/schemas.py` | ADD (1) | New `SignupAccepted` class had no docstring | Docstring: generic acceptance, no session/token fields, returned for duplicates and every prod signup so existence is not revealed |
| `api/auth/service.py` | REWRITE (1) | `signup` docstring said account *and session* are created on SMTP failure | Corrected: session issuance is the caller's decision (non-prod issues one; prod returns generic acceptance). Pre-existing uncommitted changes preserved |
| `api/budgets/service.py` | REWRITE (1) | Docstring: "agent scope is rejected until agents land (P4)" | Stale justification removed; now states API rejects agent scope (422) and agent runs gate against user/org pools — verified in `_scope_visible` and `agent_runs` spend gates |
| `api/conversations/compaction.py` | REWRITE (1) | Line 1 cited "(spec sections 4-8, 10-11, 13-14)" | Dropped unverifiable spec-section parenthetical; rest of docstring (thresholds, estimator limits, two-phase lock, error contract) already definitive |
| `api/evals/service.py` | REMOVE (1) | Stray `# Re-exported from the runner...` after `MAX_BULK_ITEMS` | Removed: described no following code; constant is used locally in `add_items` |
| `api/exports/__init__.py` | REWRITE (1) | `"""exports feature package."""` (tautological) | `"""Conversation + analytics export endpoints."""` per router surface |
| `api/embedding_models/__init__.py` | REWRITE (1) | Phase-tagged docstring `(V2 Phase 3, 3.6)` | Durable description: platform catalog + owner-scoped (BYOK) rows, per service docstring |

## Notable files reviewed with NO change (representative)

- `api/admin/*` — aggregates-only/privacy contract, platform-admin gate, SSE health
  telemetry already documented accurately at module, endpoint, and schema level.
- `api/analytics_api/service.py` — dual-ledger merge, query counts, cache semantics
  already documented; verified 60s TTL (`services/cache/constants.ANALYTICS=60`).
- `api/analytics/service.py` (beyond the shim rewrite) — freshness claim verified:
  60s TTL plus generation-path invalidation (`services/generation/__init__.py:508`).
- `api/auth/service.py` (beyond the one sentence) — exit/reuse/fail-closed OAuth and
  reset semantics already documented accurately.
- `api/budgets/internal.py`, `api/conversations/internal.py`, `api/evals/internal.py` —
  internal-seam contracts verified against existing
  `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` (§11 exists; §12/§18 per
  module prose). References kept, none invented.
- `api/gateway/_shared.py`, `chat_service.py`, `policy_service.py`, `media_service.py`,
  `router.py` — key-policy fail-closed tombstone reads, eligible-model cache TTL
  caveat, idempotency fingerprint/adoption, guardrail withhold, single-commit persist
  already documented accurately.
- `api/conversations/service.py`, `compaction.py` (beyond line 1) — tree/version
  semantics, staged-commit atomicity, 10k window bound already documented.
- Zero-byte `__init__.py` files (9): package markers; adding docstrings judged noise.
- Attachments, benchmarks, catalog, embedding_models/service,
  embedding_service/*, exports router/schemas/service, agents router/service,
  evals router/schemas/internal, conversations router/schemas: existing comments
  accurate; trivial delegations left undocumented per quality-over-quantity rule.

## Pre-existing uncommitted work preserved

Five files had uncommitted code changes before this batch
(`agent_runs/service.py`, `auth/router.py`, `auth/schemas.py`, `auth/service.py`,
`conversations/router.py`; baseline diff captured to
`/tmp/opencode/pre-existing-diff-baseline.txt`). Edits in four of them touched only
comment/docstring text adjacent to that work; the fifth (`conversations/router.py`)
was not edited. Post-edit diff inspection confirms every executable-line diff in
those files matches the baseline.

## Suspected issues (recorded, not modified)

1. `api/auth/router.py` — prod detection is inconsistent: `_cookie_flags` uses exact
   `environment == "prod"`, while `signup`/`_debug_token` use
   `strip().lower().startswith("prod")`. An env like `Production` would take the
   generic-signup path but issue non-Secure cookies. Comment mission: not fixed.
2. `api/budgets/service.py` `list_pools` loads all pools and filters visibility in
   Python (perf concern at scale, not a comment issue). Noted only.
3. `api/analytics/service.py` `_sql_tz_cache` remains as inert dead state after the
   comment rewrite; deletion is a code change outside this mission's scope.

## NEEDS_INVESTIGATION

None. No file required it; no docstring whose exact text is runtime-observable was
altered (endpoint docstrings that feed OpenAPI descriptions were left untouched;
the one router addition uses inline `#` comments, not a docstring).

## Validation

- `python3 -c 'import ast; ast.parse(...)'` on all 12 changed files: PASS (12/12).
- `git diff --check` on changed files: clean.
- `git diff -- <changed files>`: inspected hunk-by-hunk; only comment/docstring
  lines changed by this batch (executable diffs in pre-existing files match baseline).
- No tests run (comment-only mission; orchestrator runs suites), no services/DB touched.

---

## Batch `backend-api-2`

# backend-api-2 changelog

Batch: 74 files under `backend/src/tollms/api` (gateway, governance, guardrails, health, incidents, internal_auth, kb, keys, legal, lifespan, memory, messages, middleware, models, notifications, orgs/analytics|audit|budgets|common).
Every file was read in full individually. Most files in this batch already carry accurate, load-bearing comments (authz/404-oracle scoping, budget/key seams, guardrail delivery semantics, KB purge ordering, streaming single-flight) and were left untouched.

## Counts

- Files assigned / read: 74 / 74
- REVIEWED_NO_CHANGE: 67
- COMMENTS_REWRITTEN: 4 files, 8 comment blocks rewritten
- COMMENTS_ADDED: 2 files, 2 comment blocks added
- COMMENTS_REMOVED: 0 files, 0 blocks (one block in gateway/service.py was rewritten in place, counted as rewritten)
- NEEDS_INVESTIGATION: 1 file

## Changes (original purpose -> new purpose, reason)

### backend/src/tollms/api/gateway/service.py (rewritten x1)
- Original: PY-02 split layout paragraph with a broken sentence ("This module keeps\nthin ...") and opaque split numbers.
- New: same paragraph with the sentence repaired and split numbers dropped; canonical module homes were verified on disk (stream_service, chat_service, tree_service, policy_service, media_service all exist).
- Reason: accuracy/readability; no semantic claim changed.

### backend/src/tollms/api/gateway/stream_service.py (rewritten x2)
- Original (module docstring): "Tree helpers ... stay in service.py (split 8)".
- New: "Tree helpers ... live in tree_service". Verified: `_nearest_user_ancestor`, `_spawn_sibling_assistant`, `start_child_assistant`, `start_regeneration` are defined in tree_service.py, and service.py delegates to them.
- Original (SEAM comment in `_setup_generation`): "platform mints ... until the broker exists, decrypt + build in-process".
- New: adapter construction stays in-process here; when provider-runtime HTTP-cut is armed, execution goes through `services/clients/provider_runtime` (POST /internal/v1/invoke with broker-minted credential_ref). Verified against `services/clients/provider_runtime.py` (`mint_invoke_ref`, `_http_ready`, same-process fallback) and `services/ledger/seams.py` (`mint_credential_ref` exists).
- Pre-existing uncommitted change in this file (`active_generation` returning `| None`) was preserved untouched; it appears in `git diff` but is not part of this batch's edits.

### backend/src/tollms/api/gateway/tree_service.py (rewritten x1)
- Original (`_build_chat_adapter` docstring SEAM): "in-process until the broker exists".
- New: same factual rewrite as stream_service (broker exists; HTTP-cut execution via provider_runtime client; construction stays in-process here).

### backend/src/tollms/api/kb/purge.py (rewritten x4)
- Original (module docstring): seams defined here, "retrieval agent IMPLEMENTS against them", defaults log `unconfigured` "before the retrieval agent lands".
- New: real backends installed by `register_default_backends` at app startup (lifespan `register_kb_purge_backends`, verified in `api/lifespan.py` and `kb/purge.py:238`); boring defaults apply only before registration (e.g. unit tests without lifespan).
- Original (3 `register_*` docstrings): "Retrieval agent: install ...".
- New: neutral "Install ... (real backend or test fake)" — the role label attributed installs to a nonexistent separate agent.

### backend/src/tollms/api/legal/service.py (added x1)
- Added docstring to `_truncate_ip`: it stores a truncated SHA-256 hex digest (`hash:<16 hex>`) of the salted IP — a pseudonym, not a truncated/reversible IP — and None on blank input or hashing failure. The name alone was misleading for a privacy-sensitive ledger field.

### backend/src/tollms/api/models/router.py (added x1)
- Added comment above the router: this is the personal registry surface only; every endpoint passes `personal_only=True` (org-owned providers/models go through the org flow and 404 here). Matches `service.get_model`'s documented `personal_only` semantics (already commented in service.py, but the router gave no hint why there is no org parameter).

## Investigation items (preserved verbatim, no edit)

1. `backend/src/tollms/api/keys/internal.py` — NEEDS_INVESTIGATION. Module docstring line 14 says credential_ref is "per ADR-11, pending human approval", yet the same file implements `/credential-mint`, `/credential/redeem`, and `/credential/resolve` with N-01 caller gates. Whether ADR-11 approval is still pending cannot be determined from source; owner should confirm and update/remove the parenthetical.
2. `backend/src/tollms/api/gateway/service.py` — suspected issue, not a comment defect: the `active_generation` delegate is annotated `-> ActiveGenerationRead`, while the canonical `stream_service.active_generation` now returns `ActiveGenerationRead | None` (pre-existing uncommitted change). Annotation-only mismatch; fixing it would change a signature, which is outside comment-only scope, so it is flagged here for the owner.
3. `backend/src/tollms/api/incidents/service.py` — `_audit_event` docstring contains a "RECONCILE (Wave 3, orchestrator)" note about minting dedicated `incident.*` security-event types. This reads as stated pending intent, not a false claim about current behavior; preserved. Recorded here so it is not lost.

## Suspected issues noticed while reading (not modified)

- `backend/src/tollms/api/governance/service.py`: `_read_policy`/`_read_report` are annotated `-> dict[str, Any]` but return Pydantic models. Type-annotation inaccuracy only; left untouched (signature), noted for owner.
- `backend/src/tollms/api/orgs/audit/schemas.py`: contains a `NotificationRead` class duplicating `notifications/schemas.py`. Not a comment issue; left untouched.
- Several routers import through compat facades (`tollms.core.deps`, `tollms.core.security`) that `fastapi-backend.md` describes as deprecated/thin. Executable imports are out of comment-only scope; noted only.

## Validation

- `python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' <file>` — PASS for all 6 changed files.
- `git diff --check` scoped to the 6 changed files — clean (exit 0).
- Manual `git diff` inspection of all 6 files: only comment/docstring lines changed by this batch (the `active_generation` hunk in stream_service.py is the preserved pre-existing uncommitted change).
- Token-level check (tokenize, comments stripped, string contents normalized) vs HEAD for the 5 changed files without pre-existing changes: executable tokens unchanged; legal/service.py differs only by the added docstring string token, models/router.py only by newline tokens around the added comment.
- No tests run (comment-only batch; mission reserves suite runs to the orchestrator). No services, DB, or commits touched.

---

## Batch `backend-api-3`

# backend-api-3 comment changelog

Batch: 101 files under `backend/src/tollms/api` (orgs, privacy, prompt_logging,
prompts, providers, public_gateway, repository, request_logs, scores, search,
security, settings, shares, tools, traces). Comment/docstring edits only.

## Counts (from ledger)

- Files assigned / read / ledger entries: 101 / 101 / 101
- REVIEWED_NO_CHANGE: 69
- COMMENTS_REWRITTEN: 26 files
- COMMENTS_ADDED: 4 files
- NEEDS_INVESTIGATION: 2 files
- COMMENTS_REMOVED: 0 files (no comment block was deleted outright; routed
  cleanups were folded into rewrites)
- Totals: added 9, rewritten 38, removed 0 comment/docstring blocks
- Files actually changed on disk: 30 (matches `git diff --name-only`)

## Changes by file (original purpose -> new purpose, reason)

### Pattern A — opaque ticket/roadmap codes removed, substance kept
- `orgs/common/membership.py` — shim docstring cited "PY-01 direction /
  avoid two truths" -> plain canonical-home statement. Reason: unexplained
  shorthand.
- `providers/service.py` (inline) — "(PY-01 cycle 5)" dropped from the
  `provider_credentials` re-export comment.
- `public_gateway/accounting.py`, `public_gateway/idempotency.py` module
  docstrings — "(PY-02 split 6, full remediation)" dropped; the valuable
  import-direction/acyclic rationale kept verbatim.
- `public_gateway/router.py`, `public_gateway/_shared.py`
  (`execute_unified`), `public_gateway/idempotency.py` (`_replay_stored`) —
  "B1 chat execution was removed" -> "Chat execution was removed ...".
- `scores/service.py` — "(M4)" and "H3:" prefixes dropped from the
  same-subject-day rewrite / concurrent-insert comments.
- `prompt_logging/schemas.py` — "(B2)", "(B1)", "(WS2)", "(M1/alerting)"
  codes dropped; drop-accounting alert line corrected to the counters
  actually exposed (`dropped_full`/`dropped_error`); the previously cited
  `zero_check_failed` counter is not a field of `RetentionRead`.
- `prompts/__init__.py`, `prompts/service.py` (module),
  `tools/__init__.py`, `tools/service.py` (module), `traces/service.py`
  (module) — "V2 Phase 3, 3.1" / "V2 Phase 5, 5.5/5.6(/5.9)" / "(6.7)"
  milestone/section codes dropped.
- `prompts/service.py` `delete_template` — "# LOW:" severity tag dropped;
  the pointer-clearing why kept.
- `privacy/schemas.py` — "(F4/F5)" dropped from the Literal-sync comment;
  module docstring "Enums imported from models, never ORM classes"
  corrected to plain-DTO wording (enum values come from
  `tollms.models.privacy`).

### Pattern B — stale or inaccurate statements corrected against source
- `privacy/service.py`
  - `list_consents`: "(404-oracle: scoped by user_id)" was inaccurate (a
    list returns absent rows, no 404) -> scoped wording.
  - `consent_withdrawn`: bare "RETENTION.md" -> full existing path
    `docs/compliance/privacy/RETENTION.md` (verified present); failure
    semantics (return False) spelled out.
  - `_require_org_member`: removed future-tense "Wave 3 tightens this";
    now states the implemented gate (no effective permissions or lookup
    failure -> 404; observability categories additionally need
    PromptLogs.Manage via `_require_obs_perm`).
  - `is_zero_retention`: removed "Wave 3 wires it into
    services/prompt_logging/resolution.py — F9 ... all 6 enforcement
    points" future/count claims; present-tense choke-point wording.
- `orgs/router.py` — removed brittle "FastAPI 0.141 rejects..." version
  pin (pyproject requires `fastapi>=0.115`, unbounded); mechanism kept.
- `orgs/overview/router.py` — NOTE comment scoped explicitly to the
  org-settings surface (the bare "no settings/ package" read as referring
  to the separate user-settings package).
- `repository/service.py` `list_owner_models` — referenced
  `api/public_gateway/service.py` / `list_public_models`, which no longer
  exist (package now has only `_shared.py`, `accounting.py`,
  `idempotency.py`, `router.py`, `schemas.py`); replaced with the actual
  pin, `_caller_org_ids` in `public_gateway/_shared.py`, and dropped the
  stale "Python GET /v1/models query" ordering reference.
- `repository/internal.py` `post_model_list` — same stale
  "Python GET /v1/models query" reference removed; ordering fact kept.
- `providers/internal.py` module docstring — rewrote roadmap prose
  (ADR-11/S1-03/S1-06+/§3, "same-process") to implemented behavior:
  guarded by `require_internal_auth`, non-secret facts only.
- `traces/service.py` — removed "no model import needed until the tables
  owner lands the ORM classes" / "Assumed columns (ERD §§25–26)":
  `tollms.models.tracing.Trace`/`Span` exist and their columns match the
  raw-SQL contract; docstrings now reference them. Raw SQL itself was not
  touched.
- `prompt_logging/records.py` `export_logs` — "(the latter implies the
  former per the plan ...)" replaced with the implemented rule (both
  permissions checked explicitly, neither assumed to imply the other).
- `prompt_logging/schemas.py` module — "enums mirror models/..." was
  inaccurate (the DTOs carry plain strings, no enums imported); now
  states validation happens in the service layer.
- `security/service.py` `hash_field` — docstring now states the logged
  empty-salt fallback when settings fail to load (code lines 62-67),
  instead of an unconditional SECRET_KEY-salt claim.
- `orgs/permissions/schemas.py` — mirror comment ("kept local: no sibling
  imports") replaced with what `_clean` does and the sync duty.
- `prompts/schemas.py` — dangling "(§3)" reference removed.

### Pattern C — docstrings added where semantics are non-obvious
- `orgs/invitations/service.py` `invite_user` — Members.Invite gate,
  root-granter catalog rule, single-use 7-day token, best-effort email
  (failure logged after flush, never blocks audit/commit).
- `orgs/invitations/service.py` `_load_token` — authenticated loader vs
  the public identical-404 gate; error distinction rationale; lazy
  EXPIRED flip + audit.
- `orgs/permissions/service.py` `update_set` — None = unchanged vs
  `permissions=[]` = clear all; system sets immutable; grantable check.
- `orgs/permissions/service.py` `clone_set` — codes copied from source;
  request body contributes only the name (description/permissions in the
  body are ignored, description is generated).
- `orgs/requests/service.py` `list_requests` — appended the implemented
  gate: non-root callers without Members.Approve/Members.Update receive
  the org 404 (never 403).
- `prompt_logging/records.py` `_decode_cursor` — cursor format
  (`<created_at>|<row_id>` urlsafe base64), empty = first page,
  malformed = 422.
- `prompt_logging/settings.py` `decrypt_body` — any failure logs and
  returns None instead of raising.
- `providers/service.py` `masked_credentials` — ValueError masks to
  `{}`; `url`-containing keys pass verbatim (routing config), all other
  values masked.
- `prompts/service.py` `run_prompt_compare` — A then B sequentially
  through the gateway-gated test path; two separately billed/logged
  generations.
- `request_logs/service.py` `list_logs` — `user_id=None` selects
  NULL-user rows (does not widen scope); offset cap 5000 / limit clamp.
- `search/service.py` `search_conversations` — cache key embeds the user
  id (`cache_keys.search_results`), so cached results are never served
  across users.

Everything else (69 files) was read in full and left untouched: existing
module/service docstrings and inline comments were accurate against the
code (notably the org invitation public-token oracle comments,
`public_gateway/_shared.py` account of prepare/dispatch, `shares`
public-read cache fail-closed notes, and `settings` email-change
confirmation notes all verified and kept as-is). Empty/one-line package
`__init__.py` files were not given boilerplate docstrings.

## NEEDS_INVESTIGATION (preserved unchanged, not guessed)

1. `backend/src/tollms/api/public_gateway/schemas.py` — Defines
   `ChatCompletionRequest`, `ResponsesRequest`, `AnthropicMessagesRequest`
   alongside the media DTOs, and its module docstring describes all four
   shapes. The router in this package serves media generations only, and
   a repo-wide grep of `backend/src` + `backend/tests` found no Python
   caller importing the three chat DTOs. Whether they are a deliberate
   contract mirror for the Rust gateway/frontend or dead code is unclear
   from source; left untouched.
2. `backend/src/tollms/api/request_logs/internal.py` — Module docstring
   describes pre-seam routing (in-process targets, "gateway sibling owns
   it", "REQUESTS in the S1-04 report") and states concurrent duplicates
   on `api_request_logs` can still double-append pending an S1-06 outbox.
   The handlers now delegate to `services.ledger.seams.ledger_append` /
   `prompt_log_append`, which mention outbox savepoint-adopt semantics.
   The docstring therefore needs a rewrite against the seams
   implementation; not guessed here.

## Suspected issues noticed (not edited — code, not comments)

1. `backend/src/tollms/api/settings/service.py` `request_account_deletion`:
   the idempotent pending re-request returns
   `days_remaining=DELETION_GRACE_DAYS` (15) unconditionally instead of
   computing remaining days from `deletion_scheduled_for`, so the field
   overstates the remaining grace on every poll after the first.
2. `backend/src/tollms/api/prompts/service.py` `_require_prompt_editor`
   and `backend/src/tollms/api/tools/service.py` `_require_tool_editor`:
   documented as mirroring an "editor" role gate, but their bodies are
   byte-for-byte the read scope check (personal owner, or any ACTIVE org
   member) — for org rows the editor gate adds nothing beyond
   membership. Flagged for the owning agents; no behavioral claim was
   added or changed in comments.

## Validation

- `git diff --check` over the batch files: clean (no whitespace errors).
- Python syntax: `ast.parse` run on every changed file (30 files): all pass.
- Comment-only proof: AST dumps of HEAD vs working tree with docstrings
  stripped (module/class/function) are identical for all 30 changed files,
  i.e. no executable statement, signature, import, or literal changed.
- Full `git diff` inspected file by file; one signature-continuation
  indentation drift introduced by the edit script in
  `orgs/permissions/service.py` was caught in review and restored
  byte-identical before finishing.
- No tests were run (mission scope: comment-only; orchestrator runs the
  suite). No services, DB, or commits touched.

---

## Batch `backend-core`

# backend-core — comment changelog

Batch: `backend-core` (78 files). Model: Muse Ember 1.1 Free (`opencode-go/muse-ember-1.1-free`), variant `#max` as selected by orchestrator (runtime exposes: Muse Ember 1.1 Free, provider `opencode-go`, model `muse-ember-1.1-free`).
Mode: comment/docstring edits only in assigned files. Every file read in full individually before classification.

## Totals
- Files assigned / truly read: 78 / 78
- REVIEWED_NO_CHANGE: 65 · COMMENTS_REWRITTEN: 11 · COMMENTS_ADDED: 1 · COMMENTS_REMOVED: 1 · NEEDS_INVESTIGATION: 0 (as ledger status)
- Comments added: 2 · rewritten: 26 · removed: 1 · files edited: 13

## Changed files (original purpose -> new purpose, reason)

### backend/apps/runtime_app/__init__.py (rewritten 1)
- Was: adapters "owned here (apps.runtime_app.adapters + factory + dispatch: verbatim gateway copies, CUTOVER Phase 1)".
- Now: canonical `tollms.services.adapters` modules assembled by `wiring.py`; credentials over HTTP via `credentials.py`.
- Why: no `adapters/` package exists under runtime_app (verified by listing); wiring imports `tollms.services.adapters.*`.

### backend/apps/runtime_app/credentials.py (rewritten 2)
- Was: "Rollback: restore the same-process fallbacks (see report)" / "Durable rows are a REQUEST ... — see report".
- Now: rollback = restore previous same-process resolution; durable rows belong in a platform-owned table, runtime must not write them.
- Why: dangling references to an unnamed report add no information; statements now stand alone.

### backend/apps/runtime_app/main.py (rewritten 1)
- Was: "the only DB touch in same-process is session plumbing for ... read_provider_material ... On CUTOVER the same-process fallbacks are deleted, then provider-runtime opens no DB connections at all".
- Now: owns no tables, opens no DB connections; credential resolution HTTP-only against platform.
- Why: `read_provider_material` appears only in this docstring within runtime_app (verified by grep); credentials.py is HTTP-only. Pre-existing uncommitted `CredentialProviderRouter` hunks in this file and credentials.py were left exactly as found.

### backend/apps/runtime_app/wiring.py (rewritten 2)
- Was: "Canonical modules owned here (verbatim copies...)" + CUTOVER Phase 1/3 narrative.
- Now: "Delegates to the canonical shared modules:" + translators/provider_health boundary kept.
- Why: matches actual imports from `tollms.services.adapters.*`; phase narrative described a migration state that no longer exists.

### backend/src/tollms/core/config.py (rewritten 4, added 1)
- Embedding-default comment: double-parenthetical "(sanitized key) (served by...)" rewritten into plain sentences (facts preserved: resolved by name, never a seed row, dimensions via live probe only).
- `ensure_internal_service_token` / `ensure_prod_secrets` docstrings: empty `:return:` lines dropped; fail-closed triggers spelled out (prod or any wired base URL without token; unwired local dev warns only).
- `ensure_prod_debug_off` docstring: removed `src/tollms/main.py` from wiring list (verified: file does not exist).
- Added `get_settings` docstring: process-wide cached Settings + prod debug-off gate enforcement.

### backend/src/tollms/core/egress.py (rewritten 2)
- Was: "resolve-and-pin DNS ... kills DNS rebinding" / "Returns the pinned URL".
- Now: "DNS resolve-and-validate ... at validation time" + explicit note: returned URL still carries the hostname, callers dial by name, no connect-time IP pinning.
- Why (accuracy, critical SSRF path): `assert_safe_url` returns `parts.geturl()` unchanged; adapters store that URL and dial by hostname. "Pinning" overstated the guarantee.

### backend/src/tollms/core/passwords.py (added 1)
- Added `verify_password` docstring: fail-closed Argon2 check — False on missing hash, mismatch, or verifier crash (logged, never raised).

### backend/src/tollms/core/rate_limit.py (rewritten 1)
- Was: "Phase 3 hook: ... reuses `limit("auth:resend")`".
- Now: resend path applies its own fixed-window cooldown (`auth:resend-cooldown` scope) via `check_fixed_window`.
- Why: verified in `api/auth/service.py` (scope `auth:resend-cooldown`); old text named a scope that does not exist.

### backend/src/tollms/models/governance.py (rewritten 2)
- "Wave 2 is advisory-only" -> "Advisory-only" (verified: no ProviderPolicy reads under gateway/services). "Wave 3 may add back_populates" -> factual one-directional note.

### backend/src/tollms/models/guardrail.py (rewritten 1)
- One-line module docstring expanded strictly from visible schema: policy groups rules + evaluator configs; assignment binds global/provider/model/key scopes; trigger is the append-only audit ledger.

### backend/src/tollms/models/incidents.py (rewritten 3)
- Agent D/F/C ownership jargon -> plain file references (`models/governance.py`, security-audit cross-refs).
- "User collections live in models/user.py" -> "User carries no incident back-populates" (verified by reading models/user.py: no incident relationships).

### backend/src/tollms/models/privacy.py (rewritten 6)
- Wave/freeze-letter jargon ("Wave 2 (Agent B)", "F4/F5/F9", "B -> E interface", "(no history table in Wave 2)") -> plain frozen-contract statements. Stored values and state machine untouched.

### backend/src/tollms/models/security_audit.py (rewritten 1, removed 1)
- Removed stale NOTE requiring registration in `models/__init__.py` — `SecurityAuditEvent` is already imported there (line 79).
- "(Agent B retention rules apply, 400d hot)" -> "(retention rules apply)" (unexplained shorthand dropped; no retention value asserted).

## Unchanged files (65)
Read in full; existing comments were accurate/sufficient, or the file is empty/comment-free. Notable deliberate preservations:
- `backend/apps/runtime_app/schemas.py`: class docstrings may surface in generated API schema descriptions — preserved verbatim.
- `backend/scripts/mint_verify.py`, `promote_admin.py`, `validate_endpoints.py`: module docstrings are used as argparse `description=__doc__` (observable --help output) — preserved verbatim. mint_verify's cited `service.py:181-185` range is approximately right today (`issue_verification` now at line 183).
- `backend/src/tollms/models/outbox.py`: references `docs/migration/stage-1/OUTBOX_DESIGN.md` — verified the file exists; kept.
- `backend/apps/runtime_app/credentials.py` §17 reference: `INTER_SERVICE_CONTRACTS.md` exists at `docs/migration/architecture/`; kept.
- Empty `__init__.py` files (apps, gateway_app, platform_app, runtime routers, core, db): no docstring added — package markers, entrypoint module docstrings cover purpose.
- `backend/pyproject.toml`: no comments; no values touched.

## Validation
- AST parse (`ast.parse`) on all 13 changed .py files: PASS (13/13).
- `git diff --check` on backend/apps, core, models: clean (exit 0).
- Full `git diff` inspected per file: only comment/docstring lines changed by this batch. The only executable hunks in the diff (`CredentialProviderRouter` in credentials.py/main.py) are pre-existing uncommitted changes, verified present before editing and left untouched.
- No tests run (comment-only mission; orchestrator runs suites). No services/DB touched, no commits.

## Investigation items / suspected issues (code NOT modified)
1. `backend/src/tollms/core/egress.py` `_non_prod_env()` treats only exact `"prod"` as prod (`!= "prod"`), while boot gates in `config.py` treat any `prod*` environment as prod. An environment string like `"production"` would enable the `host.docker.internal` egress exemption while gates treat it as prod. Flagged for owner review; comment now states the exemption is non-prod only per current code.
2. `backend/scripts/mint_verify.py` docstring cites `api/auth/service.py:181-185`; `issue_verification` is now at line 183 (token mint ~188-192). Docstring is argparse-visible; left unchanged per mission rules.

---

## Batch `backend-services-1`

# backend-services-1 — Comment Changelog

Batch: 87 files under `backend/src/tollms/services/` (see `/tmp/opencode/comment-batches/backend-services-1.txt`).
Model: opencode-go/muse-ember-1.1-free#max (Muse Ember 1.1 Free, max variant).

## Totals

- Files assigned: 87; files read in full: 87
- REVIEWED_NO_CHANGE: 76
- COMMENTS_ADDED: 3 files (3 comments)
- COMMENTS_REWRITTEN: 6 files (7 comments/docstrings)
- COMMENTS_REMOVED: 1 file (2 comments)
- NEEDS_INVESTIGATION: 1 file
- Totals: added=3, rewritten=7, removed=2

Most files in this batch were already documented to a high standard (recent
service-layer polish): module docstrings state ownership, invariants,
transaction/failure semantics and privacy constraints, and security/money
paths (api_keys tombstones, budgets holds/pools, cache bridge, eval worker
confused-deputy gate) carry accurate rationale comments. Those were kept
verbatim.

## Changes

### backend/src/tollms/services/adapters/openai.py (+1)
- Purpose before: `_parse_chat_sse` bare `except (KeyError, IndexError, TypeError): pass` unexplained.
- Purpose after: comment states a malformed/choice-less payload leaves text empty while the usage read below (outside the try) still applies — usage-only SSE chunks remain functional.
- Reason: the swallow reads as a bug without the note; the usage-outside-try placement is the non-obvious contract.

### backend/src/tollms/services/adapters/anthropic.py (rewrite 1)
- Before: comment on the `thinking_delta` branch said "Signature deltas carry integrity tokens..." — describing a different event type than the branch handles.
- After: states `thinking_delta` is displayable reasoning text and `signature_delta` events (integrity tokens) fall through unhandled.
- Reason: accuracy — comment sat on the wrong branch and implied the handled type was non-displayable.

### backend/src/tollms/services/adapters/bedrock.py (remove 2)
- Before: `# Strip framework prefixes such as 'bedrock/'` and `# If already prefixed with a cross-region routing prefix, return as is` in `resolve_bedrock_model_id`.
- After: removed; the following inference-profile comment (the why) kept.
- Reason: both comments merely translated the adjacent code into English.

### backend/src/tollms/services/adapters/factory.py (rewrite 1)
- Before: timeout comment in `build_adapter` described only the happy path; the `except Exception: pass` below looked accidental.
- After: adds "Best-effort by design: a lookup failure must never break adapter construction — hence the deliberate swallow below."
- Reason: explains intentional failure handling at a money-adjacent config seam.

### backend/src/tollms/services/auth/sessions.py (+1)
- Before: `SESSION_COOKIE` set without the httponly `flags` used by the token cookies, unexplained — reads as a security bug.
- After: comment states it is a JS-readable presence marker (value "1", no httponly) read via `document.cookie` by the frontend (`frontend/src/store/auth.ts`), carrying no credential.
- Reason: security-review-relevant distinction; verified against frontend reader.

### backend/src/tollms/services/budgets/pools.py (rewrite 2)
- `pool_balance_micros` docstring said `limit - (held + settled + ledger)`, contradicting `pool_spent_micros` (settled excluded since the P2 double-count fix). Rewritten to "ledger actuals + OPEN holds per pool_spent_micros; settled excluded (audit only)".
- `_ledger_spent_micros` else-branch comment `(agents land in P4)` was obsolete (agent runs/holds exist: executor + `run_id` holds). Rewritten to the present-tense reason: no ledger rows carry the agent scope, so holds only.

### backend/src/tollms/services/cache/locks.py (+1)
- Added note on the Lua-less compare-and-delete fallback in `release()`: non-atomic TOCTOU between GET and DEL, acceptable only because real clients always take the Lua path.

### backend/src/tollms/services/cache/decorators.py (rewrite 1)
- `cached()` docstring now states `None` results are never cached (code guards `result is not None` on write); a stored None would be indistinguishable from a miss.

### backend/src/tollms/services/email/service.py (rewrite 1)
- Module docstring "verification emails today; resets/invites reuse send_email" predated the password-reset/email-change/account-deletion senders. Rewritten to list all kinds the module actually sends (matches `email/__init__` exports).

### backend/src/tollms/services/agents/attribution.py (rewrite 1)
- Module docstring described raw SQL as a bridge "before and after the models agent lands its ORM rows" (transient dev framing). Rewritten present-tense: raw SQL keeps the engine independent of ORM availability; `table_exists` guards handle partially migrated deployments.

## NEEDS_INVESTIGATION

### backend/src/tollms/services/adapters/base.py — suspected structural defect (no comment edit made)
AST verification: `BaseProviderAdapter` methods are only
`_client, chat_stream, validate_credentials, discover_models, chat`.
The five non-chat defaults (`embed`, `generate_image`, `transcribe`, `speak`,
`generate_video`, lines ~298–329) plus their section comment are indented
inside `_accumulate_tool_call`, making them dead local functions. The base
class therefore has no default implementations raising the documented
`NotImplementedError("<endpoint> does not support ...")`.
Impact today appears limited: `factory.adapter_class` rejects mismatched
endpoint/provider pairs with `ProviderError` before dispatch, and the only
`.embed(` call site is `adapters/dispatch.py:39` behind that gating — but any
future/other caller invoking a non-chat method on a chat-only adapter
(Anthropic/Bedrock/Gemini) would get `AttributeError` instead of the intended
clear `NotImplementedError`. Fix is a code change (dedent into the class),
outside this comment-only mission; file left untouched and flagged.

## Suspected issues noted (not modified)

- `services/analytics/costs.py` `most_expensive`: the two branches of the
  `best = (...)` ternary build identical dicts (rows with NULL cost still
  return a zero-cost dict rather than None). Behavior may be intentional but
  the duplication is dead complexity worth a code-level look.
- `services/cache/client.py` `server_info` reads the `_client` module global
  after `ensure_client()` instead of the local `client` variable — equivalent
  today, fragile if resolution semantics change.
- `services/cache/serializers.py` `_normalize` returns
  `dataclasses.asdict(value)` without recursing normalization into the
  result, so a dataclass field holding a pydantic model/Decimal/UUID nested
  inside a dataclass would reach `json.dumps` unconverted. Edge case; flagged
  for the owning engineer.

## Validation

- Read all 87 files individually in full (16,657 lines total).
- AST parse (`python3 -c 'import ast; ast.parse(...)'`) on all 10 changed
  files: all OK.
- `git diff --check`: clean. `git status` over the batch list shows only the
  10 intended files modified; `git diff` inspected line-by-line — every
  changed line is a comment or docstring; no executable line, import,
  signature or formatting outside comment blocks changed.
- No tests run (comment-only diff; orchestrator owns the full suite), no
  services/DB touched, no commits.

---

## Batch `backend-services-2`

# backend-services-2 — comment changelog

Batch: 83 files under `backend/src/tollms/services` (gateway, generation,
guardrails, jobs scheduler, kb, ledger, memory_expiry, model_repository,
observability, ocr, orgs, outbox, prompt_logging, prompts, provider_*, 
reliability, request_logs, routing, search, secrets, tokens, tools, tracing).
Every file was read in full individually. Totals: 65 comments added,
12 rewritten, 0 removed (see ledger).
Status counts: REVIEWED_NO_CHANGE 45, COMMENTS_ADDED 27,
COMMENTS_REWRITTEN 10, NEEDS_INVESTIGATION 1. Files actually changed on
disk: 37 (27+10), matching `git diff --name-only`.

All edits are comment/docstring-only: verified by AST comparison against
HEAD with docstrings stripped (identical for every changed file except
`kb/ingestion.py`, whose executable hunks are pre-existing uncommitted
work preserved untouched — my two hunks there are docstring-only), plus
`git diff --check` clean and `ast.parse` success on all 83 files.

## Rewrites (inaccurate/outdated comments corrected)

| File | Original purpose | New purpose / reason |
|---|---|---|
| `gateway/key_policy.py` | `enforce_chat_policy` docstring listed gate order Postgres→Valkey | Order now includes the budget-pool gate actually executed between them (accuracy) |
| `gateway/limits.py` | `_bridge_checked` comment claimed "the shared sync bridge warms up once" | Flag is written twice in `_cache_call` and read nowhere; comment now states it is an informational marker nothing gates on (verified by repo-wide grep) |
| `guardrails/resolution.py` | Mandatory-wins comment claimed check_pre acts "by evaluating blocks before anything else" | check_pre evaluates all applied policies and raises on any collected block; comment corrected |
| `jobs/scheduler.py` | Module docstring listed only 4 jobs and claimed every job is lock-guarded | Full 9-job inventory with intervals; expired-token cleanup named as the lock exception (verified: `_cleanup_job` takes no lock) |
| `kb/__init__.py` | Claimed KB tables "land with another scope" and live Qdrant calls "stay BLOCKED" | `tollms.models.kb` tables exist; unreachable Qdrant raises ValidationError from `HttpQdrantStore` — stale future-tense claims removed |
| `kb/ingestion.py` | Claimed durable `kb_ingest_jobs` rows "land/when models scope lands"; UNIQUE(idempotency_key) | `KbIngestJob` model exists and the API ingest worker owns durable rows; UNIQUE is `(kb_id, idempotency_key)` per `models/kb.py` |
| `kb/retrieval.py` | "Router wiring belongs to the KB API scope" | `api/kb/router.py` wires `POST /{kb_id}/retrieve-test` (verified); sentence updated |
| `prompts/execution.py` | GRANT_RANK comment: "kept in sync; follow-up: canonicalize…" | Tightened to the by-value duplication + hand-sync obligation; values verified identical to `api.agents.service.GRANT_RANK` |
| `provider_credentials.py` | `invalidate_decrypted_credentials` docstring listed call sites by line number | Line numbers had drifted (service.py sites moved); rewritten to function names verified against current source |
| `generation/finalize.py` | `_finish_cancelled` one-liner hid the `failed=True` branch | Expanded to cover FAILED-vs-CANCELLED storage (rewrite counted) |

## Additions (genuinely valuable, previously undocumented)

- **Gateway**: `_match_network` no-match semantics; `_check_money`,
  `_stash_reservation` (failed stash reconciles from 0,0), `_apply_delta`
  zero-clamp; `_one` never-picks-arbitrarily, `_row_visible`/`_read_cache`
  cache-trust revalidation against live rows and caller scope.
- **Generation**: `spawn` running-loop requirement, `conv_lock`,
  `_invalidate_usage`, `touch_conversation`; `_accumulate` overwrite-vs-add
  counter semantics; `_finish_completed`/`_finish_failed`/`_store_final`
  (commit ownership, port-gone early return).
- **Guardrails**: four `scan_*` severities/first-match stops; `_may_block_output`,
  `_aftermath` fan-out, `_write_trigger` own-commit, `record_post_sync`
  fail-open; escalation triggers, credential-decrypt generic errors,
  structure findings; jev `field_errors`; laya URL/timeout clamps +
  semaphore purpose; llm credential decrypt + `_parse` allow-coercion;
  notify repeat-window clamping/buckets/recipient scoping; resolution
  `_active_org_ids` empty-on-error and `_applies` scope semantics.
- **KB/model-repository**: `ChunkingConfig` invariants; `stats` aggregates;
  `_repository_version`, `_fallback_suggested`; `_int` bool rejection.
- **Observability/OCR**: `_is_secret_field` over-broad substring rationale;
  OCR `extract` idempotency-header + error taxonomy.
- **Orgs**: package docstring for previously empty `orgs/__init__.py`;
  `_audit`/`_notify` no-commit boundary; `_live_membership`, `_get_org`,
  `_require_perm`, `_resolve_sets` gate semantics.
- **Prompt logging/prompts**: package docstrings for previously empty
  `prompt_logging/__init__.py` and `prompts/__init__.py`; `_scope_check_agent`
  ordered visibility legs.
- **Credentials/routing/search/secrets/tools/tracing**: `decrypted_credentials`
  cache keying/copy-out contract; `_rank_key` ordering; search remove-*
  cache-invalidation-before-delete; `_decrypt_material` generic-error rule;
  `_server_scope_ok`; `_check_type` bool exclusion, `_audit` own-commit,
  `_credential_for` scope-checked resolution; `start_trace`/`record_span`
  validation and latency coercion.

## Removals

None. No existing comment was pure noise once read in context; inaccurate
comments were rewritten rather than deleted, and `ponytail:` markers were
left in place.

## NEEDS_INVESTIGATION

- `backend/src/tollms/services/reliability/breaker.py` — left unchanged.
  Module docstring and `allow()` claim the open breaker admits "exactly
  one" half-open probe after `OPEN_TTL_SECONDS`, but `allow()` only flips
  state to `half-open` (leaving `opened_at` untouched), so every later
  `allow()` while the TTL is lapsed also returns True: concurrent calls
  can all be admitted as probes. The existing test
  (`tests/test_reliability_p2b.py:60`) asserts the single-probe comment
  sequentially and would not catch concurrent admission. Suspected defect
  for the breaker owner; not fixed under this comment-only mission.

## Suspected issues noticed (not modified)

- Same breaker half-open admission gap above.
- `kb/rag.py` `assemble_context` excluded-count arithmetic at line 100
  (`len(ordered) - len(used) - excluded`) reads fragile; comment mission
  only, flagged here for the owner.
- `gateway/limits.py` `_bridge_checked` is write-only dead state (comment
  corrected; code left alone).

## Pre-existing uncommitted work preserved

`backend/src/tollms/services/kb/ingestion.py` had uncommitted executable
changes (`_finalize.enforce_sufficiency`, native-text fast path in
`ingest_document`) before this batch; untouched and still present.

## Validation

- `ast.parse` on all 83 assigned files: OK.
- AST-without-docstrings vs HEAD identical for all changed files except
  `kb/ingestion.py` (pre-existing executable hunks; my hunks docstring-only,
  confirmed via `git diff -U1`) and the three previously-empty
  `__init__.py` files (new content is a module docstring only).
- `git diff --check` on the batch: clean.
- No tests run (comment-only mission; orchestrator runs the suite).
  No services/DB touched; no commits.

---

## Batch `frontend-admin-1`

# frontend-admin-1 — comment changelog

Batch: `frontend-admin-1` (61 files). All files read individually in full.
Totals: 2 comments added, 8 rewritten, 10 removed across 7 files; 54 files REVIEWED_NO_CHANGE.

## Changes

### frontend/src/app/admin/components/ComplianceSections.tsx (rewritten 3)
- Module header: removed stale "(Agent E, Wave 3; ADMIN_UI_SPEC.md)" attribution; now points to the existing `docs/compliance/operations/ADMIN_UI_SPEC.md` and states the append-after-telemetry/gating facts directly. Verified: spec file exists; `ADMIN_SECTIONS` in SidebarAdmin.tsx has exactly 13 entries.
- `ComplianceNav` doc: "(sidebar stays orchestrator-owned)" → "the sidebar does not link them" (verified: SidebarAdmin.tsx contains no compliance ids, so the hash jump strip is the actual mechanism).
- `AbuseReviewsSection` doc: "(D owns PATCH; F reads via this queue)" → factual read-only statement; verified the component offers no detail drawer or PATCH mutation.

### frontend/src/app/admin/components/complianceApi.ts (rewritten 2, removed 1)
- Module header: removed Agent E/Wave 3/F-contract jargon; full spec path (…/ADMIN_UI_SPEC.md §2, verified §2 is the Data layer section); query-key caution reworded as shared-with-invalidations contract.
- `CASE_STATUSES` doc: full spec path.
- Removed `// not JSON` inside the empty catch in `adminWrite` — restated the obvious.

### frontend/src/app/admin/page.tsx (rewritten 1)
- Compliance placement comment: removed "(Agent E, Wave 3)" and "Sidebar entries stay orchestrator-owned … until the sidebar diff lands"; now states the sidebar does not link compliance sections so `ComplianceNav` links the six hashes (verified against SidebarAdmin.tsx and the render at the page footer).

### frontend/src/app/api-keys/components/KeyEditDrawer.tsx (rewritten 2)
- Two decorative `// ----…` banner blocks replaced with plain single comments. The expiry-helper rationale (parity with KeyForm presets; drawer owns its copy) is preserved in prose.

### frontend/src/app/analytics/page.tsx (removed 9)
- Removed nine trivial JSX section-label comments (`{/* Insights */}`, `{/* KPI grid */}`, `{/* Spending */}`, `{/* Usage */}`, `{/* Tokens */}`, `{/* Performance */}`, `{/* Models */}`, `{/* Providers */}`, `{/* Conversations */}`) that only restated the following SectionCard titles. The file's pre-existing uncommitted changes were preserved; only these comment lines were removed (exact-match replacements, asserted count 1 each).

### frontend/src/app/admin/components/HealthPanel.tsx (added 1)
- JSDoc on exported `statusTone`: maps a backend status string to a display tone; unrecognized statuses render neutral (matches the OK/WARN/BAD lists + neutral fallback).

### frontend/src/app/agents/page.tsx (added 1)
- Comment on the agents list query: org context scopes by `owner_org_id`; personal scope (null) sends no owner filter (verified: `useAgents`/`listAgents` coalesce null → undefined).

## Reviewed, no change (54 files)
Existing comments in the admin chart stack, section components, format helpers, api-keys components (BudgetBar, ConfirmDialog, EndpointPermissions, IpRulesEditor, KeyAnalytics, KeyDetailsPanel, KeyForm, KeyLoggingField, KeyTable, ModelPermissionChips), agents dialogs/inspector/approvals/test-invoke, and analytics components were accurate, specific, and non-redundant, so they were kept verbatim. The eight Next.js `error.tsx`/`loading.tsx` shells (admin, agents, agents/[id], analytics) are trivial convention files; adding comments would be noise.

## NEEDS_INVESTIGATION
None.

## Suspected issues (noted, not modified)
None from comment review.

## Validation
- `git diff --check` on the 7 edited files: exit 0.
- Per-file `git diff` inspected: only comment/JSDoc lines changed; no executable lines, signatures, imports, or formatting touched. analytics/page.tsx diff also contains pre-existing uncommitted code changes that predate this batch and were left intact.
- `npx tsc --noEmit` in frontend/: exit 0, no errors.

---

## Batch `frontend-admin-2`

# frontend-admin-2 comment changelog

Batch: `frontend-admin-2` — 58 assigned files, all read in full individually.
Scope honored: comment/docstring lines only in assigned files; no executable
lines, imports, signatures, routes, strings, config, tests, docs, backend, or
rust touched. Displayed JSX/sample-code strings in docs pages are runtime
content and were left untouched.

Totals (from ledger): added 12 comment blocks, rewritten 31, removed 2.
Status counts: REVIEWED_NO_CHANGE 32, COMMENTS_REWRITTEN 20, COMMENTS_ADDED 5,
COMMENTS_REMOVED 1 (sum 58). Files changed: 26.

## Changed files

### frontend/src/app/api-keys/components/ModelPermissionsEditor.tsx (rewritten 1)
- Original (component TSDoc): provider-wide API rules preserved/editable.
- New: also states removed-model permissions are kept and listed separately
  until removed (matches the "Permissions for removed models" section).

### frontend/src/app/api-keys/components/NetworkPanel.tsx (rewritten 2)
- classifyClient/categorizeDevice had one-line summaries.
- Added priority-order semantics: vendor-SDK substrings win over generic
  markers; Mobile/Server patterns win over Desktop, browser fallback last.
  Reordering these checks changes grouping, so the order is now documented.

### frontend/src/app/api-keys/components/OrgKeyDetailsPanel.tsx (rewritten 1)
- Original modelItems doc claimed "(UUIDs + live names)"; code resolves no
  live names. Rewritten to the actual tolerant shapes normalized.

### frontend/src/app/api-keys/components/OrgKeyEditDrawer.tsx (added 2, rewritten 2)
- Bare-name object-row comment was wrong: it said "keep it as an unrestricted
  marker" while code `continue`s (drops the row). Rewritten, contrasting with
  bare string rows above which do emit a (null, null) permission.
- orgIpRulesToInput doc clarified: reads carry objects; keep allow/deny rows
  with string CIDR only.
- Added: select-all preserves provider-wide rows (not registry models).
- Added: section saves run via Promise.all — a failure may leave other
  sections applied; drawer stays open (onSaved not called) and retry
  resubmits the still-dirty form. No idempotency claim made.

### frontend/src/app/api-keys/components/OrgKeysPanel.tsx (added 1, rewritten 2)
- Gate/inventory docs referenced the removed "old operations tab" UI.
  Rewritten in present tense, gate facts and scope-separation facts kept.
- Added best-effort note: guardrail/logging attach after create toasts on
  failure but does not fail creation; raw secret still shown (mirrors the
  personal page's existing comment pattern; verified in handleCreate flow).

### frontend/src/app/api-keys/components/PolicyForm.tsx (rewritten 1)
- hasPolicyValues doc claimed "skip a needless PUT on create". Verified
  callers: KeyForm sends `policy: null` when false (single create request),
  OrgKeyEditDrawer sends `{}` when false (clears limits on edit). Rewritten.

### frontend/src/app/api-keys/components/RawKeyDialog.tsx (removed 1)
- Removed trivial JSX comment narrating header styling. The show-once /
  acknowledgement TSDoc (the security-relevant contract) is kept.

### frontend/src/app/api-keys/components/RoutingPanel.tsx (added 1, rewritten 1)
- Replaced opaque "GW-04 contract" shorthand with the concrete editable PUT
  fields (strategy/enabled/allow_user_override); pinned default model stays
  read-only here.
- Added null-state semantics: local null = untouched; fallbacks are saved
  config, then disabled / cost (also for locally-unknown saved strategy) /
  override allowed.

### frontend/src/app/api-keys/components/StatusPill.tsx (rewritten 1, removed 1)
- keyStatus doc claimed `cost` is "same reset window as max_budget_usd".
  Verified callers use different bases (personal table: fixed last-30d
  analytics from api-keys/page; org rows: spend on the row; KeyHealth:
  selected-range total). Rewritten to caller-supplied basis.
- Removed redundant fmtDate one-liner duplicating the block pass-through doc.

### analytics (BudgetBurnRate, BudgetGauge, DistributionDonut, EndpointDonut, InsightList, shared, stacked)
- BudgetBurnRate/BudgetGauge: documented that spend basis is the selected
  analytics range (verified KeyAnalytics passes range summary/timeseries),
  not lifetime spend in the current budget reset window.
- DistributionDonut: specified folding (max 7 slices = top 6 + Other).
- EndpointDonut: added why chat does not consume a gateway palette slot
  (color stability invariant, same as EndpointTrend's existing note).
- InsightList: added rankInsights doc (exact-name ranks, unknown=info,
  |delta_pct| tiebreak).
- shared parseBucket: doc said "UTC bucket label" but the function parses;
  rewritten. Internal naive-stamp-as-UTC comment kept.
- stacked useStackedSeries: added ranking basis (range sums, first-seen ties).

### frontend/src/app/api-keys/components/orgKeyStatus.ts (rewritten 1)
- Spend fallback doc abbreviated the third field as "total"; spelled out
  spend_usd / spend / total_spend_usd in code order.

### frontend/src/app/api-keys/page.tsx (rewritten 3)
- BUDGET_PRESET doc: now states the fixed last-30d basis applies to every
  budgeted key regardless of its budget_reset_days (was "rolling window used
  to compare...", which implied budget-window alignment).
- OrgApiKeysPage/entry docs: removed "old operations KeysTab" / "today's
  behavior" temporal references; gate facts (incl. Keys.Update) kept;
  entry doc now states keyed remount per org.

### frontend/src/app/docs/components/DocBlock.tsx (added 1)
- Added DocPage doc: nav is portalled into the layout sidebar slot via
  SidebarPanelPortal (verified portal semantics in that component).

### frontend/src/app/evals/page.tsx (rewritten 1)
- Org-scope comment claimed server filtering via org_id. Verified
  useEvalDatasets takes no org_id and listEvalDatasets sends none. Rewritten:
  org view renders rows as returned; personal view drops org-owned rows
  client-side.

### frontend/src/app/evals/[id]/page.tsx (added 1)
- File had zero comments. Added page doc covering: async scoring (run query
  polls to terminal per hooks/useEvals; results/failures have no polling
  interval), first-listed-run selection fallback, and whole-page unavailable
  state when dataset/items/runs reports evals unavailable.

### frontend/src/app/guardrails/components/GuardrailEditDrawer.tsx (rewritten 2)
- "(jev pattern)" shorthand replaced with per-evaluator-row credential
  storage; noted only openai_moderation rows expose rotation in the drawer.
- Drawer doc now covers credential rotation (validate first, server
  re-validates on save), matching existing inline save comment.

### frontend/src/app/guardrails/components/GuardrailFormDialog.tsx (added 2, rewritten 1)
- TargetPicker doc expanded: 100-row render cap and removable "Unknown
  target" rows for selected ids absent from items.
- Added: save re-validates every step (tabs only gate leaving current step).
- Added: create is two-phase (policy, then evaluator rows sequentially);
  evaluator failure leaves the policy created and a retry creates a new
  policy rather than editing it.

### frontend/src/app/guardrails/components/KeyGuardrailsSection.tsx (added 1)
- Documented attach+detach Promise.all failure keeps local selection (no
  invalidation) so the save can be retried.

### frontend/src/app/guardrails/components/TriggerHistoryPanel.tsx (added 1, rewritten 1)
- "Uncontrolled legacy mode" reworded to present-tense controlled/uncontrolled
  (hook disabled in controlled mode).
- Added: reason search filters only already-loaded pages (Load more fetches
  older events).

### frontend/src/app/guardrails/components/policyLogic.ts (rewritten 6)
- Scope field doc: "every request" → "workspace-wide" (matches wizard copy).
- buildPolicyPayload: documented empty-key-selection collapsing to global
  (wizard validation blocks it at save).
- draftFromPolicy: clarified sole-llm-primary case restores provider/model
  with toggle off (only a second llm row restores the escalation toggle).
- scopeSummary/evaluatorSummary: documented the Global/deterministic
  fallback assumptions (any global row or no rows → "Global"; no evaluator
  rows → "deterministic").
- matchTriggerReason: doc now lists all matched fields (category, action,
  reason, excerpts), not only reason/excerpt.
- Kept as accurate (verified): module header (field names; colocated
  __tests__ exist), GUARDRAIL_CATEGORIES equals backend
  guardrails/service.py CATEGORIES exactly, escalation/locked-policy docs.

## Reviewed, no change (32)
NumberField, SelectField, DailySpendHeatmap, EndpointTable, EndpointTrend,
KeyHealthSection, ModelCostEfficiency, ModelTable, ModelUsageTrend,
RangeSelector, RequestVolumeChart, SpendTrend, TokenTrend, TopModelsChart,
UsageOverview, api-keys error/loading, docs advanced/anthropic/
authentication/openai/index pages, DocsNav, docs error/loading, evals
error/loading, GuardrailsTable, TemplateGallery, guardrails error/loading,
guardrails page. Rationale per file is in the ledger notes (existing comments
verified against code/callers, or trivial Next boundaries / presentational
components needing no comment).

Notes on retained claims verified this run:
- SelectField header: no Popover file under frontend/src/components/ui.
- Error boundaries: installed Next docs (node_modules/next/dist/docs
  app/api-reference/file-conventions/error.md) list `retry` as the stable
  prop (v16.3.0) with `reset` retained — both spellings in this batch are
  valid; no defect.
- StatusPill date pass-throughs exist in frontend/src/lib/format.ts.
- policyLogic vitest coverage exists (guardrails/__tests__/guardrails.test.ts
  + components/__tests__/wizardScope.test.ts).

## Validation
- `git diff --check -- <batch files>` — clean.
- Diff audit: every +/- line in the batch diff is a comment line (verified by
  filtering diff lines); no executable lines changed. 26 files changed,
  112 insertions, 43 deletions (git diff --stat).
- `npx tsc --noEmit` in frontend/ — exit 0, no output.
- No tests run (comment-only mission; orchestrator runs suites). No vitest
  run needed: no executable change, and tsc passing validates syntax.

## Investigation items / suspected issues (NOT fixed — code out of comment scope)
1. DailySpendHeatmap: monthLabel derives from first bucket only, so multi-month
   ranges (30d/90d/custom) label with the first month only.
2. EndpointTable: Share column sortValue uses raw row.share while render uses
   endpointShare() fallback — when backend share is absent, sorting is a no-op.
3. RangeSelector Month shortcut builds local-calendar date bounds while bucket
   labels render UTC — boundary mismatch possible near midnight/month edges.
4. api-keys/page budget bars compare fixed last-30d spend against budgets with
   arbitrary reset days (basis mismatch; now documented, product decision).
5. GuardrailsTable exports timeAgo with no callers under frontend/src
   (providers page has its own local copy) — dead-export candidate.
6. evals/page has an unused `mut` binding; org datasets list sends no org_id
   (documented in comment now).
7. evals/[id]: useEvals results/failures query keys omit orgId while queryFn
   uses it — same run id across org/personal contexts can serve cached rows.
8. TokenTrend: kind bar widths divide by total tokens; if backend kind fields
   overlap (e.g. reasoning inside completion), segments can overflow — backend
   aggregation not verified here.
9. guardrails/page footer text claims API docs cover guardrails endpoints; the
   docs pages in this batch do not. Display copy, not a comment.
10. policyLogic buildReviewSummary emits display strings "Global — every
    request" / "Every key" (runtime copy, untouched); scopeSummary hides
    scoped rows when any global row exists (now documented in its doc).
11. NetworkPanel geo city counting keys on region:city without country —
    same-named region/city in different countries can merge counts.
12. GuardrailFormDialog two-phase create can duplicate a policy on retry after
    evaluator-create failure (now documented in comment).

---

## Batch `frontend-core`

# frontend-core — comment changelog

Batch: `frontend-core` (113 files). Model: Muse Ember 1.1 Free via `opencode-go/muse-ember-1.1-free#max` (orchestrator-selected; runtime exposes the same model identity).

Every assigned file was read in full individually. 105 files needed no change: existing TSDoc/inline comments were verified against the code (hooks/services/lib are unusually well documented in this repo; route `loading.tsx`/`error.tsx` files are uniform boilerplate where added comments would be noise). 8 files received minimal comment-only edits:

## Edited files

### frontend/next.config.mjs (rewritten: 1)
- Original purpose: scaffold placeholder `/* config options here */`.
- New purpose: explain the two real options — `output: "standalone"` is consumed by the Dockerfile `prod` target; `reactCompiler: true` enables React Compiler transforms.
- Reason: placeholder carried no information; verified against `frontend/Dockerfile` lines 7-12, 27-34.

### frontend/eslint.config.mjs (removed: 1)
- Original purpose: inner `// Default ignores of eslint-config-next:` above an explicit list, under an outer "Override default ignores" comment.
- New purpose: outer comment retained; inner duplicate removed.
- Reason: the inner comment restated the outer one and the list itself.

### frontend/src/app/layout.tsx (added: 1)
- Original purpose: none — the pre-hydration inline `<script>` in `<head>` (theme/accent/animations from localStorage) was unexplained.
- New purpose: JSX comment stating it applies the persisted theme (incl. merged black mode), accent palette, and animation preference before first paint to avoid a wrong-theme flash.
- Reason: dense minified bootstrap is the classic non-obvious "why"; verified against the script body and `lib/glass.ts`/`lib/accent.ts` storage keys (`tollma-glass`, `tollma-accent-vars`, `tollma-accent`, `tollma-animations`).

### frontend/src/lib/glass.ts (removed: 1)
- Original purpose: `// Dark IS the deep-black palette (former separate "black" mode merged in).` directly under a longer comment making the same point about `.dark`.
- New purpose: longer comment retained; duplicate removed.
- Reason: exact duplication three lines apart.

### frontend/src/services/knowledge.ts (rewritten: 1)
- Original purpose: two consecutive header paragraphs stating the same lifecycle sentence twice (contracts §4, then backend schemas).
- New purpose: one merged paragraph citing both sources once.
- Reason: verbatim duplication in the module docblock; lifecycle facts verified unchanged.

### frontend/src/services/prompts.ts (rewritten: 1)
- Original purpose: `PROPOSED backend (V2 Phase 3): these routes 404 until the backend lands.`
- New purpose: 404 means route absent or row oracle-hidden; degradation contract unchanged.
- Reason: outdated — backend router exists (`backend/src/tollms/api/prompts/router.py`, prefix `/api/v1/prompts`, verified by reading it).

### frontend/src/services/trust.ts (rewritten: 1)
- Original purpose: claimed the Wave 3 backend 500s on `reaccept-required` (`needs_reaccept` AttributeError, reported to orchestrator).
- New purpose: keeps the caller contract only — any failure reads as "unknown", banner hidden, never throws.
- Reason: stale bug report — backend route + `needs_reaccept` service exist (`backend/src/tollms/api/legal/router.py:55`, `service.py:217`, verified by grep). Pre-existing uncommitted `signupWithAge` changes in this file were preserved untouched.

### frontend/src/services/api.ts (removed: 1)
- Original purpose: trailing `// httpOnly session cookies` on the `credentials` line in `withRefresh`, three lines below the full "Cookie-only…" comment for the same fetch.
- New purpose: full comment retained; trailing duplicate removed.
- Reason: duplication within one fetch options block. Pre-existing uncommitted hunks (active-generation typing, `SignupAccepted`) preserved untouched.

## Counts
- Files assigned/read: 113 / 113
- REVIEWED_NO_CHANGE: 105 · COMMENTS_REWRITTEN: 4 · COMMENTS_REMOVED: 3 · COMMENTS_ADDED: 1 · NEEDS_INVESTIGATION: 0
- Comments added 1 · rewritten 4 · removed 3 (ledger totals)

## Validation
- `git diff` inspected for all 8 edited files: only comment lines changed by this batch; pre-existing uncommitted hunks in `api.ts`/`trust.ts` intact and disjoint.
- `git diff --check` on the 8 files: clean.
- `npx tsc --noEmit` in `frontend/`: exit 2, but all 62 errors are in `src/app/components/chat/BenchmarksDrawer.tsx` — not in this batch and untouched here (file carries independent working-tree modifications). None of the 8 edited files produce errors. Per instructions, unrelated errors were not fixed.

## Investigation items
- None requiring `NEEDS_INVESTIGATION` status. `TOLLMA_V2_API_CONTRACTS.md` references in `evals.ts`/`knowledge.ts`/`memory.ts`/`prompts.ts`/`traces.ts` verified: file exists at repo root.

## Suspected issues (noted only; no code changed — out of comment scope)
- `frontend/src/app/globals.css` defines overlapping global `::-webkit-scrollbar` rules twice (lines ~276-300 and ~398-412). Executable CSS duplication; left untouched.
- Milestone-prefixed section comments ("Phase B:", "Phase 7:", "Wave 3:") remain in several services/hooks (e.g. `orgs.ts`, `api.ts` settings block, `promptLogs.ts`). They are accurate section dividers whose following sentences carry the real information; stripping labels file-by-file would be churn without accuracy gain, so they were left as-is.

---

## Batch `frontend-pages-1`

# frontend-pages-1 — Comment Changelog

Batch: `frontend-pages-1` (56 files). Model: Muse Ember 1.1 Free (`opencode-go/muse-ember-1.1-free#max`, orchestrator-selected; runtime exposes this identity in-session).

## Counts summary

- Files assigned / read in full: 56 / 56
- REVIEWED_NO_CHANGE: 26
- COMMENTS_ADDED: 12
- COMMENTS_REMOVED: 10
- COMMENTS_REWRITTEN: 7
- NEEDS_INVESTIGATION: 1
- Comment blocks added: 20 · rewritten: 7 · removed: 42
- Ledger: `/tmp/opencode/comment-reviews/frontend-pages-1.jsonl` (56 entries, batch order, no duplicates/omissions)

## Validation

- `git diff --check -- <batch files>` — clean (no output).
- Non-comment-token audit: `git diff -U0` over all batch files except the pre-existing
  `frontend/src/app/knowledge/page.tsx` contains zero added/removed non-comment lines
  (all changed lines are `//`, `/* */`, `*`, or `{/* */}` comment lines).
  All non-comment lines in the full diff belong to the pre-existing uncommitted
  knowledge/page.tsx embedding-model picker rework, which was preserved untouched.
- `npx tsc --noEmit` in `frontend/` — passes (exit 0) after fixing one JSX-comment
  placement introduced mid-batch in BenchmarksDrawer (comment moved to a `//` line;
  no executable lines changed).
- `git status` before edits showed only `frontend/src/app/knowledge/page.tsx` modified
  (pre-existing); that file received no edits from this batch.

## Notable changes (original purpose → new purpose → reason)

### Rewrites / corrections

- `frontend/src/app/components/chat/compact.ts` — The docstring describing
  `describeCompactFailure`'s 422 fallback policy sat directly above `isConfigError`,
  where it mis-attached to the wrong function. Moved verbatim to above
  `describeCompactFailure`; `isConfigError` keeps its own 422-disambiguation doc.
- `frontend/src/app/components/thinkBlocks.ts` — Backend reference corrected from the
  nonexistent `services/gateway/adapters/base.py` to the verified
  `backend/src/tollms/services/adapters/base.py` (`THINK_OPEN`/`THINK_CLOSE`, grep-confirmed).
- `frontend/src/app/components/chat/ReasoningControl.tsx` — Opening TSDoc claimed the
  component "renders nothing when the control is null", but its prop type is
  `NonNullable<ReasoningControlConfig>`; rewrote to state callers must gate on
  `caps.reasoningControl`.
- `frontend/src/app/knowledge/[id]/components/RetrievalConfigEditor.tsx` — Expanded the
  one-line TSDoc: save is blocked unless `parseRetrievalConfig` accepts the JSON;
  chunking changes affect future documents only.
- `frontend/src/app/organizations/components/MemberAnalyticsSection.tsx` — Terse
  "Backend landing in parallel" 404 comment rewritten to cite `useMemberAnalytics`
  semantics (404 while backend lands → honest empty state). Verified against
  `frontend/src/hooks/useOrgs.ts:214-215`.
- `frontend/src/app/components/chat/message/MessageHistoryDialog.tsx` — TSDoc expanded:
  default diff base is the previous version when no comparison target is picked
  (`versions[versions.length - 2]`).
- `frontend/src/app/components/chat/chatKeyStore.ts` — `problem` doc expanded and
  `problemAt` documented; noted `partialize` persists only `keyId` so denials are
  transient across reloads (composer re-validates the key on load).

### Additions where the code carried none / insufficient context

- `frontend/src/app/components/chat/BenchmarksDrawer.tsx` (was 0 comments) — Component
  TSDoc: org/personal scope follows the org store context; formatting/labels live in
  `benchmarkLogic.ts`; 404 = benchmark service not enabled (honest unavailable state).
  Inline note: pin checkbox `stopPropagation` prevents row-click opening run detail.
- `frontend/src/app/knowledge/[id]/components/DocumentsPanel.tsx` (was 0) — TSDoc:
  upload queues a server ingest job (`uploaded → extracting → chunking → embedding →
  ready/failed` per `statusVariant`); `validateKbFile` is a client pre-check only.
  Inline note on clearing the file input so same-file re-pick fires `onChange`.
- `frontend/src/app/knowledge/[id]/components/MigrationPanel.tsx` (was 0) — TSDoc:
  lifecycle (dual-write/backfill → cutover pin flip → rollback → retire); panel gates
  only on UUID shape + pending mutation — state/validation gating is server-enforced.
- `frontend/src/app/organizations/components/InviteModal.tsx` (was 0) — TSDoc:
  edit→review→send flow; picker delegation constraint verified in
  `PermissionSetPicker.tsx:30` (non-root sees only sets fully within own permissions);
  email trimmed for display, lowercased on submit.
- `frontend/src/app/components/chat/hooks/useModelCapabilities.ts` (was 0) — TSDoc for
  memoized model+capability resolution and unknown-model behavior.
- `frontend/src/app/components/chat/AttachmentPicker.tsx` — Why `e.target.value = ""`
  after a pick (otherwise re-picking the same file fires no `onChange`).
- `frontend/src/app/components/chat/reasoning/ReasoningPanel.tsx` — Live 250 ms timer
  purpose/precedence and the 80 px stick-to-bottom auto-scroll threshold.
- `frontend/src/app/components/MessageView.tsx` — `modelById` precedence for header
  names (registry wins, key rows fill gaps), explicitly unlike `buildScopedModels`.
- `frontend/src/app/components/ResponseMarkdown.tsx` — TSDoc for exported `extractText`.
- `frontend/src/app/components/ChatSettingsPanel.tsx` — `INTELLIGENCE_MIN/MAX/DEFAULT_WIDTH`
  are persisted-preference clamps; rendered in-flow width is capped separately (380 px/30vw).
- `frontend/src/app/components/chat/ModelSelectorMenu.tsx` — `_keys` prop intentionally
  unused; grouping derives from `keyEntries`.
- `frontend/src/app/components/MermaidBlock.tsx` — TSDoc: dynamic import keeps mermaid
  out of the initial bundle; `cancelled` flag drops stale renders; errors fall back to
  the code view.
- `frontend/src/app/organizations/components/OrgAnalyticsDashboard.tsx` — `Ext` type is a
  tolerant reader over renamed/legacy analytics fields (canonical names first).
- `frontend/src/app/organizations/components/OrgBudgetCard.tsx` — `capOf` alias precedence
  (`max_spend → max_budget_usd → cap`); null/empty cap = unlimited.
- `frontend/src/app/components/chat/tools/ToolCall.tsx` — `durationMs` documented as
  accepted-but-not-rendered.

### Removals (42 blocks)

Trivial JSX section labels that merely restate the adjacent markup, and comments
restating the next executable line:

- ChatHeader.tsx (7), ChatSettingsPanel.tsx (12 numbered/section JSX labels),
  ChatWorkspace.tsx (5 render-root landmarks), ChatComposer.tsx (4 restating comments),
  ModelSelectorMenu.tsx (3), ReasoningSelector.tsx (2), ResponseMarkdown.tsx (2),
  MermaidBlock.tsx (2), MediaGenerationSkeleton.tsx (3), MediaViewer.tsx (1),
  OrgContextSidebar.tsx (1).

Kept everywhere: comments explaining why (stream ownership/recovery in ChatWorkspace,
key-gating windows in ChatComposer, CSP/sandbox policy in HtmlPreview, scroll
containers in ModelSelectorMenu, portal geometry in ReasoningSelector, etc.).

## NEEDS_INVESTIGATION / suspected issues (code NOT modified)

1. `frontend/src/app/organizations/components/OrgMembersTable.tsx` — `isRoot` and
   `myPermissions` props are destructured, then explicitly voided unused
   (`void isRoot; void myPermissions;`, ~lines 177–178). The `[id]/page.tsx` caller
   passes both, and `MemberDetailDrawer`/`AssignSetsDialog` do not receive them, so
   the assign flow currently has no client-side delegation filter in this table.
   Intent (contract parity for a future filter vs dead props) is unclear — orchestrator
   decision needed; no comment was added asserting a purpose.
2. `frontend/src/app/components/chat/tools/ToolCall.tsx` — `durationMs` is in
   `ToolCallProps` but `ToolCallInner` never destructures/renders it and the memo
   comparator ignores it; no caller in `frontend/src` passes it (metadata
   `tool_calls` rows could carry it). Comment added states only the factual
   "accepted but not rendered"; whether to render it or drop the prop is a code decision.
3. `frontend/src/app/components/chat/ModelSelectorMenu.tsx` — `keys` prop unused
   (`_keys`); commented factually as caller-symmetry. If the prop is vestigial it can
   be removed from the contract in a separate code change.

No files were left unread; no ledger entries were fabricated. The 26 REVIEWED_NO_CHANGE
files already carried accurate, non-trivial commentary (or are trivial loading/error
fallbacks where a comment would be noise).

---

## Batch `frontend-pages-2`

# frontend-pages-2 — comment changelog

Batch: 65 files (organizations, prompt-logs, prompts, providers, settings, tools, trust).
Totals: 8 added, 21 rewritten, 31 removed across 23 changed files; 42 files reviewed with no change.

## Added

| File | Purpose of new comment | Reason |
|---|---|---|
| organizations/components/OrgTeamsTable.tsx | Activity feed filters the org audit log client-side by team id/name substring over action+target JSON; can over-match when one team's name contains another's | The heuristic is invisible from the code alone; false-positive behavior is a real edge case |
| prompts/components/Playground.tsx | Variable inputs follow the render/test version pick, else Compare A | Explains the `renderVersion \|\| aVersion` coupling in `active` |
| providers/components/ModelForm.tsx | Repository import never downgrades a specialized (non-chat) primary endpoint to chat_completions | The `isSpecialized` guard's invariant is non-obvious |
| providers/fields.ts | `endpointCategory` fallback: unresolvable-with-value -> "other", no endpoint -> "chat" | Fallback branches are not self-evident |
| settings/components/CreateOrgModal.tsx | Caller-supplied `onCreate`; fields reset/close only on success; creator becomes org root | Exported dialog had no doc; contract lives in the caller |
| settings/components/JoinModal.tsx | 2+ char search, caller-supplied join request, approver review, close-on-success | Exported dialog had no doc |
| tools/components/McpSection.tsx | Scope prop semantics, secret by id only, Discover registers/binds nothing | Undocumented exported section; read-only discovery is a key safety fact |
| tools/components/RegistrySection.tsx | Scope semantics; kind/schema fixed at creation (edit patches name/risk/approval); credential binding stores secret id only | Undocumented exported section; edit-scope narrowing is invisible without reading submit() |

## Rewritten

| File | Original purpose | New purpose | Reason |
|---|---|---|---|
| providers/fields.ts (1) | Shorthand `// credential field name -> {...}` | Full-sentence field-type note | Unexplained shorthand |
| settings/components/AgeConfirmBanner.tsx (1) | "F3 one-click…" | "One-click…" | Wave code explains nothing to a reader |
| settings/components/CookiesSection.tsx (1) | "…no backend, F4 categories" | "…no backend" | Wave code removed |
| settings/components/DangerZoneSection.tsx (2) | "Phase 7 re-auth copy: mirrors Phase 6…"; "Phase 6 parity:…" | "Account-deletion re-auth copy (mirrors email-change shapes in ProfileSection)"; tag stripped | Phase tags are rollout history, not meaning |
| settings/components/PrivacyConsentsSection.tsx (1) | "F4 consent toggles" | "Consent toggles" | Wave code removed |
| settings/components/ProfileSection.tsx (8) | Eight "Phase 6:"-prefixed email-change comments | Same text without the tag | Tags added no information |
| settings/components/RetentionSection.tsx (1) | "F9 personal retention controls" | "Personal retention controls" | Wave code removed |
| settings/page.tsx (1) | Listed five sections; order "follows SETTINGS_SECTIONS…(providers removed)" | One card per section in SETTINGS_SECTIONS order; hash is source of truth; embeddings card admin-only | List was outdated (page now has 12 cards); verified against SidebarSettings + page code |
| trust/disclosure/page.tsx (2) | "until Agent F confirms…(Wave 3)"; ponytail line naming Agent F | "until the canonical contact is confirmed"; ponytail marker kept, agent reference dropped | Agent/wave references are not durable documentation |
| trust/page.tsx (1) | "the four Wave 2 surfaces" | "the four trust surfaces" | Wave code removed |
| trust/security/page.tsx (1) | "the F8 provider-policy registry renders live rows when D's API lands" | "renders live rows when published" | F-code + unnamed-owner shorthand removed |
| trust/subprocessors/page.tsx (1) | "Subprocessor registry (F10 public shape only)" | "Subprocessor registry (public shape only)" | Wave code removed |

## Removed

| File | Count | Reason |
|---|---|---|
| providers/components/ModelDetailDrawer.tsx | 6 | JSX labels ("Section: Identity", "Description", …) repeated the adjacent visible headings verbatim |
| providers/components/RegisterModelDrawer.tsx | 5 | Step/nav JSX labels duplicated STEPS labels and reg-step-* testids |
| providers/page.tsx | 15 | Panel/section JSX labels duplicated headings/testids; intent-bearing comments kept (toolbar scope, breaker dual-visibility, scope gating, deep-link) |
| settings/components/embeddings/EmbeddingServiceSection.tsx | 5 | JSX labels duplicated adjacent headings; kept the KB-pins semantics note, which adds information |

## Reviewed, no change (42 files)

Most files already carried accurate, substantive comments (promptLogLogic.ts,
PromptLogsSettings.tsx, ProviderWizardModal.tsx, SecretsSection.tsx,
PermissionSetPicker.tsx, auditDescriptions.ts, CapabilitySections.tsx, etc.) and
were left untouched. All eight `loading.tsx` files and seven `error.tsx` files are
identical thin boilerplate — a per-file comment would be pure noise.

## Validation

- `git diff --check` — exit 0.
- Scoped diff audit (all 65 batch files): every changed line is a comment line;
  0 non-comment lines changed. 23 files changed, all within the batch list.
- `npx tsc --noEmit` in frontend/: first run exited 2 with syntax errors in
  `src/app/components/chat/BenchmarksDrawer.tsx` (outside this batch, concurrently
  modified by another batch); re-run exited 0 with zero errors, including zero in
  batch files. Log: /tmp/opencode/tsc-frontend-pages-2.log (empty on final run).

## Investigation items

- None requiring NEEDS_INVESTIGATION. Every added/rewritten claim was verified
  against the file's own code (and SidebarSettings for the settings/page rewrite).

## Suspected issues (noted, not fixed — comment-only mission)

- tools/components/RegistrySection.tsx: the edit form still renders the
  "Arguments schema (JSON)" textarea, but the edit submit path patches only
  name/risk/approval — schema edits in edit mode are silently ignored.
- organizations/components/OrgTeamsTable.tsx: created-date sort comparator
  `(a.created_at < b.created_at ? -1 : 1)` never returns 0 for equal timestamps
  (harmless for distinct values; noted only).

---

## Batch `frontend-ui`

# frontend-ui comment changelog

Batch: `frontend-ui` (98 files). Model: Muse Ember 1.1 Free, opencode-go/muse-ember-1.1-free#max (as selected by orchestrator).
Scope: comment/docstring lines only in assigned files. No executable lines, signatures, imports, or formatting outside comment blocks changed by this batch. Pre-existing uncommitted code changes in `Sidebar.tsx`, `AuthCard.tsx`, and `GlassToaster.tsx` were preserved untouched.

## Counts

- Files assigned / read / ledgered: 98 / 98 / 98
- REVIEWED_NO_CHANGE: 67
- COMMENTS_REWRITTEN: 11
- COMMENTS_REMOVED: 11
- COMMENTS_ADDED: 9
- NEEDS_INVESTIGATION: 0
- Comment blocks added: 11, rewritten: 18, removed: 57

## Rewrites (original purpose -> new purpose, reason)

- `frontend/src/components/Sidebar/Sidebar.tsx` — header claimed "personal nav always + collapsible org group" (stale; code renders org nav INSTEAD of personal, flat, hidden on /admin) -> accurate layout description. Peek comment claimed 1s hide delay (code: 150ms in `schedulePeekClose`) -> 150ms grace wording. Also removed duplicate contradictory JSX comment above the same nav block and trivial `// Resizing state`.
- `frontend/src/components/Sidebar/SidebarHeader.tsx` — glass-engine comment mentioned studio-only "black" mode -> removed clause. `GlassAppearance` is `light | dark` only; `frontend/src/lib/glass.ts` states the former black mode merged into dark.
- `frontend/src/components/Sidebar/SidebarOrgNav.tsx` — ITEMS doc duplicated the SidebarOrgNav component doc -> shortened to a pointer to `UNIFIED_HREF` + component doc. Component doc unified-page list omitted Guardrails/Prompts/Knowledge/Memory/Evals/Traces/Prompt Logs -> completed to match `UNIFIED_HREF` keys. Added fail-closed note on the detail-error Overview-only fallback.
- `frontend/src/components/Sidebar/WorkspaceMenu.tsx` — `destinationFor` doc scope-shared list omitted `/guardrails`, `/prompt-logs` present in code -> list completed.
- `frontend/src/components/GuardrailPicker.tsx` — header phrase "Never rotates keys" was unexplained/misleading -> rewritten to the actual contract (inherited read-only; mandatory checked+disabled; onToggle-only, caller submits).
- `frontend/src/components/ui/CardGrid.tsx` — doc said `xl:3/4` (code: `xl:grid-cols-3`) -> corrected to `xl:3`.
- `frontend/src/components/ui/ConfirmDialog.tsx` — header claimed to replace "the two page-level duplicates" (the `@/app/api-keys/components/ConfirmDialog` is still imported by SidebarConversations and WorkspaceLoggingSection) -> now states only the shared contract.
- `frontend/src/components/ui/DataTable.tsx` — `emptyLabel` doc described compact density (duplicating `compact`'s doc) -> rewritten as the empty-state text override falling back to `emptyMessage` (matches both empty render branches).
- `frontend/src/components/ui/DeletionWarningScreen.tsx` — `daysRemainingUntil` doc said "whole days left, floored at 0" while code uses `Math.ceil` -> now says ceiled whole days (partial day counts full), floored at 0.
- `frontend/src/types/trust.ts` — header carried agent/wave codenames and a bare `ADMIN_UI_SPEC.md` -> codenames dropped; reference pointed to existing `docs/compliance/operations/ADMIN_UI_SPEC.md`; same fix on the admin-compliance section line.
- `frontend/src/components/trust/LegalSeed.ts` — "(Agent E, Wave 3)" / "E-side" codenames -> "client-side" wording in module header and `decorateLegalDocument` doc.
- `frontend/src/components/auth/AuthCard.tsx` (rewritten parts) — stripped "(Phase 9)", "F3:", "(Phase B)" codename tags from OAuth-denial, age-gate, and invite-binding comments; technical content kept.

## Additions (purpose)

- `frontend/src/store/settings.ts` — why `setAccent` retains `accentColor` across preset switches (custom hex restores on re-selection).
- `frontend/src/components/ai-elements/reasoning.tsx` — streaming lifecycle of `Reasoning`: auto-open/auto-close-once semantics and wall-clock duration vs controlled `duration` prop. Previously uncommented non-obvious effects.
- `frontend/src/components/ai-elements/context.tsx` — `usedTokens` fallback aggregates all supplied usage buckets.
- `frontend/src/components/ai-elements/message.tsx` — `MessageBranchContent` keeps all branches mounted (inactive `hidden`) to preserve per-branch state/scroll; registration via effect.
- `frontend/src/components/ai-elements/prompt-input.tsx` — TSDoc for `handlePromptKeydown`: true-means-submitted contract, Enter vs Ctrl/Meta+Enter in send vs newline mode, IME-composition guard.
- `frontend/src/components/ai-elements/carousel.tsx` — modulo wrap-around in `scrollTo`.
- `frontend/src/components/charts/palette.ts` — `WEEKDAYS` indexed by `Date.getDay()` (0=Sunday), matching backend numbering (cf. Heatmap `DAY_ORDER` comment).
- `frontend/src/components/ui/ProviderLogo.tsx` — adjust-state-during-render reset of the image fallback attempt when `logoUrl` changes.
- `frontend/src/types/catalog.ts` — module header: catalog rows are not registered providers; `gateway_supported` = has gateway family (gateway-routable); active unsupported = catalog-only. Verified in `backend/src/tollms/api/catalog/service.py` and `services/model_repository/sync.py`.
- `frontend/src/types/orgs.ts` — module header: alias fields per value (`by_model`/`models`, `max_spend`/`max_budget_usd`/`cap`, spend variants) consumed via `??` chains; verified in `OrgAnalyticsDashboard.tsx`, `OrgBudgetCard.tsx`, `OrgKeysPanel.tsx`, `orgKeyStatus.ts`.

## Removals (purpose -> reason: redundant/noisy)

- Banner separator blocks restating structure (`// ===== ... =====`): `ai-elements/attachments.tsx` (8), `ai-elements/prompt-input.tsx` (6).
- `// --- shadcn/ui ... ---` banner lines restating the next export name: `ui/primitives.tsx` (9). Kept the substantive comments there (GhostButton removal rationale, Select client-boundary note, surface props, Dialog containing-block warning).
- Trivial JSX section labels restating the immediately following heading/element (`{/* Header */}`, `{/* Content */}`, `{/* Session */}`, etc.): `SidebarConversations.tsx` (5), `SidebarProviders.tsx` (2), `ThemeStudio.tsx` (5), `AppShell.tsx` (3), `CommandPalette.tsx` (5; kept the Recent Conversations one because it states the hidden-while-searching condition), `DetailPanel.tsx` (2), `AuthCard.tsx` (7 incl. FORM/BRAND SIDE banners and Header/Form labels).
- `AuthCard.tsx` — `// Login form state` / `// Signup form state` restating the following variable names (2).
- `Sidebar.tsx` — `// Resizing state` (1).
- `types/index.ts` — duplicated first line of the `ChatKeyProblem` doc comment (1).

## Reviewed, no change (67)

All remaining files were read in full. Notable already-accurate comment sets kept as-is: `Shell.tsx`, `AppShell.tsx` ScopeSync note, `SidebarConversations.tsx` windowing/draft/delete logic, `SidebarPanelPortal.tsx`, `Select.tsx`, `DetailPanel.tsx` portal/focus-trap rationale, `proxy.ts`, stores `auth.ts`/`chat.ts`/`org.ts`/`glass.ts`, `types/admin.ts`, `types/apiKeys.ts`, `types/budgets.ts`, `charts/*` (except palette), most `ai-elements/*` primitives, and the small presentational ui components (no comment needed over trivial JSX).

## Validation

- `git diff` inspected for all 31 edited files: changes are comment lines only (exact-match replacements asserted count==expected per edit). Non-comment lines appearing in `git diff` for `Sidebar.tsx`/`AuthCard.tsx`/`GlassToaster.tsx` are pre-existing uncommitted code changes, preserved untouched.
- `npx tsc --noEmit` in `frontend/`: exit 0, no output.
- `git diff --check` over the batch file list: clean.
- No tests run (comment-only change; tsc gate per mission instructions). No vitest run — mission bounds specified tsc; orchestrator owns full validation.

## Investigation items / suspected issues (not modified; code changes out of scope)

- `frontend/src/components/ai-elements/conversation.tsx` is fine; no item. `frontend/src/components/charts/AreaChart.tsx:183` — brush render condition `Math.abs(brush.to - brush.from) >= 0` is always true (renders a zero-width rect on plain click-drag start). Harmless visually; flagged only.
- `frontend/src/components/trust/LegalDocViewer.tsx:107-110` — unavailable-branch UI copy says acceptance recording is unavailable "until the legal registry API lands (orchestrator, Wave 3)", while `services/trust` accept/list calls exist in the same file. Runtime string, not a comment: left untouched per scope; copy may be stale.
- `frontend/src/components/GuardrailPicker.tsx:35` — long existing JSX comment claims provider-scoped inheritance is "retained backend as targeting refinement"; backend behavior not verified in this batch, comment preserved unchanged.
- `frontend/src/components/charts/Sparkline.tsx:22` — gradient id derives from first value/length/width only; two sparklines sharing those could collide ids. Code issue, not commented (no behavior claim added).
- Duplicate ConfirmDialog implementations remain (`ui/ConfirmDialog.tsx` vs `app/api-keys/components/ConfirmDialog.tsx` imported by SidebarConversations/WorkspaceLoggingSection); noted in the ConfirmDialog rewrite, migration not attempted (comment-only scope).
- NEEDS_INVESTIGATION ledger status: none.

---

## Batch `general-landing`

# general-landing — comment changelog

Batch: `general-landing` (38 files). Model/variant: orchestrator selected
`opencode-go/muse-ember-1.1-free#max` (Muse Ember 1.1 Free, max effort); runtime
exposes that model identity.
Scope: comment/docstring lines only in assigned `landing/**` files. No executable
lines, imports, signatures, config values, tests, or docs changed.

## Counts

- Files assigned: 38. Files truly read (full file): 38.
- REVIEWED_NO_CHANGE: 25
- COMMENTS_REWRITTEN: 11
- COMMENTS_REMOVED: 2
- COMMENTS_ADDED: 0; NEEDS_INVESTIGATION: 0
- Totals: added 0, rewritten 13, removed 11 (comment blocks).

## Changes (file — original purpose → new purpose — reason)

1. `landing/scripts/sync-models-dev.mjs` (rewritten x2)
   - Logo URL comment said branch `main` → now `dev`, matching `LOGO_URL` (lines 19–20) and the snapshot `logos` URL (tree/dev). Reason: stale branch claim.
   - `MAP` comment ("as like now" shorthand) → precise mapped/unmapped fallback semantics (adapter name/API vs models.dev name/endpoint, `tollmaId: null`). Reason: vague shorthand; verified in `solutions.tsx` WALL_ITEMS fallback chain.
2. `landing/src/app/globals.css` (removed x4)
   - Removed three "tokens live in ./tokens.css" pointer comments (already stated in `tokens.css` header as single source of truth). Reason: redundant duplication.
   - Removed island `-light` variant note: no `.nav-link-light` rule is defined by this comment's context in globals.css (nav defines `.nav-link-light::after` inline in `nav.tsx` style block). Reason: stale/misplaced.
3. `landing/src/components/sections/brand/provider-marks.tsx` (rewritten x1)
   - Header claimed Google mark official fills → removed Google; file contains only OpenAI + Anthropic SVG marks (Google G is a PNG imported in `solutions.tsx`). Reason: inaccurate scope.
4. `landing/src/components/sections/closing.tsx` (rewritten x1, removed x1)
   - Wordmark parallax comment referenced commit `76b8e1e` → provenance dropped. Reason: opaque hash adds no reader value.
   - Removed duplicate "R11 wordmark rise" block above `Footer` restating the `useWordmarkParallax` comment directly above it. Reason: duplicated documentation.
5. `landing/src/components/sections/dashboard-stack.tsx` (rewritten x1, removed x1)
   - Header said an IntersectionObserver mirrors the topmost window → corrected to rAF-throttled scroll/resize listener (effect at lines 461–501; no IO in file). Reason: inaccurate mechanism.
   - Removed static-branch comment repeating the `static_` definition comment. Reason: duplicate.
6. `landing/src/components/sections/hero.tsx` (rewritten x1)
   - Header described dashboard-card pointer-tilt/glare/scroll-flatten → replaced with DashboardStack static-list vs pinned-ScrollStack behavior (Hero implements none of tilt/glare/flatten; `usePointerTilt` is used in `get-started.tsx`). Reason: stale/absent feature claim.
7. `landing/src/components/sections/marquee.tsx` (rewritten x1)
   - Header claimed pause on hover AND keyboard focus → corrected to in-view gating (`data-playing` from `useInViewToggle`) + hover pause per `globals.css` (`.marquee[data-playing="true"]:hover`). No focus pause exists; items are non-focusable spans. Reason: unsupported a11y behavior claim.
8. `landing/src/components/sections/outcomes.tsx` (removed x4)
   - Removed stray "No unverified-figures flag" fragment and three trivial JSX comments (Left/Right/Arrows) restating visible layout. Reason: noise/no information. Substantive scroll-driver and suppress-flag comments kept.
9. `landing/src/components/sections/platform.tsx` (rewritten x2, removed x1)
   - Removed duplicated arrowhead sentence in header (stated twice). Reason: duplicate.
   - Camera JSDoc referenced `R9_LOG.md` → reference dropped (file not found anywhere in repo). Reason: nonexistent doc path.
   - "Titles scale as S^0.3, body constant" comment → corrected to no counter-scale (`kT = kS = 1`, matching `applyTextScale(1, 1)` call sites), packets counter-scale via `pktK`, arrowheads fixed-size. Reason: comment contradicted code.
10. `landing/src/components/sections/solutions.tsx` (rewritten x1)
    - Endpoint-line comment ("as like now") → exact fallback chain `adapter?.api ?? p.api ?? \`${p.models} models\``, matching code. Reason: vague shorthand.
11. `landing/src/components/ui/icons.tsx` (rewritten x1)
    - Header "1.6 stroke" → "1.7 stroke", matching `strokeWidth: 1.7` in `svg()`. Reason: numeric mismatch.
12. `landing/src/lib/animations/index.tsx` (rewritten x1)
    - Removed `options.animateTo` JSDoc sentence: `useRevealOnScroll` options type is `{threshold?, staggerMs?, y?}` only. Reason: documented nonexistent option.
13. `landing/src/lib/site.ts` (rewritten x1)
    - `PROVIDERS` JSDoc path `services/gateway/adapters/` → verified `backend/src/tollms/services/adapters/`. Reason: wrong path.

## Validation

- `git diff --check -- landing/` — clean (no whitespace errors).
- `git diff -- <all 38 assigned files>` — inspected: 13 files changed, every
  +/- line is inside a comment/docstring/CSS comment; zero executable lines,
  imports, signatures, class strings, or config values changed.
  Stat: 13 files, 25 insertions, 46 deletions (comment lines only).
- `node --check landing/scripts/sync-models-dev.mjs` — OK.
- `node --check landing/scripts/reconcile-dashboard.mjs` — OK (unchanged file).
- TS/TSX compile check not run: mission TS validation targets `frontend/`
  (not edited; edits are landing-only and comment-only). No new files created
  in repo.
- Pre-existing uncommitted changes: none in `landing/` before edits
  (`git status --porcelain -- landing/` was clean at start).

## Investigation items / suspected issues (code NOT modified per mission)

- `landing/scripts/reconcile-dashboard.mjs:35` asserts
  `PAGES.join("|") === "Overview|Providers|API Keys|Guardrails|Request Logs|Analytics"`
  (6 pages), but `landing/src/data/dashboard.ts:31-35` `PAGES` contains only
  3 pages (Overview, Providers, API Keys). The reconcile script would fail
  `pages.order` as-is unless PAGES is restored to six or the script updated.
  `dashboard-stack.tsx` still defines Guardrails/Logs/Analytics bodies in
  `BODIES` but renders only `PAGES`. Flagged here; dashboard.ts comments
  themselves are accurate, so no comment edit made.
- No NEEDS_INVESTIGATION ledger entries: every other comment claim was
  verifiable from source in-batch or by adjacent-file checks recorded above.

---

## Batch `general-platform`

# Comment changelog — batch `general-platform`

54 files assigned, 54 read in full, 54 ledger entries
(`/tmp/opencode/comment-reviews/general-platform.jsonl`).

Totals: added 0, rewritten 9, removed 0. Files changed: 7.
Files reviewed with no change: 47. NEEDS_INVESTIGATION: none.

## Rewritten comments

### `ocr/src/ocr/engine/adapters.py` (2 rewrites)

- Module docstring — was: "Qwen-VL-OCR default adapter … The recommended
  default speaks to a Qwen-VL-OCR deployment". Now: default adapter is the
  in-process local PaddleOCR extractor (`paddleocr-local`); Qwen-VL-OCR is
  selected only by explicit operator config (`OCR_ADAPTER_KIND=qwen-vl-ocr`),
  never as a silent fallback.
  Reason: stale after the local-default cutover. Evidence:
  `ocr/src/ocr/engine/defaults.py` ("Default adapter is the in-process
  PaddleOCR extractor"), `ocr/src/ocr/api/service.py:build_extractor`
  (local branch first; `OCR_ADAPTER_KIND` defaults to `local`).
- `QwenVLOCRExtractor` class docstring — was: "Recommended default OCR
  adapter". Now: "Third-party OCR adapter … Explicit operator configuration
  only". Same evidence.

### `docker-compose.yml` (2 rewrites; pre-existing uncommitted
### `SPEND_SNAPSHOT_URL` block in the same file preserved untouched)

- Gateway service header — was: "(fail-closed, main.rs:24-29)". Now:
  "(fail-closed at startup; see rust/gateway/src/main.rs)".
  Reason: the cited line range now covers shutdown documentation; the
  `SERVICE_JWT_SECRET` refusal lives in gateway startup/config code
  (`rust/gateway/src/main.rs` settings validation). Line-number references
  rot; the file reference does not.
- Gateway healthcheck comment — was: "Probe curl lands in the image via the
  parallel Dockerfile patch; both inert until the same future rebuild +
  recreate". Now: "The gateway image installs curl for this probe
  (rust/gateway/Dockerfile runtime stage); active after an image rebuild +
  container recreate."
  Reason: `rust/gateway/Dockerfile` runtime stage already installs `curl`
  unconditionally; the "parallel patch / future" framing is obsolete.

### `embd/src/embd/engine/adapters.py` (1 rewrite)

- Section header — was: "local in-process adapter: Qwen3-VL-Embedding-2B
  (default path)". Now: "(multimodal entry)".
  Reason: the startup/catalog default model is `BAAI/bge-small-en-v1.5`
  (`catalog.DEFAULT_MODEL_ID`, engine config default); Qwen serves the
  multimodal catalog entry via `QwenRuntime`. "Default path" misled routing
  readers.

### `embd/src/embd/engine/types.py` (1 rewrite)

- Module docstring — was: "Builds against the PROPOSED `embedding_models`
  registry contract … works with the future ORM table". Now: "Builds
  against the `embedding_models` registry contract … works with ORM rows AND
  with plain dicts/seeds — no hard dependency on the backend's model
  package". Contract field list unchanged.
  Reason: the registry table exists
  (`backend/src/tollms/models/embedding_models.py`, `__tablename__ =
  "embedding_models"`) with fields matching the listed contract
  (`model_key`, `provider`, `dimensions`, `metric`, modalities, prefixes,
  `normalize`, `version`, derived `is_active`).

### `ocr/src/ocr/api/router.py` (1 rewrite)

- `extract()` inline comment — was: "Native-text shortcut: sufficient
  embedded text skips image decoding cost." Now: "Engine routing decides
  native-text vs OCR: sufficient native text skips OCR inference (the
  base64 decode above has already run)."
  Reason: the router decodes every document's base64 images
  (`to_extract_input` loop) before `engine.extract_documents` routing, so
  decoding cost is not skipped — only OCR inference is. Verified in
  `ocr/src/ocr/api/router.py` + `ocr/src/ocr/engine/service.py`
  (`route_input`/`_extract_one`).

### `laya/Dockerfile` (1 rewrite)

- Was: "to persist across restarts, mount a named volume at /app/.cache
  (documents the requirement — root docker-compose.yml is intentionally
  untouched)". Now: "the root docker-compose.yml `laya` service persists it
  across restarts by mounting the named volume `laya_model_cache` at
  /app/.cache".
  Reason: false statement — `docker-compose.yml` `laya` service declares
  `volumes: [laya_model_cache:/app/.cache]` (verified by reading compose).

### `laya/config.py` (1 rewrite)

- Threshold calibration comment — removed the duplicated trailing sentence
  "They gate probabilities, never classify.", which restated the sentence
  two lines above. Calibration figures kept verbatim (0.4 → F1 0.809 with
  2 silent-pass misses; 0.5 → F1 0.800 with 3).

## Reviewed, no change (evidence highlights)

- `.env.example` — per-variable comments (loopback/host ports, fail-closed
  internal-token contract, embd catalog/TEI knobs, OCR capability gate)
  read against compose and service defaults; referenced
  `docs/development/CREDENTIAL_ROTATION.md` exists. Pre-existing uncommitted
  `SPEND_SNAPSHOT_URL` comment/value block left byte-identical.
- `.github/workflows/trust-security.yml` — gate policy matches jobs;
  `docs/security/devsecops/PIPELINE.md` exists; the trivy
  "TODO(Wave 3): pin to commit SHA" is still applicable (action pinned by
  version tag `0.24.0`, not SHA), so it was kept rather than deleted.
- `laya/questions.py` — category list verified against backend
  `CATEGORIES` (`backend/src/tollms/api/guardrails/service.py:53`), including
  the deliberate `invalid_structure` non-model exclusion. The
  `CATEGORY_INSTRUCTIONS` strings are model-facing runtime data, not
  docstrings; untouched.
- `ocr/src/ocr/engine/service.py` — routing/idempotency comments, including
  the parity note (`MIN_NATIVE_CHARS`/`MIN_ALPHA_RATIO` mirror backend
  `services/ocr/routing.py`, pinned by `ocr/tests/test_sufficiency_parity.py`)
  and the existing `ponytail:` memo comment, kept.
- `embd/src/embd/engine/manager.py` / `runtime.py` / `downloader.py` —
  lifecycle, TEI pinned-identity, dims-pinning, marker-atomicity comments
  verified against the code paths they describe; kept verbatim.
- Empty `__init__.py` files (7) and `scripts/dev.sh` — no comments present;
  adding filler docstrings to trivial files would be noise, so left as-is.
- `.dockerignore`, `.gitignore`, `.github/FUNDING.yml`, CI/deploy workflows,
  `embd/Dockerfile`, `ocr/Dockerfile`, eval/bench scripts — comments read in
  full and found accurate; no edits.

## Suspected issues (recorded only; no code changed)

1. `embd/src/embd/core/exceptions.py` and `ocr/src/ocr/core/exceptions.py`
   are verbatim copies, including auth-flow error classes
   (`EmailVerificationRequiredError`, `AccountPendingDeletionError`,
   `AgeConfirmationRequiredError`, `TooManyRequestsError`,
   `ServiceUnavailableError`) that grep shows are not referenced anywhere
   else in `embd/src`, `ocr/src`, or `laya`. Their docstrings are accurate
   for the classes themselves, so comments were kept; dead-code/duplication
   is a code issue for the owning agents, outside comment-only scope.
2. `laya/eval/sweep.py:51` — local variable named `violent` denotes the
   violation-positive class (`v in ("warn", "block", "ERROR")`). Renaming
   is a code change, outside comment-only scope; left untouched.

## Validation

- `git diff --check` on all 7 changed files: clean (exit 0).
- `git diff` inspected hunk-by-hunk: the only lines changed by this batch
  are comment/docstring lines; the sole non-comment lines in the diff are
  the pre-existing uncommitted `SPEND_SNAPSHOT_URL` additions in
  `docker-compose.yml`, preserved untouched.
- Python syntax: `ast.parse` passes for all 5 edited Python files and for
  all 40 Python files in the batch (40/40).
- Shell: `bash -n` passes for `scripts/bench/bench_edges.sh`,
  `scripts/dev.sh`, `scripts/differential/diff_edges.sh` (unchanged).
- YAML: `yaml.safe_load` passes for `docker-compose.yml` and the three
  workflow files plus `.github/FUNDING.yml`.
- No tests, services, DB, or config values were touched; no commits made.

---

## Batch `rust-1`

# rust-1 comment changelog

Counting convention: added/rewritten/removed count comment **blocks** (a block = one doc comment or one contiguous comment group), not lines. Ledger: `/tmp/opencode/comment-reviews/rust-1.jsonl` (13 rows, paths match batch list exactly).

## Totals
- COMMENTS_REWRITTEN: 10 files; COMMENTS_ADDED: 3 files; REVIEWED_NO_CHANGE / COMMENTS_REMOVED / NEEDS_INVESTIGATION (as dominant status): 0
- Blocks: added 8, rewritten 23, removed 1

## Per-file changes (original purpose -> new purpose, reason)
- `rust/gateway/Cargo.toml` — none -> header explaining `=` pins + `--locked` offline reproducibility and that `preserve_order` is load-bearing for Value byte order. Reason: pinning invariant was undocumented in-file.
- `rust/gateway/Dockerfile` — "digest pinning is a follow-up" (stale: both FROMs carry `@sha256:`) -> digest-pinned + locked-graph build note; BIND_ADDR trailing comment clarified; added curl-only-for-healthcheck note (compose healthcheck curls `/health/ready`, verified in docker-compose.yml gateway service).
- `rust/gateway/src/breaker.rs` — is_retryable_code doc implied request-level safety -> code-level polarity only, gates in is_retryable_error; added guarded_call doc (backoff cap; breaker recorded once per call, intermediate retryable failures do not trip — verified in loop body).
- `rust/gateway/src/config.rs` — "m4 debt ... tests/api.rs:22" -> pure-gate description (not in Settings::validate; HttpPorts::new maps malformed SPEND_SNAPSHOT_URL to Misconfigured 503; bind-refusal would need a Settings field; verified in live.rs HttpPorts::new). Dropped stale `docker-compose.yml:148-152` ref (gateway env now at different lines; verified by grep).
- `rust/gateway/src/costing.rs` — pricing_pin "valid-as-of pin (Langfuse parity)" -> static source label, timestamp deliberately excluded; added missing doc for pricing_pin_owned (embeds `models.dev:<ts>`). Note: neither helper has a src call site (grep-verified); left as public lib API, no code change.
- `rust/gateway/src/error.rs` — ambiguous wire-shape doc -> explicit ordered envelope; payload() comment claimed alphabetical BTreeMap order, wrong for this build (`preserve_order` enabled in Cargo.toml) -> parsed-view-only clarification, wire bytes from `wire()` struct. classify doc: removed inapplicable "already-classified pass through" (Python takes exceptions, Rust takes raw message+status; verified in exceptions.py) and stale line refs.
- `rust/gateway/src/guardrails.rs` — silent `.ok()` in `res!` undocumented -> added macro doc (invalid literals dropped; `scan_pii` `[0]` indexing depends on unit-tested literals). Removed `// dedupe categories, cap reason at 500` (restated adjacent retain/truncate; also omitted reason dedupe).
- `rust/gateway/src/idempotency.rs` — "Winner died mid-request: bounded single re-claim" -> accurate conditional: re-claim only reached for a failed record still carrying the matching fingerprint; `fail()` records carry none so they 422 earlier (existing test `failed_claim_matches_verified_python_behavior` pins this). fingerprint_hex doc clarified it hashes pre-canonicalized bytes. Added `fail()` doc (60s fingerprint-less tombstone semantics).
- `rust/gateway/src/lib.rs` — module map missing 3 of 16 pub modules -> added service_auth/store/translate lines (verified against those files' module docs).
- `rust/gateway/src/limits.rs` — to_micros "unparsable -> 0" attached to wrong function (takes Decimal) -> moved to new to_micros_str doc. check_window amount==0 rationale ("can only be at the limit") -> precise statement: window dims skip0-add without re-checking existing counter, money dims read-check (verified against Python `_check_window`/`_reserve_money`). check_request "never raises; fails open" -> readable breaches deny, unreadable fail open; trailing note after tail expression folded into doc.
- `rust/gateway/src/live.rs` — wrapped two ~330-char single-line comments (broker spend-snapshot polarity: 200 `"0"` is valid zero, all error paths 503; model-entry 403 fall-through) with no semantic change. Cache-hit comment "on outage" -> hit served without round-trip always (30s TTL). HttpPortsConfig "8 params do not fit" -> generic bundle rationale. Pre-existing uncommitted `fallback_spend` code/tests preserved untouched (diff hunks @@370/@@2131 are pre-existing).
- `rust/gateway/src/main.rs` — "inert until ... live" -> ports constructed + probed before bind (matches readiness gate below; "inert" contradicted boot gate). Removed stale `routes.rs:199` ref (probe_client now at routes.rs:259, grep-verified).
- `rust/gateway/src/providers.rs` — GET -> POST for `key-context`/`model-entry` (verified POST in live.rs); "verbatum" typo fixed, stale line ref dropped; trait doc now states live port caches context 30s.

## Validation
- Baseline (pre-edit): `cargo fmt --check` exit 0; `cargo check --locked --offline` exit 0.
- Post-edit: `cargo fmt --check` exit 0 (clean); `cargo check --locked --offline` exit 0; `cargo clippy --all-targets --locked --offline` exit 0, zero warnings; `cargo test --locked --offline` exit 0 — 298 passed, 0 failed (176 unit src + 122 integration/doc across 10 test binaries).
- `git diff --check` on assigned files: exit 0.
- Diff inspection: every hunk I introduced is comment/doc-comment lines only (limits check_window `return None;` line itself unchanged, comment moved above it). Pre-existing uncommitted code hunks in live.rs (`fallback_spend`, tests) and limits.rs (test `read_many_raw`) preserved intact; baseline `git diff --stat` for those files pre-edit (limits +3, live +168) vs post-edit (+21/+188) matches my comment-only deltas.

## NEEDS_INVESTIGATION / suspected issues (code NOT modified)
1. `providers.rs:649` StubProviders::key_context returns `AppError::not_found` (404) for unknown key, while live port maps unknown -> 401 and routes.rs remaps only 401s to "invalid API key" (other Err passes through). Any test relying on stub for unknown-key status would see 404, diverging from live 401 polarity. Intent unverified — orchestrator to confirm whether stub should mirror live 401.
2. `costing.rs:290,297` `pricing_pin`/`pricing_pin_owned` have no call sites in src/tests (grep-verified); possible dead public API. Flagged only.
3. Historical finding codes (m1/m2/M1/H1/BUG-n/section refs) remain throughout these files; individually traceable to review history and mostly locally explained, so left intact except where they carried stale facts (config/live/main/error above).

## Confirmation
Only comment/doc-comment lines changed, only in the 13 assigned files. No executable statements, signatures, imports, behavior, tests (outside src unit-test comments, none edited), docs, compose, or Cargo.lock touched. No commits made.

---

## Batch `rust-2`

# Batch rust-2 — comment changelog

Model/runtime: Muse Ember 1.1 Free (`opencode-go/muse-ember-1.1-free`), thinking variant max, as selected by orchestrator. All changes are comment/doc-comment lines only in the 7 assigned files. Counts below are comment *blocks* (one rewritten/added doc block); they match `rust-2.jsonl` exactly.

Totals: added 27, rewritten 77, removed 4 (108 comment blocks touched). Per-status: COMMENTS_REWRITTEN 6 files, COMMENTS_ADDED 1 file (sse.rs), REVIEWED_NO_CHANGE 0, COMMENTS_REMOVED 0, NEEDS_INVESTIGATION 0 as ledger status (investigation items listed below; no file had to be left unresolved).

## rust/gateway/src/request_context.rs (added 1, rewritten 6, removed 0)
- Module doc: purpose was header propagation with a misleading "`min(remaining, local timeout)`" claim; this module stores only the received budget and recomputes remainder per hop (the min-clamp lives in caller timeout helpers). Rewritten to state that plus UUID generation conditions.
- `outgoing_deadline_ms`: purpose was "decremented per hop"; rewritten to state the at-least-1 clamp.
- `downstream_headers`: carried unexplained ticket tag; rewritten to plainly describe split service name/version.
- `from_headers`: ADDED doc — request-id generation, deadline fallback on missing/unparsable/zero, Idempotency-Key/Session-Key capture (previously undocumented public fn).
- Middleware doc and two test comments: ticket tags removed, wording made precise.

## rust/gateway/src/routes.rs (added 0, rewritten 38, removed 3)
Original purpose of the touched comments was mostly accurate but used unexplained ticket/milestone tags (BUG-1/3/5/6, F1/F2/F4, B2/B4, RS-06, W1-06, RW-12r, m2/m4/m6/m7/m9/m11, S4, ADR-11, §18) and a few statements contradicted the code. New purposes:
- Module doc: readiness now states the disabled-cache exception and base-URL-answer semantics actually implemented; `/v1/me` + `/v1/models` routes added (were missing); status ruling no longer claims catalog-422 specifics.
- `ProviderPorts` doc: ticket tag removed.
- Gate/`enforce` docs: order corrected to owner/policy → scoped catalog (404 deny) → allow-list → PG spend → pools → credential mint → Valkey limits; 403-vs-Python-404-oracle divergence stated once; credential-mint comment corrected from "per request" to first-mint + fresh-ref-per-retry.
- `Prepared.provider_id`: ADR tag removed.
- `default_entry`: now states scoped 404s are denied in `enforce` before this fallback.
- Guardrail pre/post docs and inline comments: evaluator-selection ("exactly one, never both"), live-empty-policies fact (verified `live.rs:958-962` returns `vec![]`), and fail-open/fail-closed polarity kept; milestone tags and vague "S4 owns…" future claims removed. Trigger-row recording stated as not implemented on this edge.
- `ledger_or_fail`: vague "Never raises otherwise" replaced — the error propagates so callers release the reservation and never settle unaudited.
- `run_chat` step comments: idempotency-claim position clarified (after auth+translate, before gate/reservation); step-9 timeout comment corrected to the actual code — OpenAI family timeout clamped to remaining deadline, computed once, **not derived from the resolved provider family** (hardcoded `Some("openai")` at the call site; see Suspected issues). Step-10/11 comment corrected: the post-guardrail audit runs after ledger+settle and does not feed costing values (the old "nothing is computed here" contradicted the later `guardrail_post` call).
- Ledger-failure comments: ticket tags removed; fail-closed/no-settle/breaker-keeps-success reasoning preserved.
- Post-audit comment (non-stream): corrected — the ledger row carries no text; the withheld marker appears in response, prompt-log, and stored outcome only.
- Streaming: breaker comment corrected (single admitted attempt, never retried; pre-bytes exits mirror non-stream refunds/claim-fail). Mid-stream error comment corrected: interrupt envelope is emitted *when text was accumulated*, error frames always follow (old text implied either/or). Breaker-settle comment: empty-stream success rationale kept without ticket tag.
- REMOVED (3): duplicate "_stored_chat_outcome shape" note at the streaming outcome site (the fuller note inside the literal remains); doc on the trivial `provider_error_response` wrapper restating `into_response()`; inline comment on `internal_chat` restating its name.
- Edge/not-implemented comments: ticket tags removed; media-endpoint 422 scope stated plainly. Test comments: tags removed.

## rust/gateway/src/service_auth.rs (added 2, rewritten 3, removed 0)
- Module doc: purpose was token presentation with unexplained section ref; rewritten to state receiver rejection of missing/malformed/expired/badly-signed tokens.
- `ServiceClaims`: ADDED doc (sub = service identity, exp = epoch seconds).
- `verify_service_token`: rewritten to state all failures collapse to one unauthenticated error with no reason leaked (verified in code).
- `bearer`: ADDED caveat — cache is per-source, not keyed by service name, so one source must mint for a single identity (verified: cache hit ignores the `service` argument; both call sites pass a single fixed identity).
- ADDED inline comment on poisoned-lock recovery in `bearer_at`.

## rust/gateway/src/sse.rs (added 9, rewritten 4, removed 0)
- `sse_frame` doc: corrected — this fn sends the payload verbatim; Python key order is the callers' responsibility when hand-building payloads.
- ADDED docs: `ChatStreamIds::new`, `openai_close` (usage chunk + exactly one [DONE], conditional detail objects), `openai_error` (error + exactly one [DONE]), `interrupted_frame` (emit before per-format error frame after delivered text), `chat_completion_payload`, `format_of` (unknown → OpenAI), `tool_key` (id > index > next-free identity), `close_frames`, `error_frames` (only OpenAI ends with [DONE]).
- `StreamFormatter` doc extended: `sequence` is Responses-only; `text_open` Anthropic block-0 stop tracking; tool-delta keying.
- `close_frames` doc (new) records a verified asymmetry: Anthropic ignores `text`/`tool_calls` arguments (derives stop reason from streamed `tool_blocks`; code discards the args), OpenAI uses streamed blocks, Responses uses the passed `tool_calls`/`text`.
- `anthropic_payload` doc extended: unparseable JSON arguments travel as the raw string; blank/missing become `{}`.
- Section header: milestone tag removed. The pre-existing UTF-8 delta note and all parity notes were kept unchanged.

## rust/gateway/src/store.rs (added 5, rewritten 5, removed 1)
Pre-existing uncommitted work (the `read_many_raw` trait method, both impls, and its test — 39 insertions vs HEAD at batch start) was preserved byte-for-byte; only comments around it changed.
- Module doc: old "values are plain JSON strings" claim was wrong for counters; rewritten — counters are decimal strings, richer payloads are caller-serialized JSON; ops never raise on transport failure and each caller picks fail-open vs fail-closed; `read_many_raw` outer-None separates outage from missing key.
- ADDED trait docs: `get` (missing vs unavailable indistinguishable), `set`, `del`, `ping`. `set_nx` rewritten to spell out `Some(true)/Some(false)/None`.
- `MemoryCache::len`: ticket tag removed; now states expired entries are counted until `gc` runs on a later op (verified: `len()` does not call `gc`).
- `evict_one`: now states hash-map-order (not LRU) eviction.
- `incr_locked`: two contradictory adjacent comments ("unparsable reads as unknown" + "treat as unreadable") merged into one accurate statement — absent key starts at 0, unparsable stored value returns `None`; this is the 1 removal.
- ADDED comment in Valkey `incr_by`: if the EXPIRE NX fails after INCRBY applied, the call still returns `None`, so `None` must not be read as "nothing incremented" (verified control flow `ok()?`).

## rust/gateway/src/translate.rs (added 4, rewritten 7, removed 0)
- ADDED `TranslatedRequest` doc: unified invoke shape; `raw` is the fingerprint-hashed normalized body; `media_options` always an object.
- ADDED coercion comment on `optional_int`: numeric strings accepted, fractional truncation, boolean rejection.
- `content_text` parity note: kept both divergence directions verbatim in substance, removed the self-referential "(comment only, no change)" meta-phrase.
- `media_from_openai` doc extended: non-data URLs and malformed data URLs silently dropped (never fetched); missing MIME defaults to image/png.
- Responses role comment: garbled "non-empty-hostile values" replaced with the verified rule (whitespace-only/non-string → 422; missing/null/empty → "user"); intentional-strictness paragraph kept.
- Three `BUG-5` sites + one test comment rewritten to the plain rule: provider-runtime requires `media_options` object, null is 422 downstream.
- ADDED `anthropic_image` doc: non-base64 sources return None and are dropped; base64 without data is 422.
- ADDED comment at Anthropic `tool_result` handling: content carried both verbatim in `extra` blocks and flattened into message text.

## rust/gateway/src/upstream.rs (added 6, rewritten 14, removed 0)
- Module doc: rewrote inaccurate claims ("backpressure", "provider timeout family table", "no retry after first byte" attributed to the client). Now: credential_ref only (never raw secrets), SSE `data:` parsing, drop-cancels, caller-supplied clamped timeouts, no retries in this client (caller breaker policy; no retry after streaming begins).
- `CredentialRef` doc: section ref removed; request-id binding kept (verified broker mint payload carries `request_id`, `live.rs:822-826`).
- `MediaPart` doc: empty filename omitted on wire added.
- ADDED `accumulate_tool_call` doc: id/index identity keying, `_key` stripping by `normalized_tool_calls`, arguments_delta append, first-non-empty name wins.
- Doc-block relocation (comment lines only): the long auth/limit doc block was attached to `MAX_INFLIGHT_UPSTREAM`, not the struct. The constant now carries only the concurrency-cap purpose; `ReqwestUpstream` carries the auth/fail-closed description (service JWT else shared token else local 503, split headers).
- `require_credential_ref` doc: trimmed to the credential gate; the fail-fast 429 text that was mis-attached above it became the ADDED doc on `acquire_upstream_permit`.
- ADDED `post()` doc: fail-closed 503 before sending, error mapping pointer, timeout-flag classification.
- `classify_upstream_error` doc rewritten: 502-envelope propagation limited to the six provider-taxonomy codes, fallback transport classification otherwise, and the 403/404 redemption fail-closed mapping (fixed message, never echoes ref-bearing server text) stated in the doc proper (previously only inline/test comments).
- ADDED comments: stream deadline clock starts after response headers; `invoke_once` permit held through JSON decode.
- Seven test-comment ticket tags removed, sentences kept.

## Investigation items (no code changed; no invented comments)
1. `rust/gateway/src/store.rs` `CacheValue` (pub struct, `raw: Option<String>`): grep across `rust/gateway` finds no constructs or reads. Left undocumented rather than inventing a purpose; orchestrator may want it deleted or documented by its owner. (Not a ledger NEEDS_INVESTIGATION status because the file's dominant outcome is COMMENTS_REWRITTEN and the item is recorded here.)
2. `rust/gateway/src/routes.rs` step 9 timeout: `provider_timeout(Some("openai"))` is hardcoded for every endpoint/provider family, so Anthropic/Gemini/Bedrock-family providers get the 120s OpenAI timeout clamped by remaining deadline instead of their family values (180s/300s in `breaker::provider_timeout`). The comment now states this accurately; whether it is intended is a behavior question for the rust owner — flagged, not changed (comment-only mission).

## Suspected issues noticed while reading (not changed; comment mission only)
- routes.rs hardcoded OpenAI timeout above.
- store.rs Valkey `incr_by`: INCRBY-then-EXPIRE is two round trips; an EXPIRE transport failure returns `None` after the increment applied (now documented; atomic MULTI exists in `incr_many`).
- upstream.rs `invoke_stream`: a malformed JSON frame yields an `Err` chunk but the stream keeps parsing subsequent frames if the caller keeps polling; callers (routes) return on first error.
- service_auth.rs `ServiceTokenSource` cache is not keyed by service identity (now documented); safe only while one source serves one identity, which holds at both call sites today.

## Validation (run in `rust/gateway`)
- Baseline before edits: `cargo fmt --check` clean (empty output); `cargo check --locked --offline` passed.
- `git diff --check` on all 7 files: exit 0.
- Non-comment-token audit: for 6 files, every changed line is a `//`, `///`, or `//!` comment line; for store.rs the only non-comment changes vs HEAD are the pre-existing `read_many_raw` hunks captured before editing began.
- `cargo fmt --check`: exit 0 (clean).
- `cargo check --locked --offline`: passed.
- `cargo test --locked --offline`: exit 0 — 298 passed, 0 failed across 10 suites (176 unit + 122 integration/doc).
- `cargo clippy --all-targets --locked --offline`: exit 0, 0 warnings.
