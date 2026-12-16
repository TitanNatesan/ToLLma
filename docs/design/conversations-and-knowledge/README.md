# Conversations, Knowledge Bases, and Memory — Low-Level Design

## Conversations and message tree

- **Modules**: `api/conversations/{router,service,schemas,compaction}.py`, `api/messages/{router,service,schemas}.py`, `api/gateway/` (stream/chat/tree services), `services/generation/{driver,finalize,runs,__init__}.py`, `services/conversation_reads.py`, models `conversation.py`, `message.py`, `message_history.py`, `generation_runs`.
- **Tables**: `conversations` (user_id owner, active_leaf_message_id FK, pin/rename/title), `messages` (role USER/ASSISTANT/SYSTEM/SUMMARY, status QUEUED/RUNNING/COMPLETED/CANCELLED/FAILED, parent_message_id self-FK SET NULL, version_number ≥1, content, attachments, usage/cost/latency/error fields, metadata JSONB, client_key), `message_versions`, `generation_runs`.
- **Ownership**: conversations/messages/attachments always belong to `user_id`; cross-owner access 404. Organizations never own conversations; org-key usage attribution lives on ledger logs.
- **Tree operations**:
  - `GET /api/v1/conversations/{id}/tree` → nodes + active_leaf_id; `/path` → active path root→leaf; `POST .../select {message_id}` sets `active_leaf_message_id` after ownership/conversation validation, else 404 (no repoint on stale/foreign/deleted selection).
  - `POST /api/v1/messages/{id}/regenerate` creates a NEW assistant sibling under same user request; old siblings/runs untouched; active leaf moves to new sibling.
  - `PATCH /api/v1/messages/{id}?key_id=` creates a NEW user sibling under same parent (multi-root allowed for root edits) plus new assistant child; key gate runs before mutation.
  - `DELETE /api/v1/messages/{id}` deletes node and retargets leaf to nearest live ancestor → newest live message → null.
  - `GET /api/v1/messages/{id}/siblings` and `/children` ordered by version; `GET .../history` and `/generations` expose per-node snapshots/runs (different grain from sibling nodes).
  - `GET /api/v1/conversations/{id}/active-generation` returns the active generation payload or `200 null` when conversation exists with no generation; unknown/foreign still 404 (DEF-QA-08).
  - Conversation fork (`GET/POST .../branches`) uses `parent_conversation_id`; orthogonal to message tree.
- **Concurrency**: per-conversation lock `conv_lock`; partial unique active-assistant index per conversation; sibling version unique violation maps to 409 `Conflict`; `client_key` unique per user adopts same-key retry; concurrent start while RUNNING returns 409. Leaf advances only after successful flush.
- **Generation lifecycle**: rows created QUEUED → RUNNING → terminal; `services/generation` owns in-process manager/buffers/subscribers in `platform-workspace`; provider calls use the canonical `provider_runtime` client (HTTP SSE when armed); terminal finalize writes message/generation rows and canonical accounting (transactional `usage_ledger` + hold + outbox + legacy projections) once per terminal path; cancel sets Valkey `cancel_requested` and closes upstream; `platform-workspace` startup/shutdown sweep marks stale QUEUED/RUNNING rows FAILED; partial output billed estimated/observed. Public edge uses `client_key`/message adoption and canonical accounting on platform seams.
- **Active generation/cancel endpoints** (`api/gateway/router.py`, platform `:8000`): `POST /api/v1/gateway/chat`, `/stream`, `GET /stream/{id}` reattach, `POST /generations/{id}/cancel`, `GET .../by-client/{client_key}`, `GET .../{generation_id}` (platform-owned; frontend calls `apiBase()` `:8000`; Rust edge implements only non-stream `/api/v1/gateway/chat`).

## Model-aware progressive compaction

