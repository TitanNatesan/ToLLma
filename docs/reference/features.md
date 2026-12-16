# ToLLma Features

> Implemented features in the current tree. Anything not listed is planned/deferred/not available; see [roadmap.md](roadmap.md) and architecture docs for details.

## Gateway and public API

- Six provider families: `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM` (any OpenAI-compatible base URL) behind one adapter/endpoint dispatch layer.
- **Dual public API edges (intentional split):** Rust edge gateway (`gateway :8101`) is the authoritative public LLM chat ingress: `/v1/chat/completions` (JSON + SSE), `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, non-stream `/api/v1/gateway/chat`; images/video routes return 422 on Rust by design. Platform (`platform-workspace :8000`, `api/public_gateway`) is the authoritative public media API edge: `/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` with its own direct-PostgreSQL API-key authentication/policy/guardrail/idempotency/accounting pipeline sharing canonical `provider-runtime` execution and canonical PostgreSQL accounting; it also serves in-app streaming/cancel/reattach/status, chat key/model pickers, attachments, and platform-origin agent invoke (all frontend calls use `apiBase()`). No Python public LLM chat gateway exists; Python legacy edge `gateway-python-legacy`/`:8103` removed. Cross-edge policy-drift risk and cross-edge parity contract-test ownership are tracked limitations/roadmap items.
- Canonical provider runtime (`provider-runtime :8102`): `/internal/v1/invoke` for all 10 adapter endpoints (chat_completions/responses/messages/converse, embeddings, images/generations+edits, audio/transcriptions+speech, video/generations; JSON/SSE), sampling/tools/tool_choice forwarding, typed usage/media/error mapping, runtime-owned bounded retry/circuit breaker; `/internal/v1/probe` for validation/discovery/health.
- API keys (`tma_sk_live_*`, shown once, SHA-256 at rest) with hard caps and budget pools enforced by canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`, transactional reserve/finalize/refund/snapshot), operational fixed-window rate limits (rpm/rph/rpd/tpm/tpd), IP allow/deny rules, per-model permissions, expiry, routing strategies (`cost`/`quality`/`latency`, allow-list, override, decision audit), owner/org scoping, revocation tombstones + platform context invalidation checked on cached gateway hits (immediate revocation/invalidation, fail-closed if Valkey check unavailable).
- Idempotency (`Idempotency-Key`) with fingerprint claims/replay/conflict semantics; provider error normalization with typed `ProviderHTTPError` (unknown model → HTTP 404 `MODEL_NOT_FOUND`, 402 payment required → non-retryable `PROVIDER_ERROR` fixed message `provider payment required`); deadline/request-id propagation; SSE byte-compatible framing incl terminal finish chunk with non-null `finish_reason` before usage/[DONE]; per-principal 20/60s fail-closed rate limits on mutating/high-risk routes.
- Credential broker (`credential_ref` single-use 60s refs) between gateway/platform callers and runtime; exact internal service-identity allowlists with service JWT binding; SSRF egress validation for provider base URLs (NAT64 `64:ff9b::/96`/IPv4-mapped IPv6 unwrapped and embedded IPv4 validated; image URL redirect validation, JEV numeric/DNS SSRF); credential masking + URL secret redaction; canonical accounting snapshots for spend (`SPEND_SNAPSHOT_URL` legacy setting retained, compatibility shims uncalled).

## Providers, models, repository

- Provider CRUD personal + org; wizard draft-validate/register; live validation and discovery; encrypted credentials (KEK envelopes), masked responses, security/reliability views; health sweep + throttled failure revalidation.
- Registered models with pricing per-1M, context/output limits, capability flags, endpoint metadata; repository lookup suggestions.
- Models.dev-only global model repository sync (startup + 6h, lock-guarded, idempotent, last-known-good preservation, raw snapshots, sync history) and provider catalog with logos/docs metadata/connection templates.
- Embedding model registry (user/org/platform-scoped, live probe/dimension verification) and admin embedding-service control (status/config plan/switch/download/downloads/benchmark/models).

## Chat and workspace

- Streaming conversations with active message tree: regenerate creates sibling versions, edit creates new branch nodes, select switches active leaf, delete retargets, tree/path/siblings/children APIs, per-conversation active generation `200 null`.
- Model-aware progressive compaction (auto 0.80/manual 0.20 thresholds, summary nodes, path-specific, context assembly), reasoning display, attachments (image/audio/video/document with media parts + extracted text fallback), conversation pinning.
- Conversation search (PostgreSQL full-text index), public read-only share links (complete tree, read-only viewer, excludes sensitive metadata) with expiry/revoke/rotate, server-rendered exports (MD/JSON/PDF, analytics CSV/XLSX/JSON, export audit history).
- Prompt logging (opt-in, encrypted, synchronous fail-open capture, per-workspace/key precedence, zero-retention veto, retention body expiry, metadata exports), scores, request logs (usage_ledger-backed), and refs-only traces/spans with `/traces` inspector.
- Memory facts with per-scope pinning/recall/correction/expiry; durable memory-embedding worker, Qdrant vector recall with lexical fallback for unindexed facts, reembed/rollback routes, sensitive-consent/scope/grant gates, agent memory hook.

## Authentication, organizations, teams, RBAC

