# 08 — Platform & Workspace Architecture

`platform-workspace` (`backend/apps/platform_app/main.py`, compose `:8000`) is a single Python FastAPI deployable hosting two logical partitions: **platform** (identity, tenancy, keys, budgets, providers/models registry, compliance/privacy/security, admin analytics) and **workspace** (conversations/messages, KB/RAG, agents/runs, tools/MCP, prompts, evals, guardrails, memory, traces, prompt logs, exports/search/shares/benchmarks). It is the sole PostgreSQL writer and the canonical owner of background pipelines.

This document summarizes subsystem architecture and cross-cutting behaviors. Low-level designs are under `docs/design/` and referenced per section.

## Composition and middleware

- Entrypoint `create_app()` constructs FastAPI with fail-closed boot gates (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`), configures core ports, installs CORS (`BACKEND_CORS_ORIGINS` + localhost dev extras), exception handlers, CSRF middleware, security headers, and access log middleware.
- Lifespan (`backend/src/tollms/api/lifespan.py`, `backend/apps/platform_app/main.py`): connects Valkey, clears non-durable generation cache (does **not** sweep stale generations — that belongs to gateway), starts model-repository scheduler, operations scheduler, registers KB purge backends, starts outbox relay + KB ingest pipelines, starts prompt-log queue. Shutdown reverses these and stops generation drivers without sweeping.
- Router mounts include all `api/*/router.py` surfaces, internal seams (`/internal/v1/*`), and temporary gateway-owned mounts (`public_gateway`, `gateway`, `attachments`) for bootability. The monolith `backend` service is deleted; `gateway-python-legacy` and Rust `gateway` serve edge traffic.

## Identity, sessions, and authentication

- **Users & roles**: `users` table with `platform_role` (`USER` / `PLATFORM_ADMIN`), email verification state, age confirmation, deletion lifecycle fields (`deletion_scheduled_for`, notice stages), password hash (argon2), Google OAuth linkage, preferences.
- **Sessions**: Valkey-only session records at `tollma:session:{sid}` with per-user set `tollma:sessions:{user_id}`; absolute lifetime (default 90d), idle timeout (default 8h), per-user session cap (default 10). Access JWT short-lived (15m default) + refresh token rotation with reuse detection that revokes the whole session family; logout deletes session. Cookie auth (`access_token`/`refresh_token` HTTP-only) and Bearer access token both accepted by `get_current_user`.
- **Auth dependencies** (`core/dependencies.py`): `get_current_user` (session/auth paths), `require_verified_user`, `require_active_user` (verified + not pending deletion + age confirmed — default feature gate), `platform_admin_required` (platform admin only; org roles never widen it), `require_fresh_confirmation` (password or recent Google session for destructive actions).
- **Auth endpoints** (`api/auth/router.py`): signup, verify email, confirm age, resend verification (cooldown), login (lockout), Google OAuth login/callback (PKCE/state), refresh, logout, `/me`, restore account, forgot/reset password. **Generic signup response (DEF-QA-07)**: signup returns generic `200 SignupAccepted` (`accepted`, `verification_sent`, `message`) without cookies for duplicate emails and for all new signups in production (`environment` starting `prod`); non-production new signups keep `AuthResponse` + debug token for local/e2e flows. Validation runs before duplicate lookup; duplicate emails never mutate account state or send mail; concurrent unique-index race rolls back to the generic result.
- **Abuse protection**: Valkey fixed-window auth rate limits and login lockout (hashed email+IP digest; fail-closed when Valkey unavailable). Email routing (`services/email/service.py`): pytest capture, local sandbox redirect to `SMTP_FROM`, otherwise SMTP when configured else outbox log.
- **OAuth/SMTP**: optional external dependencies; absent Google credentials return 503-style config errors; absent SMTP delivers to outbox/log.

Low-level design: [`../design/authentication-and-authorization/README.md`](../design/authentication-and-authorization/README.md).

## Organizations, teams, and permissions

- Data model: `organizations` (single `root_user_id`), `memberships` (state machine active/suspended/removed/invited/pending), `teams` (flat, own nothing), `team_memberships`, `permission_sets` + `permission_set_permissions` (allow-only codes; system sets clone-only), `membership_permission_sets`, `team_permission_sets`, `invitations`, `audit_logs`, `notifications`.
- Effective permissions = union of direct permission sets and team sets for ACTIVE memberships. No direct permission-to-user edges; grant ≤ granter's effective set. System permission sets are immutable/clone-only; system-set names rejected for mutation (`DEF-QA-06` regression note).
- Resource scoping: personal rows use `user_id` with `org_id IS NULL`; org rows carry `org_id`. Cross-owner/cross-org reads return 404 (no existence oracle). Root transfer, suspension key/session revocation, last-root protections, org membership checks implemented in `api/orgs/` subpackages and `services/orgs/`.
- Org provider/key/budget/analytics/audit endpoints live under `/api/v1/orgs/{org_id}/...`; org keys are issued by authorized org admins, bound to exactly one org and assigned to an active member. Usage attribution derives `org_id` server-side from the key, never caller hints.
- Org lifecycle: delete/disable requires no remaining members; account deletion blocks if user is sole root of an active org; purge transfers root or blocks. DEF-QA-06: duplicate org names remain display labels, slug unique; workspace switcher renders unique `/<slug>`.

## API keys, policies, and budgets

- API keys `tma_sk_live_*` generated once, stored as SHA-256 hash only, shown once; prefix/mask in UI. Tables: `api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions`, `api_request_logs`, `key_routing_configs`, `routing_decisions`.
- Policies include max budget, reset days, RPM/RPH/RPD/TPM/TPD, daily/monthly spend limits, expiry; IP allow/deny rules (deny wins, fail-closed when rules exist and IP missing); model permissions allow-list (empty = unrestricted); owner/assignee active checks; revocation tombstones in Valkey (`tollma:keytomb:*`) outliving compiled context cache.
- Budgets: pools (`budget_pools` with rolling or calendar-month windows), events, durable holds (`budget_holds` statuses held/settled/refunded/expired, 300s default TTL, idempotent on request_id), spent = ledger actuals in window + OPEN holds only (settled excluded to prevent double-count). Fail-open legacy `check_pools` vs fail-closed `check_pools_closed` for new session-billed paths (agents/embedding probe).
- Key routing (`api/keys/routing.py` + `services/routing/selector.py`): per-key strategy (`cost`/`quality`/`latency`), allow-list, capabilities, explicit override; append-only decisions.

Details: [`../design/usage-and-billing/README.md`](../design/usage-and-billing/README.md).

## Providers, models, and model repository

- Provider CRUD supports personal and org tiers; credential payloads Fernet-encrypted (KEK envelopes), masked in all responses, never logged/cached; `GET /api/v1/providers/{id}/security` exposes posture (encryption status, KEK status), `GET /api/v1/providers/{id}/reliability` exposes breaker/health.
- Validation/discovery/probe: draft-validate (no persistence, runtime probe seam), create/update, validate, discover; provider `base_url` SSRF-checked via `core/egress.assert_safe_url`; probe errors sanitized. Model discovery enriches metadata/capabilities/limits from model repository.
- Models registry (`models`/AIModel): model id, display name, endpoint metadata (`primary_endpoint`, `supported_endpoints`), per-1M pricing fields, context/output limits, capability flags, `repository_model_key`/snapshot, active state. Repository lookup suggests pricing/capabilities at registration.
- Model repository: global synced catalog from Models.dev only (`provider_catalog`, `canonical_model`, `model_repository`, `model_repository_sources`, `model_repository_sync_runs`). Sync is lock-guarded (`LOCK_REPO_SYNC`), startup + 6h, idempotent canonical keys, per-record fault isolation, failed/empty runs preserve last-known-good, raw payloads stored. Provider catalog entries never imply gateway support or hold credentials. Detail: [`../design/providers-and-models/README.md`](../design/providers-and-models/README.md).
- Provider catalog endpoints expose models.dev providers/logos/docs metadata; connection templates are suggestions only.

## Conversations, messages, branching, and compaction

- Conversations and messages are user-owned always (never org/team owned, never transferred). Tables: `conversations`, `messages`, `message_versions`, `generation_runs`, `attachments`, `conversation_shares`, `conversation_search_index`.
- Message tree: every message is a version node with `parent_message_id` (self-FK `SET NULL`, NULL root, multiple roots allowed) and `version_number` (≥1; unique per non-root sibling family; roots service-sequenced). `conversations.active_leaf_message_id` persists selected path; active path derived by walking parents. Regenerate creates new assistant sibling; edit creates new user sibling + assistant child; deletion retargets leaf; select validates same-conversation ownership (404 oracle). Concurrency: `conv_lock`, partial unique active-assistant index, sibling unique violation → 409; `client_key` adoption returns same generation.
- `GET /api/v1/conversations/{id}/active-generation` returns `200 null` when conversation exists with no active/terminal generation; unknown/foreign conversation returns 404 (DEF-QA-08).
- Compaction: `Role.SUMMARY` message nodes; auto threshold 0.80 context window pre-send, manual `POST /api/v1/conversations/{id}/compact` threshold 0.20; summary parent = compaction-point leaf; originals never deleted; context assembly single implementation in `api/conversations/compaction.py` (system + latest applicable summary + uncovered tail + current request + tools).
- Attachments: immutable user-scoped storage URLs under `STORAGE_DIR`, MIME/size/magic validation, media passed to capable adapters, text extracted for documents, audio transcription fallback, history re-injects text; DELETE rejects sent attachments; cross-owner 404.
- Shares: token-scoped read-only public payload (`GET /api/v1/shares/public/{token}`), one conversation-scoped query, excludes ids/costs/tokens/attachments/provider ids/credentials; complete tree payload with active path; revoke/rotate/expiry; cached lookup 60s.
- Search: PostgreSQL full-text over `conversation_search_index` (mirrors messages, scope-filtered). Exports: server-rendered conversation Markdown/JSON/PDF and analytics CSV/XLSX/JSON, synchronous capped (200 conversations), audited via `export_events`.

Further detail: [`../design/conversations-and-knowledge/README.md`](../design/conversations-and-knowledge/README.md).

## Knowledge bases and RAG

- Tables: `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `embedding_models`.
- Ingestion (`services/kb/ingestion.py`): validate (MIME allowlist, size cap `KB_MAX_DOC_BYTES`, magic sniff, sha256) → native text extraction (PDF/DOCX/TXT/CSV/XLSX/PPTX/JSON/MD) → OCR routing where needed (`ocr` service; PDF rasterized with pypdfium2 at `PDF_RASTER_DPI`, page cap) → normalise → chunk (strategies `fixed`, `sentence`, `section`, `table-aware`; provenance, table-atomic) → embed via `embd` → index into per-model Qdrant collection.
- **Native-text routing fix (DEF-QA-04):** non-PDF native formats route directly as `native-text` (unless `force_ocr` is set); native text with non-empty trimmed content is accepted without the OCR sufficiency floor; empty native docs fail with `VALIDATION_ERROR`; PDF/OCR results still enforce the sufficiency floor.
- **Embedding model picker (DEF-QA-05):** KB create UI fetches `/api/v1/embedding-models` and `/default`, renders a select of servable models (`is_active && status === "active" && dimensions != null`), preselects platform default if servable else first servable, disables unservable options, and disables Create with notices on empty/unservable/error states. KB creation pins `embedding_model_id`.
- Retrieval (`services/kb/retrieval.py`): PG-first 5-step protocol — authorize KB set in PG, resolve authorized chunk IDs in PG (client filters `page`/`section`/`doc_id` narrow only; unknown filters 422), embed query with pinned model, Qdrant search with server-built tenant+allow-list+pin filter, validate each point (membership/tenant/model; drop and fail closed on drift), serve text only from PG. Qdrant payload contains ids only (`org_id, user_id, kb_id, doc_id, chunk_id, embedding_model_id`) — no text/secrets. Per-model collections `<kind>__<model_key>`; dimension/space checks reject cross-space calls with 422.
- Embedding migration: dual-write/backfill/count-gated cutover/rollback/retire endpoints under `/api/v1/kb/{kb_id}/embedding-migration*`; collections separated by model space; no silent vector mixing.
- Deletion: tombstone-first purge order (PG tombstone → Qdrant delete → read-back confirm → storage object delete → hard delete rows); sweeper recovers crash leftovers; retrieval drops orphans.
- Memory (`memory_facts`, `memory_fact_embeddings`) uses the same embedding/Qdrant mapping discipline; `/api/v1/memory` CRUD/correction/recall-preview/delete with expiry.

Inference sidecars: [`../design/providers-and-models/inference-services.md`](../design/providers-and-models/inference-services.md).

## Agents, tools, MCP, approvals, secrets

- Agents: versions (`agents`, `agent_versions` with draft/published/archived pointer states, publish/rollback/archive), grants (`agent_grants`), bindings for tools/KB/guardrails, config `execution_limits` (defaults `max_iterations=10`, `max_tool_calls=10`, `max_cost_usd=1.00`, `max_duration_s=300`).
- Runs: `agent_runs`, `agent_steps`, `agent_approvals`. `services/agents/executor.py` bounded loop persists state first for cancel/restart/approval resume; model calls go through the existing gateway adapter/dispatch path (`build_gateway_model_call`); tool calls through `services/tools` registry; retrieval pins resolved per binding; attribution columns persisted and checked; budget holds via injected spend gate; approval park/decide/expire/resume with no self-approve.
- `POST /v1/agents/{agent_id}/invoke` (platform origin only) and `POST /api/v1/agent-runs/test` share gateway model call builder `_gateway_model_call`; `test_invoke` fix (DEF-QA-03) and failed-start transition to `failed` with `error_code="invocation_failed"`.
- Tools/MCP: `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations`. JSON-schema argument validation, SSRF egress validation + pinned DNS per request/redirect, pre/post guardrails, output redaction/truncation (4000 chars), approval requirement with no self-approve, audit rows hashing args (no secret args). MCP discovery/call over HTTP transport.
- Secrets: `secrets`, `secret_versions`, `secret_access_events` write-only vault; encrypted versions; masked responses; purpose-only access audit; executor-only resolution.

Detail: [`../design/agents-and-tools/README.md`](../design/agents-and-tools/README.md).

## Guardrails and evals

- Tables: `guardrail_policies`, `guardrail_rules`, `guardrail_evaluator_configs`, `guardrail_assignments`, `guardrail_triggers`; eval tables `eval_datasets`, `eval_items`, `eval_runs`, `scores`, `benchmark_runs`.
- Evaluation order: deterministic scans (`secret`, `pii`, `prompt_injection`, `tool_action`, `unsafe_output`, structure validation) → remote evaluators (`laya`, `openai_moderation`, `jev`) with policy timeout → optional LLM escalation; worst verdict wins; categories isolated per policy.
- Resolution: workspace-global/policy/key/provider/model assignments; org mandatory-wins; global enforcement locks key detachment; team membership never affects guardrails (no team scope).
- Enforcement: `check_pre` raises `ForbiddenError` on blocking verdict (category-only message), warn returns notice; `record_post` audit-first never raises; streaming cannot withhold output (blocked post recorded/notified); non-stream `buffer_then_inspect` can withhold; failure action allow/block per policy; sync bridge timeout (12s) fail-closed only for blocking pre policies with `failure_action=block`.
- `/internal/v1/guardrail-eval` exposes policy evaluation to gateways; guardrail config/credential validation admin/service paths under `/api/v1/guardrails`.
- Evals: dataset/items/run/results/compare/failures + OCR/embedding metric engines; worker runs evals; benchmarks stored.

Detail: [`../design/guardrails/README.md`](../design/guardrails/README.md).

## Admin analytics, observability data, compliance surfaces

- **Platform admin** (`/api/admin/*`, `services/admin/*`): aggregate-only analytics over messages/request logs/api logs/attachments/usage rollups. Privacy boundary enforced statically + runtime tests: admin never reads conversation content, prompts, titles, attachment bytes/extracted text, credentials, or API keys. Health endpoints/probe + SSE stream; daily `usage_daily_aggregates` rollup idempotent. Promotion via `scripts/promote_admin.py`.
- **Analytics**: user analytics `/api/v1/analytics/*` and platform/key analytics `/api/analytics/*` share the analytics engine; UTC range boundaries; frontend analytics range label now formats UTC explicitly (`Nov 30 – Dec 15, 2026 · UTC`, DEF-QA-11) so it matches API/export filenames.
- **Prompt logs/scores/traces**: opt-in encrypted prompt logging (default off; input/output capture default off; retention body expiry), per-workspace/key policy precedence; `scores` table for judgments (same-day rewrite semantics); `traces`/`spans` ref-only recorder (13 span kinds, fail-closed forbidden content fields) and `/traces` inspector; `prompt_logs` supports trace/session/status/level/cost/token filters and CSV/JSONL metadata export; content views audited.
- **Compliance/privacy/legal/security/governance/incidents**: consent records, retention policies (zero-retention veto), DSR requests/events, legal documents/acceptances/requests, immutable published docs, security audit log (`security_audit`), vulnerability/complaint/legal-contact intake, incidents/subprocessors/compliance case admin, governance provider policies/abuse reports, notifications, account erasure lifecycle (15-day grace, reminders, purge with legal-hold global gate).

## Background processing overview

- **APScheduler jobs** (`services/jobs/scheduler.py`): daily provider health validation, hourly usage rollup, 5-minute stale budget-hold expiry reconciler, daily reset-token cleanup, daily account deletion notices/purge; all lock-guarded (`LOCK_SCHEDULER`), exception-isolated, skipped under pytest.
- **Model-repository scheduler** (`services/model_repository/scheduler.py`): startup + every 6h sync under `LOCK_REPO_SYNC`.
- **Outbox relay** (`services/outbox/relay.py`): publishes `outbox_events` to Valkey Stream `tollma:events` with `MAXLEN ~ 100000`, publish-then-mark at-least-once, dedupe key `(request_id, event_id)`; money types `usage.recorded`, `hold.settled`, `hold.refunded` have partial unique `(request_id, type)` adopt rule. Only `platform-workspace` starts relay.
- **KB ingest worker** (`api/kb/ingest_worker.py`): lock-guarded (`LOCK_KB_INGEST`), `FOR UPDATE SKIP LOCKED` claim, startup recovery of orphaned jobs, 10-minute sweeper for >1h stuck jobs.
- **KB purge/sweeper**, **prompt-log queue** (`services/prompt_logging/queue.py` in-process bounded queue, fail-open drop counter), **stale-generation sweep** (gateway-python-legacy only; platform never sweeps; Rust gateway holds no generation state), **agent/approval sweep** (approval expiration helpers).

Detail: [`../design/background-processing/README.md`](../design/background-processing/README.md).

## Internal seams served by platform-workspace

`/internal/v1/key-context` (GET/POST), `/credential-mint`, `/credential/redeem`, `/credential/resolve`, `/spend-snapshot`, `/budget-reserve`, `/budget-settle`, `/budget-refund`, `/pool-check`, `/provider-entry`, `/model-entry` (GET legacy + POST scoped), `/pricing-snapshot`, `/model-list`, `/ledger-append`, `/prompt-log-append`, `/guardrail-eval`, `/summarize`. Contracts are defined by `docs/migration/contracts/*.schema.json` and [`../design/api/internal-api-contracts.md`](../design/api/internal-api-contracts.md). Auth: shared token + service identity + `X-Request-ID`.

## Known limitations / implementation notes

- Single uvicorn worker per deployable on compose; schedulers/relay depend on a single active replica (Valkey locks are crash-recovery dedup, not leader election).
- `platform-workspace` mounts gateway-owned routers as temporary bootability mounts; route ownership split is documented in [`03-container-and-service-architecture.md`](03-container-and-service-architecture.md#edge-route-ownership).
- Prompt logging defaults off; production signup generic path only exercised under monkeypatched tests; external providers/SMTP/OAuth are credential-gated.
- `Event`/span persistence is ref-only; no content in spans/prompt-log metadata; full Langfuse-style dataset/tag hierarchy is intentionally out of scope.
- The manual QA remediation status table is in [`12-observability-and-reliability.md`](12-observability-and-reliability.md#manual-qa-remediation-status).
