# Glossary

| Term | Meaning |
|---|---|
| **ToLLma** | Project/product name ("Toll to your Large Language Models & Agents"); Python package remains `tollms`. |
| **S1 / S2 / S3 / S4** | Logical service partitions: S1 edge gateway, S2 provider-runtime, S3 platform, S4 workspace (S3+S4 co-hosted in `platform-workspace`). |
| **gateway** | Rust Axum edge (`:8101`), authoritative chat-first public edge. |
| **gateway-python-legacy** | Python fallback edge (`:8103`), retains full `/v1` media and in-app streaming/cancel/attach endpoints. |
| **provider-runtime** | Internal Python execution service (`:8102`) serving `/internal/v1/invoke` and `/probe`; no DB/workers. |
| **platform-workspace** | Python deployable (`:8000`) hosting platform + workspace APIs and background pipelines; sole Postgres writer. |
| **embd / tei / ocr / laya** | Internal ML sidecars: embeddings service (+ TEI text backend), PaddleOCR extraction, guardrail evaluator. |
| **UnifiedRequest** | Canonical internal request shape used by adapters/translators for all provider families/endpoints. |
| **Provider family** | `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`. |
| **Endpoint** | Wire path of a model operation (`chat_completions`, `responses`, `messages`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`, `converse`); `primary_endpoint` selects adapter. |
| **KeyContext** | Compiled API-key auth/policy snapshot (owner/org, limits, IP rules, model permissions) cached 30s + tombstone. |
| **Idempotency-Key** | Optional request key with fingerprint-bound replay/conflict semantics. |
| **Hold / budget pool** | Durable `budget_holds` reservation mirror (held/settled/refunded/expired) and `budget_pools` caps (rolling/calendar month). |
| **Micro-USD** | Integer 1e-6 USD used in Valkey budget counters; wire money is decimal strings per-1M tokens. |
| **Pricing pin** | Provenance marker on ledger rows (`models.dev:<updated_at>` / `registered-model` / null) preventing historical re-pricing. |
| **Spend snapshot / fallback** | Rust edge spend source: platform `/internal/v1/spend-snapshot` when `SPEND_SNAPSHOT_URL` set, else Valkey lifetime counter fallback (missing=0, corrupt/outage=503). |
| **Credential ref** | Single-use opaque server-side reference (`vault:s3-cred:*` 60s TTL) exchanged edge↔runtime; provider-runtime router redeems broker refs, resolves local `provider:<uuid>` refs. |
| **KEK** | Key-encryption-key for Fernet credential encryption; versioned `{kid,ct}` envelopes via `CREDENTIAL_KEKS`/`CURRENT`/`PREVIOUS`; v1 derived from `SECRET_KEY`. |
| **Outbox / `tollma:events`** | Durable `outbox_events` table with relay publishing to Valkey Stream; at-least-once, dedupe `(request_id, event_id)`, money types unique `(request_id,type)`. |
| **Active leaf** | `conversations.active_leaf_message_id` — selected tip of the message version tree; path derived by parent walk. |
| **Compaction summary** | `Role.SUMMARY` message node representing covered context tail, path-specific, no direct token/cost double-count. |
| **KB / RAG** | Knowledge base tables plus ingestion/chunking/pinned embedding/Qdrant retrieval protocol (PG-first 5 steps, ids-only payload). |
| **Embedding migration** | Dual-write/backfill/count-gated cutover/rollback/retire flow across per-model Qdrant collections. |
| **Guardrail policy/evaluator** | Policy config (enforcement/stage/failure_action/delivery_mode) with deterministic/remote/LLM evaluators and triggers. |
| **Prompt logging** | Opt-in encrypted `prompt_logs` ledger with workspace/key precedence, zero-retention veto, body-expiry retention, scores/traces correlation. |
| **DEF-QA-xx** | Manual QA defect identifiers from baseline/updated register; all 11 resolved 2026-12-15 (evidence archived). |
| **BFF/SSR** | Next.js server-side rendering target `BACKEND_URL` to platform-workspace; browser uses host-mapped URLs. |
| **Platform admin** | User with `platform_role = PLATFORM_ADMIN`; aggregate-only admin surface, never content/credentials. |
| **Permission set** | Named allow-only bundle of governance permission codes; effective permissions = union of direct + team sets for active members. |
| **Out-of-band/approved residual** | Accepted risk/limitation recorded in `docs/security/security-limitations.md` with review trigger. |
