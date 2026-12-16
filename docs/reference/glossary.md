# Glossary

| Term | Meaning |
|---|---|
| **ToLLma** | Project/product name ("Toll to your Large Language Models & Agents"); Python package remains `tollms`. |
| **S1 / S2 / S3 / S4** | Historical logical service partitions: S1 public LLM edge (`gateway`), S2 provider-runtime, S3 platform, S4 workspace (S3+S4 co-hosted in `platform-workspace`). |
| **gateway** | Rust Axum edge (`:8101`), authoritative public LLM chat edge (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/api/v1/gateway/chat`; media 422 stubs). |
| **gateway-python-legacy** | **Removed** Python fallback edge (`:8103` deleted); no longer a Compose service. There is no Python public LLM chat gateway. |
| **Dual public edges** | Intentional current split: Rust `gateway` (`:8101`) = authoritative public LLM chat ingress; `platform-workspace` (`:8000`, `api/public_gateway`) = authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`) with own API-key policy/guardrail/idempotency/accounting pipeline. Both share canonical provider-runtime execution and canonical PostgreSQL accounting; policy-drift risk is a documented limitation. |
| **provider-runtime** | Canonical internal Python execution service (`:8102`) serving `/internal/v1/invoke` (all 10 endpoints, JSON/SSE) and `/probe`; runtime owns provider retry/breaker; no DB/workers/sidecar clients. |
| **platform-workspace** | Python deployable (`:8000`) hosting platform + workspace APIs, authoritative public media API edge, canonical PostgreSQL accounting, in-app streaming/attachments, schedulers + single durable worker; sole PostgreSQL writer/Qdrant client. |
| **Canonical accounting** | PostgreSQL `usage_ledger` + durable `budget_holds` owned by platform (`/internal/v1/accounting/{reserve,finalize,refund,snapshot}`, `services/accounting`): single financial authority with transactional/idempotent reserve/finalize/refund and legacy projections/outbox in same transaction. |
| **embd / tei / ocr / laya** | Internal ML sidecars: embeddings service (+ TEI text backend), PaddleOCR extraction, guardrail evaluator. |
| **UnifiedRequest** | Canonical internal request shape used by adapters/translators for all provider families/endpoints. |
| **Provider family** | `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`. |
| **Endpoint** | Canonical runtime supports 10 endpoints: `chat_completions`, `responses`, `messages`, `converse`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`; `primary_endpoint` selects adapter. |
| **KeyContext** | Compiled API-key auth/policy snapshot (owner/org, limits, IP rules, model permissions) cached 30s; Rust gateway cached hits check Valkey tombstone `tollma:keytomb:*` + platform invalidation `tollma:apikey:*` each hit and fail closed if unavailable (revocation/invalidation immediate; valid non-revoked hits still local). |
| **Idempotency-Key** | Optional request key with fingerprint-bound replay/conflict semantics. |
| **Hold / budget pool** | Canonical PostgreSQL `budget_holds` durable reservation lifecycle (held/settled/refunded/expired, checked atomically during reserve against caps/pools) and `budget_pools` caps (rolling/calendar month). Legacy Valkey hold/spend authority removed. |
| **Micro-USD** | Integer 1e-6 USD internal money math helper with ceiling conversion; canonical `usage_ledger` stores Decimal cost columns (NULL when unknown/unpriced), wire money is decimal strings per-1M tokens. |
| **Pricing pin** | Provenance marker on ledger rows (`models.dev:<updated_at>` / `registered-model` / null) preventing historical re-pricing. |
| **Spend snapshot** | Canonical `POST /internal/v1/accounting/snapshot` from `usage_ledger` actuals + open holds (backs Rust `/v1/me`); legacy `GET /spend-snapshot` and budget/pool/ledger seams are uncalled compatibility shims. Valkey no longer holds money counters/fallback. |
| **Credential ref** | Single-use opaque server-side reference (`vault:s3-cred:*` 60s TTL) exchanged gateway/platform↔runtime; provider-runtime router redeems broker refs via `/credential/redeem`, resolves local `provider:<uuid>` refs via `/credential/resolve`; exact `gateway`/`provider-runtime` caller allowlists. |
| **KEK** | Key-encryption-key for Fernet credential encryption; versioned `{kid,ct}` envelopes via `CREDENTIAL_KEKS`/`CURRENT`/`PREVIOUS`; v1 derived from `SECRET_KEY`. |
| **Outbox** | Durable same-transaction PostgreSQL `outbox_events` audit/idempotency table (money types `usage.recorded`, `hold.settled`, `hold.refunded` unique per `(request_id,type)`; `ledger.persisted` informational). Valkey Stream relay/`tollma:events` removed; no consumer in repo; daily `retention-purge` hard-purges rows older than `OUTBOX_RETENTION_DAYS` (180 days); `append_best_effort` rejects money events (`ValueError`). |
| **Durable worker** | Single platform thread (`services/jobs/worker.py`) running row-claimed passes: agent-runs, eval-runs, kb-ingest, kb-embedding-migrations, memory-embeddings. |
| **Active leaf** | `conversations.active_leaf_message_id` — selected tip of the message version tree; path derived by parent walk. |
| **Compaction summary** | `Role.SUMMARY` message node representing covered context tail, path-specific, no direct token/cost double-count. |
| **KB / RAG** | Knowledge base tables plus ingestion/chunking/pinned embedding/Qdrant retrieval protocol (PG-first 5 steps, ids-only payload). |
| **Embedding migration** | Dual-write/backfill/count-gated cutover/rollback/retire flow across per-model Qdrant collections. |
| **Guardrail policy/evaluator** | Policy config (enforcement/stage/failure_action/delivery_mode, timeout precedence per-evaluator > policy > Laya default) with deterministic/remote/LLM evaluators and triggers; Laya real `/ready` 200/503 readiness; agent bindings apply. |
| **Prompt logging** | Opt-in encrypted `prompt_logs` ledger with workspace/key precedence, zero-retention veto, body-expiry retention, scores/traces correlation. |
| **DEF-QA-xx** | Manual QA defect identifiers from baseline/updated register; all 11 resolved 2026-12-15 (evidence archived). |
| **BFF/SSR** | Next.js server-side rendering target `BACKEND_URL` to platform-workspace; browser uses host-mapped URLs. |
| **Platform admin** | User with `platform_role = PLATFORM_ADMIN`; aggregate-only admin surface, never content/credentials. |
| **Permission set** | Named allow-only bundle of governance permission codes; effective permissions = union of direct + team sets for active members. |
| **Out-of-band/approved residual** | Accepted risk/limitation recorded in `docs/security/security-limitations.md` with review trigger. |
