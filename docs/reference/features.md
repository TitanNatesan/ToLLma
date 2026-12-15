# ToLLma Features

> Implemented features in the current tree. Anything not listed is planned/deferred/not available; see [roadmap.md](roadmap.md) and architecture docs for details.

## Gateway and public API

- Six provider families: `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM` (any OpenAI-compatible base URL) behind one adapter/endpoint dispatch layer.
- Rust edge gateway (`gateway :8101`): `/v1/chat/completions` (JSON + SSE), `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, non-stream `/api/v1/gateway/chat`. Images/video routes return 422 on Rust by design.
- Python fallback edge (`gateway-python-legacy :8103`): full `/v1/*` including images/images-edits/video, in-app streaming/cancel/reattach, chat key/model pickers, attachments.
- API keys (`tma_sk_live_*`, shown once, SHA-256 at rest) with budgets (hard caps, no overage), fixed-window rate limits (rpm/rph/rpd/tpm/tpd), IP allow/deny rules, per-model permissions, expiry, routing strategies (`cost`/`quality`/`latency`, allow-list, override, decision audit), owner/org scoping, revocation tombstones.
- Idempotency (`Idempotency-Key`) with fingerprint claims/replay/conflict semantics; provider error normalization; deadline/request-id propagation; circuit breaker + bounded retries; SSE byte-compatible framing.
- Credential broker (`credential_ref` single-use 60s refs) between edge/runtime and platform; SSRF egress validation for provider base URLs; platform `SPEND_SNAPSHOT_URL`/Valkey fallback spend enforcement (missing counter zero, corrupt/outage fail-closed 503).

## Providers, models, repository

- Provider CRUD personal + org; wizard draft-validate/register; live validation and discovery; encrypted credentials (KEK envelopes), masked responses, security/reliability views; health sweep + throttled failure revalidation.
- Registered models with pricing per-1M, context/output limits, capability flags, endpoint metadata; repository lookup suggestions.
- Models.dev-only global model repository sync (startup + 6h, lock-guarded, idempotent, last-known-good preservation, raw snapshots, sync history) and provider catalog with logos/docs metadata/connection templates.
- Embedding model registry (user/org/platform-scoped, live probe/dimension verification) and admin embedding-service control (status/config plan/switch/download/downloads/benchmark/models).

## Chat and workspace

- Streaming conversations with active message tree: regenerate creates sibling versions, edit creates new branch nodes, select switches active leaf, delete retargets, tree/path/siblings/children APIs, per-conversation active generation `200 null`.
- Model-aware progressive compaction (auto 0.80/manual 0.20 thresholds, summary nodes, path-specific, context assembly), reasoning display, attachments (image/audio/video/document with media parts + extracted text fallback), conversation pinning.
- Conversation search (PostgreSQL full-text index), public read-only share links (complete tree, read-only viewer, excludes sensitive metadata) with expiry/revoke/rotate, server-rendered exports (MD/JSON/PDF, analytics CSV/XLSX/JSON, export audit history).
- Prompt logging (opt-in, encrypted, per-workspace/key precedence, zero-retention veto, retention body expiry, metadata exports), scores, request logs, and refs-only traces/spans with `/traces` inspector.
- Memory facts with per-scope pinning/recall/correction/expiry.

## Authentication, organizations, teams, RBAC

- Email/password (argon2), mandatory email verification, age confirmation, Google OAuth (PKCE/state), signup anti-enumeration generic response, forgot/reset password, session rotation/reuse detection/absolute+idle bounds/per-user cap/revoke, fresh-confirmation destructive actions, 15-day account deletion with reminders/purge/restore, security audit log and KEK status/revoke-all endpoints.
- Organizations, flat teams, allow-only permission sets (system clone-only + custom), invitations/approval flows, member suspend/remove/self-leave, root protections/transfer safeguards, org providers/keys/budgets/analytics/audit, org key issuance with pool allocation and assignment, conversation visibility policies with audited content views.
- Admin platform aggregation (usage/cost/tokens/cache/media/errors/health SSE/providers/models/users/API keys) with strict aggregate-only privacy boundary.

## Knowledge bases, RAG, inference sidecars

- KB CRUD/documents/reindex/jobs/retrieval config/retrieve-test; native text extraction (PDF/DOCX/TXT/CSV/MD/JSON/XLSX/PPTX) + local PaddleOCR PP-OCRv5 mobile with PDF rasterization; native-text routing for non-PDF formats; chunking strategies with provenance; fixed embedding model pin per KB; UI embedding model picker restricted to servable models.
- Per-model Qdrant collections (`<kind>__<model_key>`), payload ids only, PG-first 5-step retrieval with server filters and tenant validation; tombstone-first purge sweeper with read-back confirmation; embedding migration dual-write/backfill/cutover/rollback/retire.
- Self-hosted embeddings via `embd` (sentence-transformers + optional TEI for BERT-compatible models; catalog of bge-small default, EmbeddingGemma gated, Qwen3-VL multimodal, MiniLM multilingual) with disk preflight, commit-or-keep switch, dimension guard.
- Local `ocr` (operator gate `OCR_CAPABILITY_CONFIRMED`), `laya` guardrail judge.

## Agents, tools, MCP, guardrails, evals, prompts

- Agents with versions (draft/published/archived), publish/rollback/archive, grants, tool/KB/guardrail bindings, execution limits; persisted bounded executor through gateway adapter path; runs/steps/events/cancel; public invoke platform-origin only; session test invoke; idempotency/owner attribution.
- Tools registry (HTTP/MCP/builtin, JSON schema validation, encrypted credentials, test invoke, invocation audit with args hash only), MCP server discovery/calls, egress SSRF guard + pinned DNS + redirect validation, output sanitization, pre/post guardrails, approval workflow (no self-approve, expiry/resume).
- Secrets vault write-only with versions and access audit.
- Guardrails: deterministic scans (secrets/PII/prompt injection/tool action/unsafe output/structured output), remote evaluators (Laya, OpenAI moderation, JEV), optional LLM escalation, policy resolution (global/provider/model/key assignments, org mandatory-wins, global enforcement locks), pre/post enforcement, triggers/notifications/templates/clone/test, evaluator health/validation.
- Evals: datasets/items/runs/results/compare/failures, OCR/embedding metrics; benchmarks; prompt templates/versions/associations/render/test/compare/agent slots.

## Guardrails limitations and security notes

- Streaming post-guardrail blocks cannot withhold delivered tokens (audit-only); guardrail outage follows `failure_action`; Rust edge local policy resolution staged (remote seam live); Laya accuracy modest; no MFA; pre-auth `/v1` limiter unimplemented; production deployment not authorized. See [`../security/security-limitations.md`](../security/security-limitations.md).

## User experience

- Next.js UI routes: chat workspace, providers wizard, API keys, analytics (UTC range label), organizations/teams/permissions, knowledge bases, agents, tools, prompts, guardrails, evals, memory, prompt logs, traces, settings (profile/appearance/chat/account/sessions/logging/privacy/retention/cookies/data rights/orgs/danger zone), notifications, admin, health, public share/legal/trust/docs pages.
- Glass design system with light/dark themes, command palette/shortcuts, toast stacking, responsive/mobile accommodations, accessibility primitives.

See [`../DOCUMENTATION_INDEX.md`](../DOCUMENTATION_INDEX.md) for detailed design docs.
