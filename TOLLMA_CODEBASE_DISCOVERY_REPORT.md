> **SUPERSEDED / HISTORICAL as of 2026-12-08.**
>
> Stale: 2026-11-08 snapshot superseded by later audits; its negative greps (no Qdrant, embeddings, agents) no longer hold.
>
> Current canonical docs: `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md`, `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md`, `docs/quality/FINAL_RELEASE_READINESS_REPORT.md`; inference: `docs/architecture/inference/`.

# ToLLma Codebase Discovery Report

**Type:** read-only architecture discovery. No code, schema, or config was modified.
**Branch:** `org` @ `715cc0a` (working tree clean at audit time; prior-wave work had been committed).
**Date:** 2026-11-08.
**Method:** 8 parallel read-only workstreams (repo/backend/infra, providers+gateway+caching,
guardrails+observability+auth, conversations+jobs+storage+agents, DB+API+frontend inventories,
requirements gap analysis). Every material claim cites `path:line`.
**Verifications executed:** `alembic heads` → single head `c41d7e2a9b03`; `git status` clean;
negative greps for `Agent|Tool|PromptTemplate|Memory|MCPServer|Workspace` model classes (no hits),
`qdrant|pgvector|arq|celery` in `backend/src` (no hits), `Idempotency-Key` on public gateway (no hits).

---

## Section 1 — Executive Summary

### Architectural maturity
ToLLma is a **production-grade single-region conversational AI gateway**: FastAPI backend (31 API
packages), Next.js 16 App Router frontend, Postgres (single linear Alembic head), Valkey
(optional-by-design cache/sessions/rate-limits), in-process APScheduler jobs, and a separately
deployable Laya guardrail-evaluator sidecar. Two-plane gateway (in-app conversation-persisted +
OpenAI-compatible public `/v1`), deterministic-first guardrails with pre/post enforcement,
Fernet-encrypted credentials and prompt bodies, SHA-256-hashed virtual keys with tombstone
revocation, per-key budgets/rates/IP/model allow-lists, branch-versioned conversations with
path-specific compaction, dual usage ledgers + immutable prompt log, org/team/RBAC with 404-oracle
isolation. ~120 backend test files, 52 Playwright specs, vitest colocated suites.

### Main existing capabilities
- 6-provider registry (OpenAI, Anthropic, Gemini, Vertex, Bedrock Converse, Custom/OpenAI-compatible)
  with encrypted credentials, validation, discovery, and a rich model catalog (19 capability flags,
  14 price columns, endpoint model) sourced solely from models.dev.
- Explicit + restricted model resolution on both gateway planes; atomic Valkey reserve→reconcile
  usage accounting; provider-native prompt-cache planning with discounted billing.
- Guardrail policies/rules/evaluators (deterministic, Laya, JEV, OpenAI moderation, LLM judge)/
  assignments/triggers with fail-open/fail-closed per-policy semantics and redacted audit rows.
- Personal-vs-org prompt-logging with hierarchical capture config, retention, zero-retention veto,
  and content-view access control.
- Conversation trees (parent/version/active-leaf), fork/branch, regenerate/activate generations,
  whole-tree public sharing (read-only), 80%-auto / 20%-manual branch-aware compaction.

### Main missing capabilities
- **No agents, tools-execution, MCP, workflows, prompts library, memory store, knowledge base,
  documents pipeline, vector search, workspaces table, billing, or durable worker queue** — all
  verified absent by schema + source grep.
- No intelligent model routing (allow-list exists, selector does not; `routing_strategy` reserved).
- No provider-call retries or circuit breakers; streaming failures are terminal.
- No trace/span observability (request-oriented ledgers only); no eval datasets/experiments.
- No team/user/agent budgets, no budget notifications; public reads have no rate limiting.

### Biggest strengths
1. Restriction-before-execution ordering is load-bearing and consistent on both planes.
2. Tenant isolation via `user_id`/`org_id` scoping + 404-oracle is applied uniformly.
3. Usage accounting is exactly-once (reservation + reconciliation + delivery-dedup unique constraint).
4. Secrets discipline: Fernet at rest, hash-only keys, masked reads, redacted excerpts, no secrets
   in logs/traces.

### Biggest risks
1. **Single-process `GenerationManager` + in-memory task registry** — restart loses drivers; blocks
   any multi-replica or durable-run future.
2. **Prompt-log queue drops on full** (`MAXSIZE=1000`, single thread) — silent audit-ledger loss
   under burst.
3. **services→api layer inversion** (lazy but real) couples engines to the HTTP layer.
4. Conversations are user-owned while analytics are org-scoped — "my chats vs org usage" split that
   every workspace-scoped feature must design around.

---

## Section 2 — Actual Architecture

### Repository structure
```
ToLLms/
  backend/        FastAPI app (src/tollms), alembic/, tests/ (~120 files), Dockerfile, pyproject (uv)
  frontend/       Next.js 16 + React 19, src/{app,components,hooks,lib,services,store,types}, e2e/ (52 specs)
  laya/           guardrail evaluator sidecar (app.py, engine.py, mapping.py, config.py, eval/, tests/)
  landing/        standalone marketing site
  docs/           ARCHITECTURE.md, OPERATIONS.md, SECURITY.md, branching/, observability/, requirements/...
  scripts/dev.sh  docker compose up wrapper; storage/ local uploads; graphify-out/, reports/
  docker-compose.yml  5 services: postgres:17, backend, laya, valkey:8 (pinned digest), frontend
```
Not present: qdrant, S3/minio, ARQ/Celery workers, nginx, prometheus/grafana (verified by compose
+ repo-wide grep; `boto3` is Bedrock-SigV4-only).

### Backend architecture
- Entry: `backend/src/tollms/main.py:228` (`create_app`, factory `118-225`); Dockerfile runs
  `alembic upgrade heads` then uvicorn (`backend/Dockerfile:31`).
- Routers: `main.py:192-223` registers ~30 `APIRouter`s (`/auth`, `/api/v1/chat|gateway|orgs|
  providers|models|conversations|catalog|model-repository|keys|analytics|search|messages|shares|
  exports|prompt-logs|guardrails|governance|security|privacy|legal|settings|notifications|
  request-logs|scores|benchmarks|chat/attachments`, `/v1` public, `/api/admin`, prefix-less health +
  incidents). Thin-router → `api/*/service.py` convention holds except `admin`, `public_gateway`,
  `attachments`, `health` import engines directly (debt §10.3).
- Middleware (`main.py:138-190`): CORS, security headers (CSP `default-src 'none'` on `/api/*`,
  `/v1/*`), access/request-id logging.
- DI/auth (`core/dependencies.py`, `core/sessions.py`, `core/security.py` facade): JWT (15m/30d,
  `sid`-bound) + Valkey `session:{sid}` + live-PG user; `require_active_user`,
  `require_verified_user`, `platform_admin_required`, fresh-confirmation for destructive acts.
  Public plane auth is separate: `service.api_key_required` on every `/v1` route
  (`public_gateway/router.py:213-320`) via `parse_bearer`/`authenticate` (`services/api_keys/keys.py:44,375`).
- Errors: `ErrorCode` + `ApplicationException` + `classify_provider_failure` + 4 handlers
  (`core/exceptions.py:22-278`), envelope `{"success":false,"error":{code,message,retryable,…}}`.
- Streaming: public immediate SSE; in-app backend-owned (`services/generation.py:1-120`, single
  process, Valkey active-pointers, client_key idempotency, reattach).
- Config: `core/config.py` `Settings` from `.env` (`get_settings` cached); `cors_origins`,
  `VALKEY_*`, `LAYA_URL=http://laya:8001`, `LAYA_TIMEOUT_MS=5000`.
- Layering: sanctioned `api → services → models`; violations are lazy function-level imports
  (routers→engines, engines→`api.*`) — real but cycle-free.