- **Module**: `api/conversations/compaction.py` (single implementation); summary nodes use `Role.SUMMARY` (`c41d7e2a9b03` migration). Thresholds are module constants: AUTO 0.80 context-window pre-send single attempt (then re-validate); MANUAL 0.20 via `POST /api/v1/conversations/{id}/compact` (backend-enforced 422 invalid/below threshold, 409 busy/already compacted idempotent).
- **Window resolution**: registered model → repository lookup → unknown (manual 422 `INVALID_CONFIGURATION`; auto skips but substitutes summaries). Estimator: `len//4` + 8/msg overhead + media reserves (image 1000+1/KB, audio 500+1/512B, video 1500+1/512B bytes proxy) + tool reserve; output reservation separate at request build.
- **Summary node**: parent = compaction-point leaf, next version; metadata `compaction` stores trigger, model/window, tokens before/after; coverage tail ids (`prev_summary_id` chains); token/cost columns NULL to avoid double-count; path-specific (latest applicable deepest summary on active path; branches do not inherit).
- **Context assembly**: system/developer + latest summary as system + uncovered tail + current request + tools; native media when adapter supports it (transcript fallback), fail-closed on unreadable attachments. Summarizer injectable (`set_summarizer`); default calls the selected model through the canonical `provider_runtime` client with fit validation, ContextVar recursion guard, two-phase snapshot→release→summarize→revalidate→persist (stale → 409).
- **Sharing/exports**: summary nodes included distinctly; public share whitelist excludes metadata/attachments/costs; owner exports include full tree/history.
- **Limits**: single giant message transcript cannot summarize (clear 422); attachment reserve uses byte proxy; summarizer burns selected model tokens (documented).

## Attachments, shares, search, exports

- **Attachments** (`api/attachments/{router,service}.py`, `services/gateway/attachments.py`): `POST /api/v1/chat/attachments` validates MIME/extension/magic (`sniff_ok`), size `MAX_UPLOAD_MB`, stores immutable user-scoped path under `STORAGE_DIR`; GET/content/delete owned only (404 foreign); sent attachments undeletable; attachment kinds image/audio/video/document with adapter-specific native media parts; document text extraction stored; transcription fallback via provider audio endpoint when native audio unsupported; history re-injects extracted text always and media best-effort.
- **Shares** (`api/shares/`): `conversation_shares` token (urlsafe, hashed? stored token per model), expiry/revoke/rotate, lookup cache `tollma:share:{token}` 60s; public `GET /api/v1/shares/public/{token}` returns title/model/messages + complete tree DTO for token's conversation; excludes `user_id`, `session_id`, `client_key`, `api_key_id`, raw provider/model ids (names only), tokens, costs, latency/ttfb/thinking timings, `usage_estimated`, metadata, attachments, generation/version history, soft-delete markers, tokens; failed/cancelled nodes expose error strings only; SYSTEM/soft-deleted excluded. Creation gated behind warning confirmation dialog; public viewer read-only with local selection.
- **Search** (`api/search/`, `services/search.py`, `conversation_search_index`): PostgreSQL full-text index mirroring messages; scope-filtered queries; cache `tollma:search:*`; `/search/status` reports availability.
- **Exports** (`api/exports/`, `services/exporters.py`): `POST /api/v1/exports/conversations` (single/selected/all; MD/JSON/PDF via fpdf2), `GET /conversations/{id}`, `GET /analytics` (CSV/XLSX/JSON via openpyxl), `GET /history`; synchronous capped at 200 conversations; each writes `export_events`; CORS exposes `Content-Disposition`, `X-Export-Total-Count`, `X-Export-Truncated`, `X-Next-Cursor`.

## Knowledge bases and RAG

```mermaid
flowchart LR
    U["Upload PDF/DOCX/TXT/XLSX/PPTX/JSON/MD/image"] --> V["Validate: MIME allowlist, size, magic, sha256"]
    V --> EX["Native text extraction (PDF/DOCX/etc.)"]
    EX --> R["Per-page / per-format routing"]
    R -->|native sufficient or non-PDF native| N["Normalize + preserve structure"]
    R -->|image/insufficient native| OCR["ocr service (PaddleOCR PP-OCRv5)"]
    OCR --> N
    N --> C["Chunk: fixed/sentence/section/table-aware + provenance"]
    C --> E["Embed via embd pinned model"]
    E --> Q[("Qdrant collection <kind>__<model_key> + PG mapping rows")]
    Q --> RET["Retrieval: PG authz scope -> PG chunk allow-list -> Qdrant search -> validate -> PG text"]
```