- Email/password (argon2), mandatory email verification, age confirmation, Google OAuth (PKCE/state), signup anti-enumeration generic response, forgot/reset password, session rotation/reuse detection/absolute+idle bounds/per-user cap/revoke, fresh-confirmation destructive actions, 15-day account deletion with reminders/purge/restore, security audit log and KEK status/revoke-all endpoints.
- Organizations, flat teams, allow-only permission sets (system clone-only + custom), invitations/approval flows, member suspend/remove/self-leave, root protections/transfer safeguards, org providers/keys/budgets/analytics/audit, org key issuance with pool allocation and assignment, conversation visibility policies with audited content views.
- Admin platform aggregation (usage/cost/tokens/cache/media/errors/health SSE/providers/models/users/API keys) with strict aggregate-only privacy boundary.

## Knowledge bases, RAG, inference sidecars

- KB CRUD/documents/reindex/jobs/retrieval config/retrieve-test; native text extraction (PDF/DOCX/TXT/CSV/MD/JSON/XLSX/PPTX) + local PaddleOCR PP-OCRv5 mobile with PDF rasterization; native-text routing for non-PDF formats; chunking strategies with provenance; fixed embedding model pin per KB; UI embedding model picker restricted to servable models.
- Per-model Qdrant collections (`<kind>__<model_key>`), payload ids only, KB ingest dual-writes `kb_chunk_embeddings`, PG-first 5-step retrieval with server filters and tenant validation, RAG wired into agent runs (prompt slots/KB bindings/usage); tombstone-first purge sweeper with read-back confirmation; embedding migration dual-write + durable worker backfill + count-gated cutover/rollback/retire.
- Shared embedding executor: local `embd` rows or external BYOK provider rows via runtime canonical `embeddings` endpoint; embedding/OCR provider configs are internal-only validated.
- Self-hosted embeddings via `embd` (sentence-transformers + optional TEI for BERT-compatible models; catalog of bge-small default, EmbeddingGemma gated, Qwen3-VL multimodal, MiniLM multilingual) with disk preflight, commit-or-keep switch, dimension guard.
- Local `ocr` (operator gate `OCR_CAPABILITY_CONFIRMED`), `laya` guardrail judge.

## Agents, tools, MCP, guardrails, evals, prompts

- Agents with versions (draft/published/archived), publish/rollback/archive, grants, tool/KB/guardrail bindings, execution limits; **async invoke returns truthful 202 queued** with Fernet-encrypted persisted input; single platform durable worker claims/recovers/executes runs with real model seam via provider-runtime, real tools registry/MCP/approvals with stored HTTP endpoint, KB retrieval via rag.py, memory recall hook, guardrail bindings; approvals expire/resume; cancel; public invoke platform-origin only; session test invoke; idempotency/owner attribution; org-root gates + org audit.
- Tools registry (HTTP/MCP/builtin, stored HTTP endpoint, JSON schema validation, encrypted credentials, test invoke with approval-required tools honestly 422, invocation audit with args hash only), MCP server discovery/calls (`LIVE_BLOCKED=True`, loopback/private SSRF-blocked), same-scope MCP/secret binding rule, egress SSRF guard + pinned DNS + redirect validation, output sanitization, pre/post guardrails, approval workflow (no self-approve, expiry/resume).
- Secrets vault write-only with versions and access audit; org-root mutation gates.
- Guardrails: deterministic scans (secrets/PII/prompt injection/tool action/unsafe output/structured output), remote evaluators (Laya with real `/ready` 200/503, OpenAI moderation, JEV with numeric/DNS SSRF validation), optional LLM escalation, timeout precedence per-evaluator > policy > Laya default, policy resolution (global/provider/model/key assignments, org mandatory-wins, global enforcement locks), pre/post enforcement, triggers/notifications/templates/clone/test, evaluator health/validation, agent bindings applied.
- Evals: datasets/items/runs/results/compare/failures with durable worker executing **all 9 targets** (model_behavior, prompt_version, agent_version, retrieval_quality, retrieval_config, embedding_quality, ocr_quality, guardrail, tool_execution) with documented `input_ref` contract, `model_id`/`finished_at`, unsupported target 422, partial terminal; benchmarks; prompt templates/versions/associations/render/test/compare/agent slots.

## Guardrails limitations and security notes

- Streaming post-guardrail blocks cannot withhold delivered tokens (audit-only); guardrail outage follows `failure_action`; Rust edge local policy resolution staged (remote seam live); Laya accuracy modest; no MFA; pre-auth `/v1` limiter unimplemented; no mTLS (shared-token trust boundary + exact allowlists/service JWT binding); general provider-dial DNS pinning residual; single-active replica/worker and in-process streaming locality; **dual public edge policy-drift risk** (Rust LLM chat edge vs platform public media API edge run separate policy/guardrail/idempotency pipelines; cross-edge parity contract-test ownership is a follow-up); Rust XFF trust requires explicit `TRUSTED_PROXIES` (no implicit loopback/private trust) while Python platform keeps loopback/private default; production deployment not authorized. See [`../security/security-limitations.md`](../security/security-limitations.md).

## User experience

- Next.js UI routes: chat workspace, providers wizard, API keys, analytics (UTC range label), organizations/teams/permissions, knowledge bases, agents, tools, prompts, guardrails, evals, memory, prompt logs, traces, settings (profile/appearance/chat/account/sessions/logging/privacy/retention/cookies/data rights/orgs/danger zone), notifications, admin, health, public share/legal/trust/docs pages. All browser calls use `apiBase()` targeting platform `:8000`; docs pages show external chat base `:8101/v1` and media base `:8000/v1`.
- Glass design system with light/dark themes, command palette/shortcuts, toast stacking, responsive/mobile accommodations, accessibility primitives.

See [`../DOCUMENTATION_INDEX.md`](../DOCUMENTATION_INDEX.md) for detailed design docs.