### Frontend architecture
- App Router, 33 `page.tsx`: `/` (chat shell; no `/chat` route), `/c/[conversationId]`,
  `/providers`, `/api-keys`, `/analytics`, `/prompt-logs`, `/guardrails`,
  `/organizations/[id]` (+`/invites`), `/settings`, `/admin`, `/share/[token]`, `/invite/[token]`,
  auth/*, `/legal*`, `/trust*`, `/docs*`, `/notifications`, `/health`.
- Data: `services/*.ts` domain clients over `apiRequest` (`services/api.ts:55-100`, refresh-retry,
  envelope errors, `retryAfterSeconds`) + React Query (`lib/query.tsx`, 30s stale) + zustand stores
  (`auth`, `org` ActiveContext personal|org, `chat`, `settings`, `glass`).
- Streaming: `streamChat`/`streamGeneration` (`services/api.ts:295-440`) via fetch+ReadableStream;
  `useChat` pauses refetch while streaming. Auth token in localStorage; workspace selection =
  `store/org.ts` ActiveContext + `SCOPE_KEYS` invalidation. **No workspace table/route — orgs are
  the workspace.**
- New workspace-level module pattern: `services/workspaces.ts` + `hooks/useWorkspaces.ts` mirroring
  `orgs.ts`/`useOrgs.ts`, extend `ActiveContext`, add `app/(workspace)/[id]/*` reusing the
  `organizations/[id]` section pattern.

### Infrastructure
| Service | Stores / processes | Consumers | Mandatory? |
|---|---|---|---|
| postgres:17 | all ORM state (27 model modules) | backend, tests (isolated `tollms_test*` DBs) | yes |
| valkey:8 (AOF) | sessions, `tollma:*` cache, locks, rate windows, generation pointers | auth, cache, limits, generation | no (graceful bypass; `cache_enabled=false` runs Valkey-free) |
| laya:8001 | guardrail inference (Router/process, semaphore 20) | `services/guardrails/laya.py` | adjacent (fail per `failure_action`, never `allow`) |
| backend | FastAPI; lifespan: cache connect, sweep RUNNING, schedulers start | — | yes |
| frontend | Next.js; `BACKEND_URL` container-side, `NEXT_PUBLIC_API_URL` browser-side | — | yes |
| APScheduler (in-process) | provider-health 24h, usage-rollup 1h, cleanups 1d, repo-sync 6h | lifespan-started | yes (no external scheduler) |
| local disk `storage/uploads` | attachments (`storage_root`, traversal-guarded) | attachments, media pipeline | yes (no S3) |

### Data flow (chat send, in-app plane)
`POST /api/v1/gateway/chat|stream` → `require_active_user` → conversation ownership
(`get_conversation`, 404-oracle) → `_enforce_chat_key` (guardrail pre + key policy: owner→enabled→
IP→allow-list→Postgres spend→Valkey limits) → `ensure_budget` (compaction: latest SUMMARY + tail +
pending vs `context_window`) → adapter `chat(history)` (no tools) → `_guardrail_post`
(withhold iff `buffer_then_inspect`, else audit) → message RUNNING→COMPLETED, usage reconcile,
request-log + prompt-log capture → SSE terminal payload.

### Service dependencies (abridged)
Gateway public plane depends on: `services/api_keys` (auth), `services/gateway/{model_resolution,
key_policy,limits,caching,costing,factory,adapters,translators}` , `services/guardrails/*`,
`services/prompt_logging/*`, `services/request_logs`/`api_logs`. Generation engine depends on
gateway service + attachments + guardrails-post + prompt-logging. Analytics read ledgers only.
Model repository sync feeds registered-model flags/prices consumed by factory, capability gates,
caching plan, costing. Valkey client underpins sessions, cache, locks, limits, generation pointers.

```mermaid
flowchart LR
  UI[Next.js] --> PUB[/v1 public plane]
  UI --> APP[/api/v1/gateway in-app plane]
  PUB --> AUTHN[key auth + IP + allow-list]
  APP --> AUTHN2[session + ownership + key policy]
  AUTHN --> PRE[guardrail pre]
  AUTHN2 --> PRE
  PRE --> LIMITS[budgets + RPM/TPM reserve]
  LIMITS --> CTX[compaction context assembly]
  CTX --> ADAPT[provider adapters]
  ADAPT --> POST[guardrail post]
  POST --> LEDGERS[request/api/prompt logs + reconcile]
  LEDGERS --> ANALYTICS[analytics + rollups]
```

---

## Section 3 — Existing Module Audit

### Module A — Provider Management & Model Repository: IMPLEMENTED
- `models/provider.py:22-32` `ProviderType` (6); personal vs org ownership check `:41-44`;
  `credentials_encrypted:79` (Fernet via `core/crypto.py`), masked-only reads
  (`api/providers/service.py:56`, `router.py:32`).
- Lifecycle: draft-validate (no persistence, `:654`), atomic register (`:707`), update/delete
  (soft + primary-key prune), org canonical service (`organization_service.py:25,42`).
  Validation: adapter probes (OpenAI `GET {base}/models`, Anthropic `/v1/models`, Bedrock, Gemini),
  persisted status cols, 300s Valkey cache; SSRF-guarded CUSTOM base_url (`service.py:174`).
- Adapters (`services/gateway/adapters/`): one class per endpoint family (chat, Responses,
  embeddings, images, transcription, speech, video); `factory.py:29-88` endpoint→adapter resolution
  from model's `primary_endpoint`; pure translators (`translators.py`) → `UnifiedRequest`.
- Catalog: `AIModel` (`registered_model.py:97-141`) — 11 capability flags, endpoint trio +
  normalization, per-1M prices, context/max-output, repo snapshot; `RepositoryModel`
  (`model_repository.py:38-122`) — 19 booleans (incl. `supports_prompt_caching`,
  `structured_output`), 14 price cols + media rate card, `reasoning_options`. **Routing-grade.**
  Sole source models.dev (policy `backend.md:122-130`); LiteLLM/OpenRouter = comment/URL hints only.
- Sync: APScheduler 6h + startup (`model_repository/scheduler.py:34`), provider-health 24h
  (`jobs/scheduler.py:412`); discovery cached 900s, never registers.
- Limits: timeout single fixed 120s (`adapters/base.py:161`); no retries on provider calls; no
  breaker; no per-request readiness gate.

### Module B — Gateway & Virtual Keys: IMPLEMENTED (explicit + restricted; auto-routing absent)
Full lifecycle traced (public `public_gateway/service.py`, in-app `api/gateway/service.py`):
ingress translators → `api_key_required` (SHA-256 `hash_key`, O(1) lookup, 30s context cache,
90s tombstone; `services/api_keys/keys.py:375`) → authz (owner active, enabled, expiry
`keys.py:140`, `ip_allowed` deny-wins fail-closed `key_policy.py:66`) → key resolution (frozen
`KeyContext`, org pin `_caller_org_ids:530`) → model resolution (`model_resolution.py:183`,
exact-or-404 / multi-422, 30s cache) + scope pin + allow-list (`ApiKeyModelPermission`, empty =
unrestricted; `gateway/service.py:521-573`) + capability gates (`_require_capability:471`) →
guardrail pre → `postgres_deny` spend fallback → `limits.check_request:564` (overbudget, rpm/rph/
rpd/tpm/tpd windows, per-model overrides, daily/monthly/lifetime/model/org spend, micro-USD
`INCRBY` reservation, `DeniedResult` preserves Retry-After) → decrypt creds → `build_adapter`
→ prompt-cache plan (`caching_for_model`) → `adapter.chat|dispatch.call_endpoint` → usage finalize
(`costing.prices_for_model` repo-wins, discounted cache billing, reasoning at output rate, pins) →
`record_usage` (reconcile delta) → `_log_request` (savepoint+commit) → response payloads / SSE.
Errors: classify → release reservation → failed log row → prompt-log fail record → throttled
`request_revalidation` → raise → envelope handlers. Streaming: public immediate; internal
backend-owned with cancel/refcount/reattach. Compat: OpenAI chat + Responses + Anthropic Messages
+ images/edits + video + `/models` + `/me`. **Selection is explicit client string/UUIDs +
key allow-list + org pin; `parent_key_id`/`routing_strategy` reserved-unwired — no auto-routing.**

### Module C — Prompt & Semantic Caching: provider pass-through IMPLEMENTED; app cache NOT IMPLEMENTED
- Per-family planning (`services/gateway/caching.py:52`): OpenAI `prompt_cache_key` per
  (provider,model); Anthropic ephemeral breakpoints; Bedrock `cachePoint`; Gemini/Vertex implicit;
  CUSTOM implicit-noop. Gated by `supports_prompt_caching` (model flag or repo); unsupported →
  byte-identical body. Accounting via `usage_extras` (`base.py:328`) → discounted ledger billing.
- App-managed response cache: **NOT IMPLEMENTED** — `cache/keys.py:148` `gateway_response()` has
  zero call sites. Semantic/embedding cache: **NOT IMPLEMENTED** (no vector code; embeddings exist
  only as a provider endpoint). Qdrant: **NOT IMPLEMENTED** (zero refs; search is Postgres FTS).
- Valkey namespaces (`cache/keys.py`, `limits.py:6-21`): provider/repo/validation/discovery/modelres/
  conversation/generation/apikey+tomb/apilim/windows+spend+reserve/overbudget/session/metrics.
  Prompt-cache key is deliberately shared per (provider,model) for prefix hits; key/limit contexts
  are per-key isolated.

### Module D — Guardrails & Security: IMPLEMENTED
- Models (`models/guardrail.py`): policies (personal `user_id` vs org `org_id`, `enforcement`
  monitor/warn/block, `stage` pre/post/both, `delivery_mode` 4 incl. `buffer_then_inspect`,
  `failure_action` allow/block, `is_enabled/is_template/is_mandatory`, version);
  `GuardrailRule` (category+severity+JSONB config); `EvaluatorConfig` (deterministic/laya/
  openai_moderation/jev/llm); `GuardrailAssignment` (global/provider/key × internal/external;
  none = workspace-global); `GuardrailTrigger` (immutable audit, no soft-delete).
- Engines (`services/guardrails/`): `evaluation.py` deterministic-first → non-LLM → LLM escalation,
  worst-verdict-wins; `resolution.py` (org-mandatory-wins); `enforcement.py` pre/post + sync bridges;
  `deterministic.py` (secret/pii/injection/tool-action/unsafe-output regex + JSON-schema validation);
  `laya.py` (semaphore 20, 30s health cache, never raises); `jev.py` (SSRF allowlist); `notify.py`
  (Valkey per-policy dedupe, ≤1 email/5min).
- Categories: 6 enforced by heuristics; `harmful_content/data_disclosure/untrusted_instruction/
  domain_violation` enforced only via Laya/LLM or as labels (org-boundary template relies on resolver).
- Pre-checks: in-app gate runs before row creation (`gateway/service.py:625-672`); public
  `_guardrail_pre` scans message content + tool names/descriptions/schemas
  (`public_gateway/service.py:708-749`). Blocked ⇒ provider never called (verified by invocation-
  count tests). Post: non-streaming `buffer_then_inspect` withholds (`"[withheld by guardrail
  policy]"`); **streaming is audit-only by design** (delivered content cannot be un-sent).
- Laya sidecar (`laya/`): `GET /health|/ready`, `POST /evaluate` (413 oversize, 503 never-`allow`);
  `LAYA_MODEL/DEVICE/MAX_CONCURRENT/INFERENCE_TIMEOUT/MAX_TEXT_CHARS/BLOCK+MATCH thresholds`;
  backend `laya_url` default `http://laya:8001`, 5s timeout; health endpoint quota-guarded.
- Fail semantics: evaluator exception sets `failure_kind`; per-policy `failure_action` decides
  degrade-allow vs force-block; sync-bridge fail-open except blocking-pre + `failure_action=block`;
  wrappers catch-all fail-open (re-raise only Forbidden/NotFound/Validation); prompt-log
  zero-retention fail-closed to no-capture; key/IP/auth fail-closed.

### Module E — Observability, Prompt Logging & Usage: IMPLEMENTED (request-oriented; no traces)
- Ledgers: `RequestLog` (in-app per-AI-request; `models/request_log.py:22`), `ApiRequestLog`
  (public aggregates, no payloads; `models/api_key.py:223`), `PromptLog` (immutable prompt↔response,
  Fernet ciphers, `MAX_BODY_CHARS=512K`; `models/prompt_logging.py:137`), `ExportEvent`,
  `UsageDailyAggregate` (rollup-owned; `usage_aggregate.py:20`). Writers: `request_logs.py`,
  `generation.py:659-695`, `public_gateway/service.py:352-398`. NULL = unknown, never 0-filled.
- Correlation without spans: internal `trace_id = conversation|generation id`, public `trace_id =
  request_id` (uuid4hex), plus `session_key`, `generation_id` (internal = `messages.id`, public =
  deterministic `uuid5(request_id)` with `uq_prompt_logs_request_delivery` dedup). **No
  `Span/Trace/Step` tables; tool/retrieval/agent steps not inspectable.** Prompt↔response linkage
  is per-row complete (tokens/cost/latency persist even when bodies un-captured/expired).
- Latency: `latency_ms` everywhere + TTFB + thinking span; errors classified; provider revalidation
  probes; cache metrics in-process (client-side evictions unobservable); guardrail events +
  counters; key `last_used_at` + key analytics merging both ledgers.
- Retention/redaction/access: per-row `expires_at` (NULL = keep), expiry job NULLs ciphers;
  F9 precedence (org-wins, most-restrictive TTL, `zero_retention` vetoes capture); excerpts capped
  2000 chars + `redact_text`; bodies never in logs/emails/exports (metadata-only exports + CSV
  formula-injection guard); settings `PromptLogs.Manage`, listing `Read`, bodies `ViewContent`
  (org content-view audited), export `Read + Analytics.Export`; scores read gated.
- Capture config: `PromptLoggingSetting` (XOR user/org, `enabled/mode(global|keys)/capture_in/out/
  retention_days/version`) + `KeyTarget` allow-list + `KeyOverride` force-on/off/inherit; personal-
  key traffic resolves personal setting only, org-key org setting only; global-enabled refuses
  explicit force-off (422).

### Module F — Conversations & Compaction: IMPLEMENTED (production)
- `Conversation` (`models/conversation.py:19`): user-owned (no `org_id`), provider/model refs,
  fork lineage (`parent_conversation_id`, `branch_from_message_id`, `branch_name`), `active_leaf_
  message_id` (Rules C/D, circular FK). `Message` (`models/message.py:54`): tree
  (`parent_message_id`, `version_number` + `uq_messages_sibling_version`, `ck_no_self_parent`),
  partial uniques (one active assistant, `client_key` idempotency), usage/cost/token/latency/TTFB/
  thinking cols, `metadata_["compaction"]`, `error/error_code`. `Role` incl. `SUMMARY`
  (adapters never see it; tokens NULL). `MessageVersion` + `GenerationRun` history.
- Branching: `next_sibling_version` (counts deleted), `_resolve_parent` (default live leaf),
  `active_path` (ancestors-only, stops at deleted), `conversation_tree/path`, `_resolve_select_tip`
  (failed/cancelled are valid tips), `select_message`, siblings/children, retarget-after-delete;
  fork copies ≤cutoff re-linking attachments; edit = new USER sibling + child; regen = new sibling.
- Sharing: `ConversationShare` token link; `_load_public` exposes every live branch/root incl.
  failed/cancelled, excludes SYSTEM/deleted/empty; cached, view-count outside cache, revoked/expired
  fail-closed 404; read-only viewer.
- Context (`compaction.py`): `estimate_assembled` (`chars//4 + 8/msg + media`), per-kind media
  reserves, `resolve_context_window` (model wins → repo → None, never hardcoded),
  `latest_applicable_summary` (deepest SUMMARY on path, coverage frontier), `_history_blocks`,
  `assemble_context` ([system]+[summary-as-system]+tail+pending). Consumers: `run_chat`,
  `_setup_generation`, `start_child_assistant` ensure-budget paths.
- Compaction: manual `POST /{id}/compact` (≥20% else 422), auto at ≥80% (`ensure_budget`,
  two-phase lock: snapshot → summarize adapter-direct with reasoning forced off → re-validate tip/
  coverage/version-fence → SUMMARY node under `covered_through`, originals never rewritten).
  Branch-aware (ancestors-only; divergent branches never inherit). Failed/cancelled preserved.
- Streaming lifecycle: `GenerationManager` spawn/run (10-chunk/1s flush, TTFB, cancellable race,
  `_store_final` usage/cost/TTFB/thinking/session/key/run/log/promptlog/guardrail-post,
  `_reconcile_key_policy`), `sweep_stale_running` on start; gateway `start_generation` (409 under
  lock, IntegrityError adopt-winner), `stream/reattach_events`, `cancel_generation`, regen.

### Module G — Background Jobs: PARTIAL (in-process only; no distributed queue)
APScheduler `BackgroundScheduler` (`services/jobs/scheduler.py:412 JOB_DEFS`): provider-health 24h,
usage-rollup 1h, ops-cleanup/account-deletion/promptlog-cleanup 1d; repo-sync 6h
(`model_repository/scheduler.py:34`). Valkey `locked_sync` non-blocking; per-item try/except;
no per-job retry/backoff; no job-status table (logging + `emit` counters only); idempotent by
construction (upserts, `delete WHERE`, purge guards, ledger dedup). **No ARQ/Celery; GenerationManager
in-memory single-process (scale-out explicitly unimplemented); prompt-log queue single thread,
`MAXSIZE=1000`, `put_nowait` drop-on-full.**

### Module H — Storage, Files, Qdrant: local-disk IMPLEMENTED; S3/Qdrant NOT IMPLEMENTED
- `Attachment` rows (`models/attachment.py:17`): `storage_path` relpath never serialized,
  `extracted_text`; engine (`gateway/attachments.py`): `storage_root()` mkdir, traversal-guarded
  read, magic-byte sniff, kind detect, 25MB cap, stdlib+pypdf extraction (PDF/DOCX/XLSX/PPTX/CSV/
  TXT/MD/JSON, 100k truncation), Whisper transcription via provider creds, ffmpeg frame/audio
  (graceful None). API: multipart upload, metadata, `FileResponse` serve, delete-only-unsent.
  Injection as `[Attached document "…":body]`; history mirror for compaction parity.
- **S3 absent** (boto3 = Bedrock only). **Qdrant/pgvector absent** (zero backend refs); embeddings
  exist only as a provider endpoint with no retrieval caller; knowledge search = Postgres FTS
  (`ConversationSearchEntry` TSVECTOR + GIN; `services/search.py` rank + owner scoping).

### Module I — Auth, AuthZ, Workspaces: IMPLEMENTED (org = workspace; no workspace table)
- `Organization` (+`root_user_id`, `status/max_spend`, `audit_retention_days`), `Membership`
  (root/state), `PermissionSet(+Permission)` / membership/team links, `Team` (flat, owns nothing),
  `TeamMembership` (by membership), `Invitation` (invite/request, 7d TTL), `AuditLog`, `Notification`
  (`models/organization.py`). `User` (`models/user.py`): local/Google, `platform_role`,
  preferences JSONB, 15-day deletion grace. ~60-code catalog in 9 groups + prerequisite ladder
  (`orgs/common/guards.py:30-151`); `effective_permissions` = direct ∪ team (root = all; stranger =
  ∅, 404 never 403); grant-what-you-lack blocked; seed Owner/Approver/Member sets.
- Ownership: personal = `user_id`-owned + `org_id NULL`; org = `org_id`-scoped (providers, keys,
  guardrails, prompt-logs, retention). **Conversations/messages user-only**; org visibility via
  analytics/audit roles. API-key admin perms (`Keys.*`); key-scoped guardrail/prompt-log assignment
  additionally requires `Keys.Assign`. Resource sharing = public conversation links only.
- **Missing for agent-platform authz:** no `Agent/KB/Document/Prompt/Memory/Tool/Deployment/Step/
  Trace` tables; no per-resource permission primitives (only per-key model allow-list and per-key
  guardrail/prompt targeting).

### Module J — Agents, Tools, Workflows: NOT IMPLEMENTED (transport-only tool passthrough exists)
- In-app sends never include tools; compaction reserves zero tool tokens; `supports_tool_calling`
  is unenforced metadata in-app.
- Public plane: `UnifiedRequest.tools` → adapter `chat_stream(tools, tool_choice)` (OpenAI/
  Anthropic/Responses/Bedrock; Gemini text-only by design); unsupported-tool-model → 403, never
  silent strip. **Execution is client-side; gateway never executes.** No tool-call ledger
  (`avg_tool_calls_per_request` = null/untracked). Frontend `ToolCall.tsx` is a presentational
  placeholder fed by `metadata.tool_calls` the backend never emits.
- MCP/LangGraph/crewAI/autogen/workflow-engine/checkpointing/planning/memory-store/approvals:
  zero app-code hits (only infra skill servers, docs, Laya ML checkpoints, cache `cachePoint`).

---

## Section 4 — Database Inventory

Base: `db/base.py:15-30` — UUID PK `TimestampedModel` + `SoftDeleteMixin` (`is_deleted/deleted_at/
deleted_by`); exception `security_audit.event_id` PK. Migrations: 3 revisions, **single linear head**
`229b12f96076 → 38aa765cebc8 (tree) → c41d7e2a9b03 (summary role)** (verified `alembic heads`).

| Domain | Tables (all exist) | Tenant scope | Notable constraints |
|---|---|---|---|
| orgs/users/teams | `organizations, memberships, permission_sets, permission_set_permissions, membership_permission_sets, teams, team_memberships, team_permission_sets, invitations, audit_logs, notifications` (+`users, password_reset_tokens`) | org is tenant | live-uniques (slug/email/name), `(org,user)` live-UQ, team keyed by membership |
| providers/models | `providers, models(=AIModel), provider_catalog, model_repository, model_repository_sources, model_repository_sync_runs, canonical_model` | user XOR org (`ck_providers_owner_scope`) | `(provider_id,model_id)` UQ, `(model_key)` UQ, Fernet creds |
| keys | `api_keys, api_key_policies, api_key_ip_rules, api_key_model_permissions, api_request_logs` | user + nullable org | prefix+hash UQ, one-live primary/default, `(key,type,cidr)` UQ, `(key,provider,model)` UQ |
| requests/usage | `request_logs, export_events, usage_daily_aggregates` (no FKs), `scores` (Langfuse-subset) | user and/or org cols | XOR owner check (scores) |
| conversations | `conversations, messages, message_versions, generation_runs, conversation_shares` | **user-only** | sibling-version UQ, no-self-parent, one-active-assistant, client_key UQ, SUMMARY role |
| prompt logging | `prompt_logging_settings, prompt_logging_key_targets, prompt_logging_key_overrides, prompt_logs` | user XOR org | live-UQ per scope, `(request,generation)` delivery UQ |
| guardrails | `guardrail_policies, guardrail_rules, guardrail_evaluator_configs, guardrail_assignments, guardrail_triggers` | user XOR org | live-UQ per scope |
| governance/legal/privacy/security | `provider_policies, abuse_reports, legal_documents, legal_acceptances, consent_records, retention_policies, dsr_requests, dsr_events, security_audit(append-only, no FKs), incidents, legal_requests, vulnerability_reports, complaints, subprocessors, benchmark_runs, purge_audit_log` | mixed | DSR state machine, legal immutability |
| search/files | `conversation_search_index` (TSVECTOR+GIN), `attachments` | user-owned | — |

**Absent (verified):** `workspaces/workspace_id`, `agents`, `tools`, `documents`, `knowledge_*`,
`chunks`, `prompts`, `memory`, `retrievals`, `traces/spans`, `subscriptions/invoices/plans`,
`teams-budget/user-budget` tables. **Schema gaps for V2:** no workspace entity (reuse `org_id` or
add table); no immutable `UsageEvent` ledger (attribution rides request/message rows); no
agent/tool/prompt/memory/KB/eval tables; no vector extension.

---

## Section 5 — API Inventory

Conventions: thin routers → `api/*/service.py`; auth `require_active_user` (in-app),
`api_key_required` (public), `platform_admin_required` (admin), `_intake_guard` rate-limit
(public intake); cross-owner misses → 404 oracle; error envelope + `Retry-After` on 429.
~100 backend test files cover gateway, tree, compaction, guardrails, keys/IP, rate limits,
prompt-logging (7 files), scope isolation, orgs/teams, registry, discovery, streaming regen.

Priority endpoints (method, path, purpose, auth/scope, service):
- Providers: `POST/GET /api/v1/providers`, `GET/PATCH/DELETE /{id}`, `POST /draft-validate|
  /register|/{id}/validate|/{id}/discover`, `GET /{id}/security` — personal; `providers/service.py`.
- Org providers/models: `api/orgs/providers/router.py` 9 routes — org membership+perm;
  `orgs/providers/service.py`.
- Models: `POST/GET/PATCH/DELETE /api/v1/models[/{id}]` — personal; `models/service.py`.
- In-app gateway: `POST /api/v1/gateway/chat|/stream`, `GET /stream/{gen_id}` (+reattach),
  `POST /generations/{id}/cancel`, `GET /generations/by-client/{key}` — owner; `gateway/service.py`
  + generation engine.
- Public: `POST /v1/chat/completions|/responses|/messages|/images/generations|/images/edits|
  /videos/generations`, `GET /v1/me|/models` — key auth; `public_gateway/service.py`.
- Keys: 10 personal routes (CRUD+rotate/policy/ip-rules/model-perms/analytics) + 8 org routes —
  `keys/service.py`, `keys/organization_service.py`.
- Conversations: CRUD+pin+messages+usage+active-generation+branches+tree+path+select+
  `POST /compact` (`conversations/router.py:33-152`); messages: history/generations/regenerate/
  activate/siblings/children (`messages/router.py`).
- Prompt logs: settings+keys CRUD, logs list/export/`{id}`/delete/purge, retention
  (`prompt_logging/router.py:28-149`); 7 test files.
- Guardrails: policies/templates/from-template/effective/triggers/`{id}`{clone,enable,disable,
  test}/evaluators/assignments + `health/laya` (`guardrails/router.py:52-226`).
- Analytics: personal summary/timeseries/breakdown/models/heatmap/performance/conversations/widgets/
  export; key analytics + platform; org overview/member analytics (cost needs `ViewCost`).
- Search `GET /api/v1/search|/status`; attachments multipart + serve + delete-only-unsent;
  exports (sync, cap 200) with `export_events`; scores (Langfuse-subset); repository stats/sync/map;
  benchmarks aggregate-only.
- Platform: auth (signup/verify/login/google/refresh/logout/me/restore/forgot/reset), orgs
  (members/teams/sets/invitations/requests/audit/budgets), settings, privacy (consents/retention/
  DSR), security, notifications, shares, catalog, governance, legal, incidents (public intake +
  admin), admin streams/aggregates, health (+cache).

---

## Section 6 — Frontend Inventory

33 routes (`frontend/src/app/**/page.tsx`): `/`, `/c/[conversationId]`, `/providers`, `/api-keys`,
`/analytics`, `/prompt-logs`, `/guardrails` (+Table/FormDialog/EditDrawer/TriggerHistory/
KeyGuardrails/TemplateGallery/`policyLogic.ts`), `/organizations/[id]` (members/teams/sets/keys/
providers/analytics/audit/budget sections) + `/invites`, `/settings` (profile/provider-auth/
sessions/retention/privacy-consents/data-rights/chat-prefs/orgs), `/admin`, `/share/[token]`
(+`PublicConversationView`), `/invite/[token]`, auth/*, `/legal*`, `/trust*`, `/docs*`,
`/notifications`, `/health`. Chat components under `app/components/chat/*` + `ai-elements/*`;
charts under `components/charts/*`.
State/API: domain `services/*.ts` over `apiRequest`; SSE `streamChat/streamGeneration/cancel/
getActiveGeneration` + gapless reattach; zustand `auth/org/chat/settings/glass`; React Query 30s
stale; scope switch invalidates `SCOPE_KEYS`. E2E: 52 specs + `tests/chat-ux.spec.ts`, serial
workers, trace-on-retain, `.auth/state.json` setup project.
Integration points for new modules: extend `organizations/[id]` section pattern; add
`services/<domain>.ts` + `hooks/use<Domain>.ts` + query-key registries; reuse `apiRequest`, SSE
helpers, `ActiveContext`; guardrail/prompt-log UIs already org-aware (a new `workspace_id` FK +
XOR check mirroring `prompt_logging.py:37-41` is the backend prerequisite).

---

## Section 7 — Infrastructure & Dependencies

Postgres 17 (mandatory, all state), Valkey 8 pinned (optional-by-design: sessions, cache, locks,
rate windows, generation pointers; `cache_enabled=false` runs without), Laya sidecar
(adjacent-mandatory; `LAYA_URL`, 5s timeout, semaphore 20), local disk (attachments; 25MB cap),
in-process APScheduler (no external scheduler/workers). No Qdrant/pgvector/S3/ARQ/nginx/
monitoring in compose or code. Backend deps of note: FastAPI, SQLAlchemy, `apscheduler`, `redis`,
`boto3` (Bedrock only), `pypdf`, `httpx` (120s adapter timeout, redirects disabled), `cryptography`
(Fernet), `geoip2` optional (graceful fallback). Frontend: Next 16.3.5, React 19, Tailwind,
zustand, React Query, Playwright. Tests: pytest+httpx+fakeredis (~120 files, isolated
`TOLLMS_TEST_DB` + forced `VALKEY_DB=15`), vitest colocated, Playwright serial.

---

## Section 8 — Requirement-by-Requirement Gap Analysis

### Req 1 — Key-specific intelligent routing: PARTIAL (restrictions done; selection absent)
Exists: `ApiKeyModelPermission` allow-list + `_eligible_models`/`model_allowed` enforcement;
`resolve_model` exact-or-404/multi-422; capability gates (never silent); repo-grade capability/
context/price metadata; costing engine. Missing: per-key routing flag/default/prefs
(cost/quality/latency weights), user-override policy, scorer `select_model(eligible, reqs, prefs)`
run **after** allow-list/capability filter and **before** `build_adapter`/`check_request`
(fail-closed), decision observability (`routing_decision` metadata). DB: routing columns/table off
`api_keys` + decision log. API: key CRUD fields + optional `routing:{}` + response metadata (both
planes share selector). FE: routing on/off, default, sliders, decision inspector, chat auto-badge.
Infra: none (in-process arithmetic; Valkey 30s pattern reusable). Security: validate weight ranges;
log denials distinctly from choices. Tests: scorer matrix + unchanged 404/422/403 shapes + E2E.
**Complexity: Medium. Dependencies: none.**

### Req 2 — Provider reliability: PARTIAL (errors/ids done; retries/breakers absent)
Exists: no-silent-fallback resolution; `ErrorCode` envelope + `classify_provider_failure` (no
trace leaks); `request_id` + failed-row/error_code capture; `STREAM_INTERRUPTED` + cancellable
driver; 24h health job + throttled `request_revalidation`. Partial: fixed 120s timeout; health not
consulted per-request; streaming interrupt has no resume envelope. Missing: bounded jittered
retry (retryable codes, replayable/non-streaming only, `Retry-After`-aware) re-entered **after**
reservation accounting (reuse `_release_reservation`); per-provider+model breaker in Valkey with
half-open via `validate_credentials`; per-endpoint timeout budgets; stream-interrupt envelope
(bytes-delivered + resumable flag). DB: none (breaker ephemeral; optional health history on
`providers`). API: consistent `retry_after` + request_id on streaming errors. FE: retryable-vs-
terminal rendering, request_id on failures, interrupt banner + partial retention. Security: cap
attempts against ledger; never blind-retry media; keep messages classified. Tests: fault-injection
matrix + no-double-spend + no-swap asserts. **Complexity: High. Dependencies: shared Valkey.**

### Req 3 — Workspace-owned agent platform: NOT IMPLEMENTED — new module (evidence-based)
No agent tables; ownership is user/org scoping; execution substrate single-process. Reuse:
guardrail versioning/assignment/trigger pattern (template for instructions+bindings), key
allow-lists+budgets, catalog+capability gates, conversation tree+compaction, ledgers+analytics,
org authz. Missing: agent CRUD, immutable published versions, tool/memory/KB/guardrail bindings,
execution limits, perms, conversation settings, publish lifecycle, chat + external-API surfaces.
**Recommendation: new `services/agents/` + `api/agents/`** — not an extension of conversations
(history mechanics), guardrails (policy evaluation), or keys (credential scope). Start in-process
behind a `GenerationManager`-style runner with iteration caps; extract to workers when needed.
DB: agents + immutable versions + bindings + membership/perms + runs/audit; FKs to models/
providers/orgs/conversations/guardrails. FE: agent studio (largest cost) + chat + run inspector.
Infra: Phase 1 in-process OK; durable runs need queue + run-state persistence (fix single-process
first). Security: instruction+tool+knowledge+input injection model; tool allow-lists; approvals;
tenant scopes; tool-secret separation; full audit. Tests: version immutability, perms, lifecycle,
caps, injection containment. **Complexity: Very High. Dependencies: Req 4 + Req 5 (+ Req 6-L1).**

### Req 4 — Tool execution: transport IMPLEMENTED; server-side NOT IMPLEMENTED — Very High
Exists: `UnifiedRequest.tools` → adapter `tools/tool_choice` (OpenAI/Anthropic/Responses/Bedrock;
Gemini text-only by design); 403 on unsupported (never silent); guardrail invocation corpus (names+
args). Gateway never executes (client-side). Missing: tool registry (workspace/HTTP/MCP), per-tool
perms/timeouts/JSON-schema validation, human approval, loop controller (iteration+spend caps),
result persistence + audit, secret store. Integration: `services/tools/` executor between tool_calls
response and next model call; MCP as one backend behind the HTTP-tool interface; streaming =
annotate-don't-withhold (guardrail precedent). DB: definitions, credential refs, bindings/perms,
approvals, run steps/results. FE: builder/tester, approval inbox, run timeline. Infra: egress
allow-list (extend redirect-disabled client), per-call timeouts, concurrency caps; durable queue.
Security (highest): SSRF, secret exfiltration via args, output injection (scan outputs), unbounded
loops, full audit. **Complexity: Very High. Dependencies: Req 3 bindings (or standalone runner),
Req 2 retry/breaker patterns, guardrail arg/output scans.**

### Req 5 — Prompt management & versioning: NOT IMPLEMENTED — Medium
Prompts are hardcoded constants (`SUMMARY_INSTRUCTION`, `compaction.py:174`); no library table;
log `version` fields are capture versions, not templates. Missing: workspace library, versioned
`{{variable}}` templates, immutable published rows, playground (render/dry-run/model-compare),
publish/rollback, perms, prompt↔agent links, eval hook. Reuse: guardrail versioning pattern,
`_prepare` composer pattern, PromptLog+analytics as eval sink. Integration: `services/prompts/`
renderer (validated, no code exec); agents/compaction reference versions by id; playground reuses
chat runner. DB: templates + immutable versions + variable schemas + associations. FE: library,
diff/history, variable editor, side-by-side playground, publish controls. Security: variable
validation/escape + length caps; no cross-org enumeration; published immutability = auditability.
Defer dedicated eval harness (group PromptLog by version first). **Complexity: Medium.
Dependencies: none (dependency of Req 3).**

### Req 6 — Memory: history/working IMPLEMENTED; semantic/episodic/procedural NOT IMPLEMENTED
Exists: working memory = context assembly; history = tree + SUMMARY compaction; coarse user/org
isolation. Missing: typed store (extract/validate/dedup/importance/retrieve/expire/delete/
provenance), 4 scopes, correction flow, per-agent config. Strategy — Layer 1 (Low, with Req 3):
per-agent memory config + correction-aware compaction (edits invalidate SUMMARY coverage; today
append-only markers). Layer 2 (High, last): separate retrieval service injecting cited facts via
`_history_blocks`; never a second history system. DB: L1 config cols; L2 facts table (scope keys,
embedding ref, importance, expires_at, provenance, correction lineage). Security: scope-key every
row, enforce at retrieval; tombstone corrections (purge precedent). Tests: 4-scope × users matrix,
correction propagation, expiry sweep, compaction non-regression. **Dependencies: Req 3; existing
`supports_embeddings` adapters for L2.**

### Req 7 — Knowledge Base & RAG: NOT IMPLEMENTED — Medium (4–6 wks), no Qdrant needed
Exists: stdlib extraction, Attachment rows+disk, `embed()` endpoint, `assemble_context` injection
point, FTS index+ranking+cache pattern, `supports_embeddings` flags. Missing: documents/chunks/
embeddings tables, pgvector, chunker, ingest job, hybrid retriever, citations, KB perms, re-index.
Plan: `kb_documents` + `kb_chunks(embedding vector, …)` with pgvector HNSW; reuse `extract_text`+
`save_bytes`; background ingest (queue/APScheduler, never inline); hybrid `ts_rank_cd`+cosine
top-k as system block with `[source: doc#chunk]` citations in `ensure_budget`. DB: extension +
migration + GIN+HNSW. FE: KB pages + citation chips. Security: workspace XOR, chunk secret-redaction,
DSR coverage. **Single-store Postgres; no graph DB.**

### Req 8 — GraphRAG/KAG: NOT IMPLEMENTED — DEFERRED (explicit)
Zero graph/entity/traversal code; only tree-walk + judge-prompt patterns reusable. Ship KB first
with `entities:[]` JSONB stub (no index) for backfill-free v2; graph = Phase 2 (entities+edges +
recursive CTE/AGE). Deferred because: all-greenfield, KB+FTS+compaction covers ~80% recall, graph
doubles permission/DSR surface, needs measured KB baseline first. **Complexity: Large (8–12 wks
standalone).**

### Req 9 — Advanced observability & evaluation: PARTIAL (ledgers done; traces/evals absent)
Exists: triple ledgers + trace/session/generation correlation keys, `Score` (Langfuse-subset),
aggregate-only `BenchmarkRun`, `emit` counters, retention engine. Missing: `traces/spans/steps`,
datasets/experiments/configs, online eval runner, trace UI, SLO alerts. Plan: additive
`traces(id,trace_id,workspace)` + `spans(trace→parent,kind,latency,tokens,cost)` deriving existing
`trace_id` (no backfill break); `eval_datasets/runs/items` → `Score` sink; trace drawer on
`/prompt-logs`, eval tab on `/analytics`; keep benchmarks aggregate-only. Spans must honor
`zero_retention`/`expires_at` and never store bodies when capture is off; watch queue drop rate
before eval scale. **Complexity: Medium (3–5 wks +2 for datasets). Dependencies: fix queue
drop (#2) before scale.**

### Req 10 — Budgets/quotas/governance: PARTIAL (key+org done; teams/users/agents/alerts absent)
Exists: `ApiKeyPolicy` (budgets, rpm/rph/rpd, tpm/tpd, daily/monthly, per-model overrides), org
`max_spend` hard cap (`org_cap_usd`), Valkey reserve/reconcile + `postgres_deny` fallback,
RBAC `ViewUsage/ViewCost`, privacy/DSR/legal/incident frameworks, `_notify`+`Notification`.
**Verified gap: zero budget-notification hits.** Missing: team/user/agent pools, threshold
alerts/webhooks, agent-execution budget, dashboard/projections. Plan: `budget_pools(scope,limit,
window,notify_at_pct)` reusing window math; hook `enforce_chat_policy`+reconcile; `budget.threshold`
→ `_notify` + webhook; bars on `/api-keys`, `/organizations/[id]`, `/admin`. **Complexity:
Small–Medium (2–4 wks). Dependencies: immutable usage ledger hardening for billing-grade use.**

### Req 11 — Multimodal: backend IMPLEMENTED; frontend render UNVERIFIED — Small
Exists: adapter images/edits/transcription/speech/video (OpenAI), video (Bedrock), vision+audio+
video (Gemini, `responseModalities=[TEXT,IMAGE]`, b64 caps); media flags + media cost columns;
attachment detect/extract/transcribe/ffmpeg-graceful pipeline; reserves; `_history_blocks`
native-vs-transcript fallback; inline-image persistence; `_media_breakdown` costing. Missing/
unverified: chat render of image/audio/video outputs (backend persists, FE render not traced);
video playback; audio player; Gemini tools (intentional); exact dims/duration (reserves
approximate-by-design). Plan: nullable `dims/duration` on Attachment; render `attachments[]`
from terminal payload; keep 25MB cap, magic-byte/traversal guards, SVG-sanitize on serve.
**Complexity: Small (1–2 wks + FE verify).**

### Req 12 — Semantic caching: NOT IMPLEMENTED — DEFERRED, reject semantic by default
Provider prefix-cache (planned/marked/billed) is the only cache; `gateway_response()` reserved
with zero call sites; no similarity code. If ever built: exact-match first (workspace-scoped,
opt-in per key, short TTL, model+params pinned, `usage_estimated`), semantic second (≥0.97,
never for tool/privileged/zero-retention traffic). Deferred because: prefix-cache captures safe
savings with zero correctness risk; semantic risks staleness, cross-tenant leakage, poisoned
attribution; no embedding consumer exists yet; measure `PromptLog` query clustering first.
Exact-match alone ≈ 1 wk when justified. **Complexity: Medium (3–4 wks) + ongoing risk.**

---

## Section 9 — Cross-Feature Architecture

### Dependency matrix
| Feature | Depends on | Reuses existing module |
|---|---|---|
| Intelligent routing (R1) | Model catalog, virtual keys | Gateway, provider repository, costing |
| Provider reliability (R2) | Reservation ledger, Valkey | Gateway adapters, error taxonomy |
| Agent platform (R3) | Gateway, prompts, tools, guardrails | Auth, conversations, catalog, observability |
| Tool execution (R4) | Agent bindings, egress, approvals | Gateway transport, guardrail hooks, budgets |
| Prompt management (R5) | Workspace permissions | Guardrail versioning pattern, chat runner |
| Memory L1/L2 (R6) | Agents (attach point), embeddings | Conversations, compaction, FTS |
| Knowledge base (R7) | Attachments, embeddings, compaction | Storage, model repo, search |
| GraphRAG (R8, deferred) | KB tables + eval harness | Tree-walk, judge prompt, retriever iface |
| Observability+evals (R9) | Ledgers, queue | PromptLog, Score, retention engine |
| Governance pools (R10) | Usage accounting, limits | Virtual keys, rate limits, notify |
| Multimodal render (R11) | Attachment pipeline | Adapters, media flags, reserves |
| Semantic cache (R12, deferred) | Embeddings, ledgers, policy gate | Cache key registry, CachingPlan |

### Dependency graph
```
Providers/Adapters ─┬─ Attachments(disk+extract) ─┬─ Compaction/assemble_context ─┬─ GenerationManager ─┬─ RequestLog/ApiLog/PromptLog ─┬─ Analytics(personal+org)
                    ├─ CachingPlan(prompt) ────────┤                               ├─ Scores/Benchmarks ──┘
                    ├─ Limits/Valkey(reserve) ────┴─ KeyPolicy(enforce) ──────────┘
                    └─ ModelRepo(sync 6h) ── capability gates/costing ─────────────┘
                                    │
        R5 prompts ──→ R1 routing ──→ R3 agents ──→ R4 tools ──→ R6-L2 memory
        R2 robustness ─┴─────────────→ R7 KB ──→ (R8 graph deferred)
        R9 spans/evals ──→ R10 pools      R11 render      R12 cache deferred
```

### Shared services (do not duplicate)
`gateway/attachments.py`, `gateway/{key_policy,limits}.py`, `gateway/caching.py`,
`generation.py` manager, `prompt_logging/{queue,capture,resolution}.py`, `cache/{keys,manager}.py`,
`conversations/compaction.py`, `observability/events.py`, `model_repository/*`, `core/{exceptions,
egress,crypto}.py`, `orgs/common/guards.py`, 404-oracle helpers, `compile_context`, trace/session
minting, `estimate_assembled` char rule.

### Bottlenecks
1. `GenerationManager._active` in-memory + per-conversation `conv_lock` — single-process; restart
   orphans drivers (sweep marks FAILED).
2. Prompt-log queue `MAXSIZE=1000`, single thread, drop-on-full — ledger loss under burst.
3. Single-process APScheduler + Valkey locks — no distributed scheduling.
4. Context assembly reads bytes per row per send (single-pass `prebuilt_tail` mitigates).

### Circular dependencies
None at import time (all cross-layer refs are lazy/function-level). Real but non-cyclic inversions:
`services/generation.py:617-618` → `api.attachments.service`; `services/guardrails/llm.py:36-37`
→ `api.models/providers.service`; routers (`admin`, `public_gateway`, `attachments`, `health`) →
engines. Sanctioned direction is `api → services → models`.

### Modules that must stay independent
Adapter-per-family (factory only); analytics purity (`analytics/*` aggregation vs `api/*` shaping);
`models/*` (no service/api imports); `core/{exceptions,egress}` leaves; personal vs org analytics
(different trust roots — never merge queries).

---

## Section 10 — Technical Debt & Risks

### Critical
1. **Single-process generation registry** (`services/generation.py:13-15,183-196`). In-memory
   `_active` + `asyncio.Task`; Valkey holds pointers only. Multi-replica = duplicate/orphaned
   drivers. Documented as unimplemented worker handoff. *Relevance:* R3/R4 durable runs, R7 ingest,
   R9 eval runners, R11 long-polls all amplify it. Fix before any of those scale.
2. **Prompt-log queue drop-on-full** (`services/prompt_logging/queue.py:30,236-250`). `put_nowait`
   → `dropped_full`, warn, return `"dropped"`; fail-open by design. Burst eval/KB traffic silently
   loses audit rows; `postgres_spend` undercounts. *Relevance:* R9 completeness, R10 spend accuracy.
   Add depth alert + spill-to-disk before R9 scale.

### High
3. **services→api layer inversion** (`generation.py:617-618`, `guardrails/llm.py:36-37`,
   `jobs/scheduler.py:31` vs stated one-way boundary). Couples engines to HTTP layer; blocks
   service reuse in workers/evals. Fix: move `persist_inline_images`, provider-credential access
   into `services/`; keep `api/` thin. *Relevance:* R7/R9 background jobs.
4. **Tenant-scope split** (`conversations/service.py:46-54` user-only vs `orgs/analytics` org
   attribution on `RequestLog.org_id`; `member_analytics` excludes personal traffic). Every
   workspace-scoped feature (KB docs, budgets) must choose user|org explicitly, never implicitly.
5. **Valkey-best-effort cancel** (`generation.py:8-11,244,828-833`). Outage degrades to DB +
   in-process; cross-process cancel lost; 25-chunk poll cadence. Correct cleanup, fragile signaling.
   *Relevance:* R11 media long-polls.
6. **No public-plane idempotency header** (`Idempotency-Key`: zero hits; public `request_id`
   server-generated). Client retries can double-bill before reconcile. *Relevance:* add with R10.

### Medium
7. **Multi-commit transaction boundaries** (gateway send, `_store_final`, `_purge_user_data`
   per-user commits). Partial-failure orphans mitigated by reconcile + sweep; KB ingest must be
   doc_id-upsert idempotent, not cross-table transactional.
8. **Unbounded `parts` list on very long streams** (`generation.py:388` flush never raises). Add cap
   + truncate marker (mirror `MAX_TEXT_CHARS`).
9. **Org-analytics per-row `db.get` loops** (`orgs/analytics/service.py:224,467,476`) — fine at
   roster scale; paginate for large orgs. `chain_rows_through` O(history) per send — acceptable with
   compaction; monitor KB-inflated histories.
10. **Conversation listing index** — `ix_conversations_user_created` suffices now; add partial
    `(user_id, updated_at) WHERE NOT is_deleted` when KB adds doc listings. No pgvector index yet
    (R7 adds HNSW).
11. **Fail-open consistency is deliberate** (`postgres_spend`→0, `org_cap_usd`→None, IP→closed).
    Keep; document per-surface.

### Low
12. Secrets hygiene good (ids-only logs, redacted excerpts, metadata-only exports + CSV-injection
    guard). KB spans/chunks must pass through capture redaction, never raw into Valkey/span attrs.
13. Scheduler conflation (token cleanup + prompt-log expiry + deletion under "cleanups 1d") is
    correctly separate jobs; KB reindex should reuse this scheduler, not a new daemon.

---

## Section 11 — Recommended Implementation Sequence

1. **Req 5 (prompts, Medium) + Req 2 (robustness, High)** — independent, unblock everything; prompts
   become agent instructions, retries/breakers become the tool-call pattern.
2. **Req 1 (routing, Medium)** — needs only existing catalog/allow-list; parallelizable with (1).
3. **Req 7 (KB/RAG, Medium)** — self-contained vertical proving pgvector + ingest + hybrid retrieval
   + citations; creates the eval baseline R8/R12 need for any future decision.
4. **Req 9-spans (Medium) + Req 10-pools (S–M)** — additive tables on proven ledgers; fix queue
   drop (#2) first; idempotency header rides with pools.
5. **Req 3 (agents, Very High)** — consumes 5+1; start in-process with caps; fix single-process
   generation (#1) + layer inversion (#3) during this phase, not before (avoids speculative infra).
6. **Req 4 (tools, Very High)** — attaches to agent runtime; threat-model update + egress allow-list
   first.
7. **Req 6-L2 (memory, High)** — last; L1 correction-aware compaction rides with (5).
8. **Req 11 render (Small)** — anytime; backend complete.
9. **Req 8 graph / Req 12 semantic — deferred** until KB precision/recall and query-clustering data
   justify them; keep `entities:[]` stub and `gateway_response()` reservation.

Why not the brief's order: routing/reliability/prompts are dependency-free and de-risk the two
Very-High items; KB must precede graph/semantic-cache decisions with measurements, not opinions;
agents must precede tools/memory (they are the attach point).

---

## Section 12 — Unanswered Questions

**Need product-owner decisions:**
1. Workspace model: new `workspaces` table or `org_id` reuse for KB/agents/prompts ownership?
2. Public-share whole-tree exposure (incl. failed/cancelled) — confirmed intended? Redaction policy?
3. Streaming guardrail-post audit-only — accepted residual risk, or invest in pre-stream speculative
   scanning?
4. Semantic-cache correctness tolerance and GraphRAG v1 scope — accept deferral recommendations?
5. Billing provider / plan model for any future monetization (no code exists).
6. Break-glass org recovery + root-transfer flow requirements.

**Need architectural investigation:**
7. Multi-replica deployment target (worker handoff vs sticky sessions vs external queue)?
8. Embedding provider + vector Dimensionality standard for KB/memory (or per-model)?
9. Prompt-log queue depth/loss SLO under eval-scale burst (measure before R9).
10. `parent_key_id`/`routing_strategy` intended semantics (failover chain vs weighted)?

**Need runtime verification (requires live creds; not done — discovery used no provider calls):**
11. Per-provider timeout/large-payload behavior, streaming interrupt shapes, actual cache-hit
    discount realization on invoices.
12. Frontend media-output rendering state (code path not fully traced).
13. Laya latency/accuracy under production traffic; JEV/LLM-judge evaluator usage in the wild.

---

## Section 13 — Reference Index

| Area | Key files |
|---|---|
| App/boot | `backend/src/tollms/main.py:56-69,118-228`, `backend/Dockerfile:31`, `docker-compose.yml:1-84` |
| Auth/session | `core/{dependencies:28-166,sessions.py:1-8,security.py:1-109,crypto.py:1-28,passwords.py}` |
| Errors/egress/ratelimit | `core/{exceptions.py:22-278,egress.py:32-81,rate_limit.py}`, `core/config.py:14-168` |
| Providers | `api/providers/{router:27-123,service.py:56-766,organization_service.py}`, `models/provider.py:22-92` |
| Models/catalog | `api/models/*`, `api/repository/*`, `models/{registered_model:21-146,model_repository:28-165,canonical_model:23-42,provider_catalog:18-43}`, `services/model_repository/{sync,lookup,mapping,canonical,scheduler}` |
| Gateway in-app | `api/gateway/{router:24-124,service.py:1082-2275,schemas.py}`, `services/generation.py:1-894` |
| Gateway public | `api/public_gateway/{router.py:31-326,service.py:96-1653,schemas.py}`, `services/api_keys/keys.py:34-443` |
| Enforcement | `services/gateway/{key_policy.py:66-312,limits.py:1-640,caching.py:1-180,costing.py:82-140,model_resolution.py:119-210,factory.py:29-88,dispatch.py:15-40,translators.py,unified.py:15-36,api_logs.py:114-398}`, `services/gateway/adapters/{base:96-340,openai,anthropic,gemini,bedrock}.py` |
| Keys | `api/keys/{router:27-152,service.py:69-766,organization_service.py}`, `models/api_key.py:46-275` |
| Conversations/tree | `api/conversations/{router:30-152,service.py:221-647,compaction.py:1-894}`, `api/messages/*`, `models/{conversation.py:19-82,message.py:20-193,message_history.py:13-74,share.py:13-32}`, `api/shares/*` |
| Guardrails | `api/guardrails/{router:52-226,service.py:50-1066}`, `services/guardrails/{evaluation,resolution,enforcement,deterministic,laya,jev,openai_moderation,llm,notify}.py`, `models/guardrail.py:22-275`, `laya/{app,engine,mapping,questions,config}.py` |
| Observability | `api/{analytics,analytics_api,request_logs,prompt_logging,orgs/analytics,scores,benchmarks}/*`, `services/{request_logs,analytics/*,observability/events,cache/metrics,prompt_logging/{queue,capture,resolution,retention}}`, `models/{request_log,usage_aggregate,scores,prompt_logging}.py` |
| Orgs/authz | `api/orgs/{router:29-55,common/guards.py:30-388,members,teams,permissions,invitations,keys,providers,analytics,budgets,audit}/*`, `models/organization.py:34-260`, `models/user.py:36-128` |
| Storage/search | `api/{attachments,search,exports}/*`, `services/gateway/attachments.py:29-340`, `services/search.py:17-140`, `models/{attachment.py:17-46,search_index.py:12-49}` |
| Jobs | `services/jobs/scheduler.py:29-463`, `services/model_repository/scheduler.py:19-57` |
| Governance/compliance | `api/{governance,legal,privacy,security,incidents}/*`, `models/{governance,legal,privacy,security_audit,incidents,purge_audit}.py` |
| Frontend | `frontend/src/{app/**/page.tsx (33),services/api.ts:55-549,store/{auth,org,chat,settings,glass}.ts,hooks/use*.ts}`, `frontend/{playwright.config.ts:1-22,vitest.config.ts:1-7,e2e/*.spec.ts (52)}` |
| Rules/memory | `.opencode/rules/*.md`, `.opencode/memory.md`, `frontend/AGENTS.md`, `docs/{ARCHITECTURE,OPERATIONS,SECURITY}.md` |