- **Modules**: `api/kb/{router,service,schemas,ingest_worker,purge}.py`, `services/kb/{ingestion,chunking,indexing,retrieval,qdrant_store,rag,sweeper,raster,eval}.py`, `services/embeddings/client.py`, `services/embedding_mappings/mapping.py`, `api/embedding_models/`, `api/embedding_service/`.
- **Tables**: `knowledge_bases` (owner user/org, embedding_model_id pin, retrieval config), `kb_documents` (source metadata, sha256, status, version, storage_uri, extraction method), `kb_chunks` (chunk_no, chars, token_count, metadata provenance, status), `kb_ingest_jobs` (queued/processing/ready/failed, progress/error), `kb_chunk_embeddings` (model pin/mapping), `kb_embedding_migrations` (dual-write/backfill/cutover/rollback/retire state), `embedding_models` (registry rows owner/platform scoped, model_key, dimensions, status, is_active).
- **Ingestion** (`ingestion.py`, durable worker pass `kb-ingest` in `services/kb/ingest_worker.py`):
  - `validate_file`: MIME in allowlist (PDF, DOCX, TXT, CSV, MD, JSON, XLSX, PPTX, PNG/JPEG/GIF/WEBP), non-empty, ≤ `KB_MAX_DOC_BYTES` (default 100 MiB), magic sniff via attachment engine, extension kind; sha256 content hash; duplicate detection `(kb_id, content_hash)` + idempotency key (`IdempotentJobStore`/durable jobs).
  - Extraction: `route_input` decides native vs OCR; native extraction for PDF/DOCX/TXT/CSV/XLSX/PPTX/JSON/MD; PDF rasterization via pypdfium2 when native text insufficient (DPI `PDF_RASTER_DPI` 72–300, max pages `PDF_RASTER_MAX_PAGES`, per-page timeout `PDF_RASTER_TIMEOUT_S`, total 120s).
  - **Native-text fix (DEF-QA-04)**: non-PDF native formats (txt/csv/md/json/docx/xlsx/pptx) use `native-text` directly unless `force_ocr=true`; sufficiency floor (`text_sufficiency`, ~200 chars/alpha ratio) governs OCR/PDF results only; non-empty trimmed native text accepted and stamped `method="native-text"`, `enforce_sufficiency=False`; empty native content raises `VALIDATION_ERROR`. Fail-closed: corrupt/empty never flows to chunking/indexing; `ingest_document` returns failed result with reason; `require_indexable` raises for pipeline callers.
  - Normalization: control-char/whitespace cleanup, Unicode NFKC, structure preservation (headings/paragraphs/tables).
  - Chunking (`chunking.py`): strategies `fixed` (window+overlap), `sentence`, `section` (headings), `table-aware` (default; tables atomic, oversized table flagged single chunk); size capped by `KB_MAX_CHUNK_CHARS` (8000), target 2000 default, overlap default 200; every chunk carries provenance metadata (doc/version/page/section/reading order/char offsets/sha256/strategy/extraction method) and embedding model stamp; `estimate_tokens` shared from `services/tokens.py`.
  - Indexing: embed batches 32 texts/request via shared embedding executor (local `embd` using KB's pinned model, or external BYOK provider via runtime canonical `embeddings` endpoint); Qdrant upsert into per-model collection; mapping rows (`kb_chunk_embeddings`) link chunk↔point per model; **dual-write** to `dual_write_model_id` during embedding migration; durable worker pass `kb-embedding-migrations` backfills target collection rows in bounded batches.
- **Retrieval** (`retrieval.py`, `qdrant_store.py`): PG-first 5-step protocol:
  1. Authorize KB scope in PG (caller passes pre-scoped KB ids; cross-scope 404).
  2. Resolve authorized chunk IDs from PG (`authorized_chunks`); client filters only `page`/`section`/`doc_id` narrow, unknown filters 422 (never passed to Qdrant).
  3. Embed query with KB's pinned model; Qdrant search with server-built filter = tenant predicate + allowed chunk ids + model pin; dimension/space check rejects cross-space (422).
  4. Validate returned points (`check_payload`: membership + tenant + allowed ids + model); drift drops point, increments security counter, fails closed.
  5. Serve text from PG only (`load_texts`); Qdrant payload never stores text/secrets (`PAYLOAD_KEYS = org_id,user_id,kb_id,doc_id,chunk_id,embedding_model_id`).
  - `POST /api/v1/kb/{kb_id}/retrieve-test`: request query/top_k (≤50)/threshold/filters; permission-filtered (zero-retention scope requires content-view permission else refs-only citations); timeouts fail closed (retrieve probe cap 120s, ingest extract/index 600s cap).
- **Embedding migration**: endpoints create migration (target model), dual-write, backfill/cutover/rollback/retire with count gating; each model space is a separate Qdrant collection; no silent vector mixing; old collections untouched until retire. Backend supports per-scope embedding registry and admin embedding-service management (`/api/v1/embedding-service/status|config|switch|download|downloads|benchmark|models`).
- **Embedding model picker (DEF-QA-05, frontend)**: KB creation dialog loads `/api/v1/embedding-models` + `/default`; select options restricted to servable rows (`is_active && status === "active" && dimensions != null`), platform default preselected if servable else first servable, unservable disabled, distinct notices for empty/unservable/load-error; Create disabled unless a servable model selected; request body pins `embedding_model_id`.
- **RAG wiring**: `services/kb/rag.py` (KB selection/authz, retrieval assembly, guardrails, usage attribution) is wired into agent runs through `services/kb/runtime.py::retrieve_and_assemble_for_agent` and the agent worker retrieval plan (prompt slots/KB bindings honored, usage attributed). `services/kb/rag.py` is no longer uncalled.
- **Deletion/purge** (`sweeper.py`, `api/kb/purge.py`): tombstone document status first (fail-closed reads), delete Qdrant points per space, read-back confirm with bounded retries/backoff, delete storage objects, hard-delete chunk/mapping rows; unconfirmed point aborts before PG deletes; orphan points dropped at read time; crash leftovers recovered by sweeper/scheduler.
- **Eval helpers**: retrieval metrics Recall@K/Precision@K/MRR/citation/latency (`services/kb/eval.py`), OCR/embedding eval suites under `services/evals/` (executed through the 9-target eval worker).

## Memory

- Tables `memory_facts` (scopes user/org/agent, content, sensitivity/consent in provenance, supersede/correction links, expiry, embedding model pin), `memory_fact_embeddings` (per-model mappings with status/collection/point/attempts/error).
- Endpoints `/api/v1/memory` create/list/get/correct/recall-preview/delete (plus reembed/rollback routes); corrections supersede rather than mutate provenance; user corrections win; sensitive facts require explicit `consent=true` at write/correct/read and list/get gates (`include_sensitive` + `consent`); expiry sweep (`services/memory_expiry.py`) drops Qdrant points; 404-oracle scoping; scope authorization supports direct + team grants with viewer read-only (writes owner/org-root/editor), org-owned mutations require org root + org audit events; `agent_id` must belong to scope and matches agent grants.
- **Vector pipeline**: the durable worker pass `memory-embeddings` claims queued/failed `memory_fact_embeddings` rows, validates fact active/non-expired, decrypts content in memory, embeds via shared executor (local embd or external BYOK runtime embeddings), upserts an id-only Qdrant point, and marks indexed/failed with bounded attempts. `memory_runtime.recall_memories_async` authorizes PG scope first, then uses Qdrant vector recall when indexed mappings exist, with **lexical fallback for unindexed facts** (documented fallback, never used once indexed mappings exist). Agent runs use `default_memory_hook` returning refs only (fact_id/score/importance/scope, never content).

## Tests

Backend: `test_conversation_tree.py`, `test_conversation_tree_versions.py`, `test_concurrent_branch_regeneration.py`, `test_streaming_regeneration_tree.py`, `test_message_history.py`, compaction tests, `test_generations.py`, `test_active_generation_null_fix.py`, KB ingestion/retrieval/Qdrant/purge/migration tests, `test_kb_text_ingest_fix.py`, embedding registry tests, memory tests, search/share/export tests, `test_audit_isolation.py`. Frontend: chat/branching/graph/layout tests, KB create embedding model test, share viewer tests, e2e specs (knowledge, generation, branching, public-share).

## Known limitations

- Compaction cannot summarize a single oversized message (returns 422); attachment token reserves use byte-proxy heuristics.
- In-process generation buffers/queues are not shared across replicas; startup sweep drops non-durable active state.
- KB ingest/OCR/sidecar failures degrade per document/job; no partial document indexed as ready.
- Live Qdrant/embd/OCR tests skip when services are unavailable in CI; live extraction depends on operator enabling `OCR_CAPABILITY_CONFIRMED=true`.
- Embedding migration lifecycle (create/cutover/rollback/retire) remains API-controlled; the backfill pass runs automatically once a migration row is active, but operator still gates cutover/retire. Memory reembed/rollback follows explicit routes/worker backfill.
- Old 768/nomic collection from earlier campaigns may coexist untouched; KB pins route to their model's collection.
- In-process generation buffers/subscribers are process-local (single active platform replica policy); aggregate/stream reconnect across processes unsupported.
