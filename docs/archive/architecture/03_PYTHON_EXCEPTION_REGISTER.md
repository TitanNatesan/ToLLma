# 03 — Python Exception Register (Phase 3)

Status: Phase 3 deliverable. Source-verified 2026-12-13 against the live repo
(compose, Dockerfiles, `backend/src/tollms/**`, `rust/gateway/src/**`,
`embd/` + `ocr/` + `laya/` engine code, requirements files, README
benchmarks). Companion to `01_CURRENT_IMPLEMENTATION_INVENTORY.md`
(verified service/feature inventory) and `02_DUPLICATION_AND_REDUNDANCY_AUDIT.md`.

**Ground-truth update 2026-12-14 (R-1/R-6 + verification):** monolith deleted,
Rust gateway is the live local edge (`:8101`) with gateway-python-legacy
(`:8103`) as fallback; adapters consolidated into
`backend/src/tollms/services/adapters/`; duplicate analytics computation
removed behind both prefixes. Exception verdicts are unchanged — the
guardrail evaluator (laya), the sidecars (embd/ocr/laya), the in-app chat and
generation state machines keep their Python exceptions. Nothing was removed
from this register by the cutover.

## 1. Rust feasibility rule (restated) + no-blanket-exemption statement

**Rust feasibility rule.** A module is a Rust candidate iff ALL hold:

1. No required dependency exists only in Python (ML weight runtimes with no
   Rust-native equivalent at parity, e.g. PaddleOCR kernels, `laya`
   typed-decision checkpoint, Qwen3-VL joint-space adapter).
2. Its behavior is deterministic business logic portable to axum/tokio +
   SQLx/Valkey without a Python-only framework feature (APScheduler,
   SQLAlchemy automap, Pydantic v2 validators with Python callables).
3. Its I/O is HTTP/DB/cache representable in Rust (reqwest/axum, `store::Cache`,
   broker/catalog/ledger HTTP seams) with no CPython-ABI coupling.

**Verdict vocabulary used below.**

| Verdict | Meaning |
|---|---|
| `RUST_DIRECT` | Rule passes fully; port is mechanical (types + HTTP + SQL/Valkey). |
| `RUST_PREFERRED` | Rule passes; port is recommended but needs rework (wiring, lifecycle, taxonomy). |
| `PORTABLE` / `TRIVIALLY PORTABLE` | Worker/client code with no Python-only dep; port effort only. |
| `PORTABLE-WITH-REWORK` | Portable after untangling in-process state (generation registry). |
| `PYTHON_EXCEPTION` | Rule FAILS on at least one leg; stays Python with a named reason. |
| `EXTERNAL_RUNTIME` | Not our code to port: external process (credential broker host, secrets vault). |
| `INVESTIGATE` | Evidence insufficient to rule; time-boxed spike required, no default port. |

**No blanket exemptions.** Each module below was evaluated independently
against its own required libs + engine code + callers. Sharing a directory,
a framework, or a deployable with an exception does NOT exempt a module:
e.g. `services/gateway/costing.py` is `RUST_DIRECT-done` (mirrored in
`rust/gateway/src/costing.rs`) even though its sibling in-app chat stays
`PYTHON_EXCEPTION-XL`; the embd ST text path keeps a Python exception only
for the Qwen joint-space adapter while the BERT-compatible text path already
routes to TEI (Rust). A future change to one row never changes another row
without its own re-evaluation.

Effort scale: `S` ≤ 1 week, `M` = 1–3 weeks, `L` = 1–2 months,
`XL` = architectural rework (>2 months or new service boundary).

## 2. Gateway runtime modules

Python sources: `backend/src/tollms/services/gateway/**`,
`backend/src/tollms/services/adapters/**`,
`backend/src/tollms/api/public_gateway/**`,
`backend/src/tollms/api/gateway/**`,
`backend/apps/runtime_app/**`.
Rust mirror: `rust/gateway/src/{translate,costing,limits,sse,breaker,idempotency,request_context,providers,store,guardrails}.rs`
(`rust/gateway/src/routes.rs::app()` is the live local edge `:8101`; Python
`gateway_app/main.py` is the `:8103` fallback; images/video → 422
by design — `docs/architecture/01_CURRENT_IMPLEMENTATION_INVENTORY.md:26`).

| Module | Current language | Rust feasibility | Recommended language | Reason | Effort |
|---|---|---|---|---|---|
| Public exec edge (chat/completions, responses, messages, `/me`, `/models`) | Rust (live `:8101`) + Python (fallback `:8103`) | `RUST_DIRECT` | Rust | `routes.rs::app()` + `live.rs`/`upstream.rs` already authenticate→resolve→policy→reserve→invoke→settle; differential harness `rust/gateway/tests/differential.rs` gates parity. Python `gateway_app/main.py` stays the fallback edge only until R-4 retirement. | done |
| In-app chat (session/tree/regen, attachments mount, conversation locks) | Python | `PYTHON_EXCEPTION` | Python | Stateful UX orchestration: per-conversation asyncio locks + threading single-flight guards + sibling-regen tree (`api/gateway/service.py:10-11`, `services/generation/driver.py:42`, `services/generation/__init__.py:184 GenerationManager` in-process registry + `manager.clear_all_cached_state()` in `gateway_app/main.py:63`). Port = re-architecting session state, not transliterating. | XL |
| Factory / dispatch (`services/adapters/factory.py:64 resolve_endpoint`, `services/adapters/dispatch.py`) | Python | `RUST_DIRECT` | Rust | Pure endpoint resolution + provider dispatch over `Provider` rows; no ML dep, no APScheduler, HTTP-representable. | S |
| Adapter base (`services/adapters/base.py:41 MediaPart, :51 ChatMessage, :64 StreamChunk, :81 ChatResult, :181 BaseProviderAdapter, :213 supported_endpoints`) | Python | `RUST_PREFERRED` | Rust | Trait-shaped base (`providers.rs` is the parity target); port needs error-taxonomy unification across 7 adapters. | M |
| OpenAI adapters (`services/adapters/openai.py:225 OpenAIBaseAdapter, :306 Chat, :411 Responses, :558 Embeddings, :580 Images, :659/:680 Audio, :705 Video`) | Python | `RUST_PREFERRED` | Rust | REST+SSE JSON mapping; widest surface (chat/responses/embeddings/images/audio/video) so port is per-endpoint mechanical work, gated by differential tests. | M |
| Anthropic adapter (`services/adapters/anthropic.py:77 AnthropicAdapter`) | Python | `RUST_DIRECT` | Rust | Single REST+SSE dialect; `translate.rs` already covers the message-role/content mapping pattern. | S |
| Gemini adapter (`services/adapters/gemini.py:160 GeminiAdapter`) | Python | `RUST_DIRECT` | Rust | Same shape as Anthropic: REST generation mapping, no native dep. | S |
| Vertex adapter (`services/adapters/gemini.py:264 VertexAdapter`) | Python | `INVESTIGATE` | PYTHON_EXCEPTION (spike-verified; auth+protocol in provider-runtime, Rust seam-only) | Blocked on `google-auth>=2.0` (`backend/pyproject.toml:29`) GCP credential flow parity in Rust (token refresh, ADC, region endpoints) + live probe access. Time-boxed spike, no default port. | M |
| Bedrock adapter (`services/adapters/bedrock.py:67 resolve_bedrock_model_id, :205 BedrockAdapter`) | Python | `RUST_PREFERRED` | Rust | SigV4 via `boto3>=1.34` (`backend/pyproject.toml:28`) must move to `aws-sdk-*` Rust signer; request mapping itself is direct. | M |
| CUSTOM provider path | Python | `RUST_DIRECT` | Rust | OpenAI-compatible base-URL override + egress guard (`core/egress.py:62,76` pure-string checks); no SDK. | S |
| Translators (provider↔canonical message/tool/usage mapping) | Rust + Python | `RUST_DIRECT` | Rust | `rust/gateway/src/translate.rs` mirrors `services/adapters/translators.py`; parity covered by `differential.rs`. | done |
| Prompt-cache plan (`services/adapters/caching.py:38 CachingPlan`) | Python | `RUST_PREFERRED` | Rust | Pure cache-key/plan computation over Valkey `store::Cache`; needs provider-capability matrix port. | S |
| Credentials broker (`apps/runtime_app/**`, `POST /internal/v1/invoke\|probe`, Bearer `INTERNAL_SERVICE_TOKEN`) | Python (host) | `EXTERNAL_RUNTIME` | Python host + Rust caller | Secret material (Fernet KEKs, `core/crypto.py:1`, `core/config.py:76,432 ensure_prod_secrets`) must live in ONE external broker process; Rust `providers.rs` calls it over HTTP (parity pair today, sole caller at cutover; `01 §3.1` row 8: zero DB connections post-cutover). Porting the *caller* is direct; porting the *vault* is out of scope. | M |
| Key-context split (`services/gateway/auth.py:3,56 finish_key_context` + `services/gateway/key_policy.py:15,96 chat_key_context`, `core/sessions.py:161`, Rust `request_context.rs:1-30` RequestContext) | Rust + Python | `EXTERNAL+RUST_DIRECT` | Rust edge + external auth gate | Split already landed: ingress `X-Request-ID`/`X-Deadline-Ms`/idempotency key in Rust middleware; fail-closed key gate (`finish_key_context`, deny-wins IP rules) callable as an HTTP seam. What stays external is the secret-bearing session read, not the policy logic. | done |
| Limits (`services/gateway/limits.py:77 LimitsDecision, :379 _Applied, :472 _Spec`) | Rust + Python | `RUST_DIRECT` | Rust | `rust/gateway/src/limits.rs` mirrors the decision machine; Valkey counters via `store::Cache`. | done |
| Costing (`services/gateway/costing.py:51 UsageTokens, :60 PriceSet, :71 CostBreakdown`) | Rust + Python | `RUST_DIRECT` | Rust | `rust/gateway/src/costing.rs` + `tests/costing_oracle.rs` oracle-gated. | done |
| Breaker | Rust + Python | `RUST_DIRECT` | Rust | `rust/gateway/src/breaker.rs` + `tests/valkey_faults.rs`. | done |
| Idempotency | Rust + Python | `RUST_DIRECT` | Rust | `rust/gateway/src/idempotency.rs`; relay contract is at-least-once + consumer dedupe on `(request_id, event_id)` (`services/outbox/relay.py:1-29`). | done |
| Cache subset (key ctx, provider/model caches, probe-result caching) | Rust + Python | `RUST_DIRECT` | Rust | Valkey `store::Cache` paths; generation active-state sweep stays OUT (gateway never sweeps — `01 §3.1` row 6 vs 7). | done |
| SSE framing | Rust + Python | `RUST_DIRECT` | Rust | `rust/gateway/src/sse.rs` + `tests/sse_bytes.rs`, `tests/sse_formats.rs` byte-parity. | done |
| Generation engine (`services/generation/__init__.py:184 GenerationManager`, `driver.py:42 GenerationSpec`, `gateway_app/main.py:58-93` lifespan sweep) | Python | `PYTHON_EXCEPTION` | Python | In-process asyncio registry with conv locks + cross-thread spawn guards + stale-sweep (`QUEUED/RUNNING→FAILED`); the Rust gateway intentionally holds NO generation state. Port requires a durable state machine (DB/Valkey), not a transliteration. | XL |
| Runtime wiring (`apps/runtime_app/{main,routers/credentials,wiring}.py`, lifespan, health `live/ready`) | Python | `RUST_PREFERRED` | Rust (callers) + Python (broker host) | Wiring is portable (axum routers + health gates); the credential-holding host process itself stays Python per the broker row above. Sequenced: port callers first, then shrink host surface. | L |

`ProviderPolicy` note (product gap, not feasibility gap): no
`ProviderPolicy`-shaped enforcement engine was found in
`services/gateway/**` (grep for `ProviderPolicy|advisory` returns no policy
engine; enforcement today is fail-closed key gate + per-route guards +
`failure_action` on guardrail configs). There is no Rust-feasibility
question to answer until the product defines the policy language; when it
does, the decision machine itself will be `RUST_DIRECT`-shaped (pure rules
over resolved keys/models/budgets).

## 3. Platform / workspace domains (24)

All business-logic CRUD + policy + ledger code under
`backend/src/tollms/api/<area>/{router,service,schemas}.py` +
`backend/src/tollms/services/<area>/**` + `models/<area>.py`. None imports
torch/transformers/Paddle/PaddleX/laya; deps are FastAPI + SQLAlchemy ≥2.0 +
alembic + pydantic ≥2.0 + psycopg + Valkey/qdrant clients
(`backend/pyproject.toml:13-37`). All rows are independently portable; the
only non-port is where noted (external secret host, ML sidecar clients stay
thin HTTP).

| # | Domain (owner) | Current | Feasibility | Recommended | Reason / note | Effort |
|---|---|---|---|---|---|---|
| 1 | auth (login/sessions/password-reset, `api/auth/router.py`, `core/sessions.py`) | Python | `RUST_PREFERRED` | Rust | Session + argon2 + JWT logic is portable; needs secret-host seam for KEK-adjacent paths. | M |
| 2 | orgs/teams/membership/audit (`services/orgs/{teams,membership,guards,audit,lookup}.py`) | Python | `RUST_PREFERRED` | Rust | Pure RBAC/guards SQL; largest permission matrix (`guards.py:74-110`), hence M not S. | M |
| 3 | api keys (`api/keys/*`, `services/api_keys/keys.py: KeyContext/authenticate/parse_bearer`) | Python | `RUST_PREFERRED` | Rust | Policy logic ports; secret bytes stay behind broker seam. | M |
| 4 | budgets/usage aggregates (`models/budgets.py`, `usage_aggregate.py`, `Budgets.Reclaim` in `services/orgs/guards.py:90`) | Python | `RUST_PREFERRED` | Rust | Ledger arithmetic already proven portable by `costing.rs` oracle. | M |
| 5 | providers + catalog + repository (`api/providers`, `api/catalog`, `api/repository`, `services/model_repository/{scheduler,sources,lookup}.py`, `models/provider*.py`) | Python | `RUST_PREFERRED` | Rust | CRUD + sync scheduler portable; live vendor discovery stays HTTP. | M |
| 6 | conversations/messages/attachments (`api/conversations/*`, `api/messages/*`, `api/attachments/*`, `services/conversation_reads.py`, compaction `api/conversations/compaction.py`) | Python | `RUST_PREFERRED` | Rust | Straight SQL + object-store pointers; generation-tree coupling handled at seam. | L |
| 7 | promptlog (`services/prompt_logging/{capture,retention,queue,resolution}.py`, `api/prompt_logging/*`, queue lifespan `platform_app/main.py:121` + `gateway_app/main.py:64`) | Python | `RUST_PREFERRED` | Rust | Append-only queue + retention windows; trivially serializable. | S |
| 8 | traces/observability (`api/traces/{router,service}.py`, `services/observability/{spans,events}.py`, `services/gateway/api_logs.py:214 ApiLogEntry`) | Python | `RUST_PREFERRED` | Rust | Structured log/span writes; no native deps. | S |
| 9 | analytics (`api/analytics/*`, `api/analytics_api/*`) | Python | `RUST_PREFERRED` | Rust | Read-model aggregations over ledger/log tables. | M |
| 10 | admin/ops (`api/admin/*`: counts-only health, `credential_health` counters, `models/secrets.py` pointers) | Python | `RUST_PREFERRED` | Rust | Counts + status reads; never returns secret bytes (`api/admin/schemas.py:4`). | S |
| 11 | governance/legal/privacy/security/incidents (`api/governance/*`, `api/legal/*`, `api/privacy/*`, `api/security/*`, `api/incidents/*`, `models/governance.py`, `models/legal.py`, `models/privacy.py`, `models/security_audit.py`, `models/incidents.py`) | Python | `RUST_PREFERRED` | Rust | Policy/record CRUD; no engine coupling. | M |
| 12 | guardrails config (`api/guardrails/*`, `models/guardrail.py:49 LAYA`, credentials validate/masked `api/guardrails/{router:47,86-91,schemas:96,153-186}`) | Python | `RUST_PREFERRED` | Rust | Config + `failure_action` machine ports; only the *laya evaluate call* stays an HTTP sidecar call. | M |
| 13 | evals + scores (`api/evals/*`, `api/scores/*`, `models/evals.py`, `models/scores.py`) | Python | `RUST_PREFERRED` | Rust | Dataset/run/score ledger; runners stay where they are. | M |
| 14 | KB ingest/query (`api/kb/*`, `api/kb/ingest_worker.py:284`, `services/kb/ingestion.py:473 claim`, `services/embeddings/*`, `services/ocr/*`) | Python | `RUST_PREFERRED` | Rust (orchestration) + Python sidecars (inference) | Claim/transition state machine + qdrant writes portable; embedding/OCR *inference* stays behind `embd`/`ocr` HTTP (see §5). | L |
| 15 | memory (`api/memory/*`, `models/memory.py`, `models/message_history.py`) | Python | `RUST_PREFERRED` | Rust | Scoped fact CRUD; summarization calls route via gateway seam. | M |
| 16 | agents + runs (`api/agents/*`, `api/agent_runs/*`, `models/agents.py`, `platform_app/main.py:31,214 secrets_router`) | Python | `RUST_PREFERRED` | Rust | Definition/execution-record CRUD; secrets by pointer (`models/tools.py:1-5` vault rule). | L |
| 17 | tools/MCP (`api/tools/*`, `models/tools.py`, `tool_credentials` → `secrets.id` `RESTRICT` `:134-154`) | Python | `RUST_PREFERRED` | Rust | Registry CRUD portable; credential bytes never leave vault. | M |
| 18 | prompts registry + execution (`api/prompts/*`, `services/prompts/execution.py`, `models/prompts.py`) | Python | `RUST_PREFERRED` | Rust | Template CRUD + render; execution fans out via gateway. | M |
| 19 | exports/shares (`api/exports/*`, `api/shares/*`, `models/share.py`, `fpdf2/openpyxl` render in `pyproject.toml:33-34`) | Python | `RUST_PREFERRED` | Rust | Export assembly; binary renderers re-evaluated per format at port time (HTML/CSV trivial, XLSX/PDF need crate pick). | M |
| 20 | benchmarks (`api/benchmarks/*`, `models/benchmark.py`) | Python | `RUST_PREFERRED` | Rust | Benchmark record CRUD; harness execution stays out-of-process. | S |
| 21 | embeddings service façade (`api/embedding_service/*`, `services/embeddings/client.py`, `errors.py:22 MAX_BATCH=128`) | Python | `RUST_PREFERRED` | Rust | Thin HTTP façade over embd sidecar (`POST /v1/embeddings` `:122`); port = reqwest client + taxonomy. | S |
| 22 | settings/notifications/search (`api/settings/*`, `api/notifications/*`, `api/search/*`, `models/search_index.py`) | Python | `RUST_PREFERRED` | Rust | Per-user settings + notification fan-out + index CRUD. | S |
| 23 | health/ready (`api/health/*`, gateway `GET /health{,/live,/ready,/cache}`) | Python | `RUST_DIRECT` | Rust | Pure status aggregation; `config.rs` bind + health gates already exist in Rust. | S |
| 24 | request-logs/promptlog read API (`api/request_logs/*`, `api/prompt_logging/*`, `models/request_log.py`, `models/prompt_logging.py`) | Python | `RUST_PREFERRED` | Rust | Read models over append-only tables; writer is the §2 promptlog queue row. | S |

Sequencing note: port in dependency order — auth/keys/orgs/budgets first
(policy foundation), then ledgers (traces/logs/promptlog), then workspace
CRUD, last the KB/agents/prompts orchestration that fans out to sidecars.

## 4. Workers

All workers are async/thread tasks inside the Python deployables today
(`apps/platform_app/main.py` / `apps/gateway_app/main.py` lifespans) or
APScheduler jobs — no separate daemon, no
Python-only native dep in the worker logic itself.

| Worker | Location | Current | Feasibility | Recommended | Reason | Effort |
|---|---|---|---|---|---|---|
| ops scheduler (model-repo sync startup+6h, provider-health compose) | `services/model_repository/scheduler.py:6,19,62-98` (`BackgroundScheduler`), `services/provider_health.py:4` | Python | `PORTABLE` | Rust (tokio-cron/tokio interval) | Timer + HTTP sync + lock-row (`:43-50` "previous run still holds the lock"); APScheduler is convenience, not a capability. | S |
| repo scheduler (same job family) | `services/model_repository/{sync,lookup,sources}.py` | Python | `PORTABLE` | Rust | Pure fetch→normalize→upsert (`sources.py:116 _split_key`, `:238` slug split). | S |
| outbox relay | `services/outbox/relay.py:1-50` (`STREAM=tollma:events`, `BATCH_DEFAULT=100`, publish-then-mark, `MAXLEN ~`) | Python | `PORTABLE` (strong fit) | Rust | Poll→XADD→mark loop with at-least-once + consumer dedupe is a textbook Rust background task; single-owner rule (`01 §3.1` row 6: platform-workspace only) carries over. | S |
| KB claim-loop (ingest_worker + `ingestion.py:473 claim`, `:495 transition`, `:465 normalize_key`) | Python | `PORTABLE` + pipeline exception | Rust (claim loop) + Python (pipeline stages) | Claim/transition/idempotency-key machine is portable; the *extraction→chunk→embed* pipeline stages call `ocr`/`embd` sidecars and keep their Python orchestration until the §3-row-14 port. | M |
| promptlog queue | `services/prompt_logging/queue.py`, `platform_app/main.py:121` / `gateway_app/main.py:64` start+stop | Python | `PORTABLE` (trivial) | Rust | Bounded async append queue; no native deps. | S |
| generation driver/sweep | `services/generation/*`, `gateway_app/main.py:62,93 sweep_stale_generations` | Python | `PORTABLE-WITH-REWORK` | Python (now) → Rust after state externalization | Today bound to the in-process `GenerationManager` registry (§2 row); portable only after active-state moves to DB/Valkey. Do NOT port the loop without porting the state. | L |
| eval runners | `api/evals/*` + harness scripts | Python | `PORTABLE` | Rust | Dataset iteration + score writes; model calls via gateway seam. | M |
| prompt/agent executor | `services/prompts/execution.py`, agent run loop | Python | `PORTABLE` | Rust | Render→invoke→record; secrets by pointer, inference via gateway. | M |
| embd/ocr thin clients | `services/embeddings/client.py:37 _token (INTERNAL_EMBED_TOKEN), :59-143 POST /v1/embeddings\|/v1/embed-image`, `services/ocr/client.py:45 INTERNAL_OCR_TOKEN, :52-79 _get/extract` | Python | `TRIVIALLY PORTABLE` | Rust | reqwest + Bearer + wire-shape check (`client.py:40 _check_wire_shape`); error taxonomy maps 1:1 (`errors.py`, `classify_provider_failure`). | S |
| email (account-deletion reminder + templates) | `services/email/templates/account-deletion-reminder.html:6`, `pyproject.toml:23 email-validator` | Python | `PORTABLE` | Rust (needs `lettre`) | Template render + SMTP send; only row needing a new crate (`lettre`), hence not "trivially". | S |

## 5. Sidecar exceptions (keep in Python)

Three services keep a Python exception. Each was evaluated independently
against its pinned stack, its engine code, and the alternatives below. No
row inherits another row's verdict.

### 5.1 embd — self-hosted embeddings (KEEP, scoped)

- **Component / location:** `embd/` — `src/embd/engine/{runtime,manager,adapters,catalog,config,tei}.py`,
  `src/embd/api/{app,router,schemas}.py`; image `embd/Dockerfile`; deploy
  `compose` (`embd_model_cache` vol, 2g/2cpu, internal-only `:8002`, net `ml`).
- **Required libs + versions (pinned):** `embd/requirements.txt:7`
  `sentence-transformers==6.2.0`, `:8` `transformers==5.22.2` (5.x REQUIRED:
  "4.57 Qwen3-VL modeling degrades sim quality (measured)"), `:9`
  `qwen-vl-utils==0.0.14`, `:10` `huggingface-hub==2.4.0`; CPU torch via
  `embd/Dockerfile:16` (`torch>=2.8,<3` + `torchvision>=0.23,<1` from the CPU
  index — default-PyPI wheel breaks torch ABI, measured); default weights
  `BAAI/bge-small-en-v1.5` (~127 MB, 384d) with Qwen3-VL-Embedding-2B
  (2048d joint text+image) layout reused.
- **Why Rust unsuitable (this module):** the *served* quality path is the
  Qwen joint-space adapter: `engine/runtime.py:9-10 QwenRuntime` ("thin WRAP
  around the existing `LocalQwen3VLEmbeddingAdapter` — not rewritten") +
  `engine/adapters.py:132` legacy dtype path + `config.py:151-158` TEI
  routing. Qwen3-VL modeling exists only in `transformers` 5.x Python
  (plus `qwen-vl-utils` preprocessing); no Rust port reproduces the joint
  text+image space at parity. The BERT-compatible text path already routes
  to TEI — the exception covers the Qwen adapter, not the whole service.
- **Alternatives evaluated:** ONNX (bge ships a 133 MB graph — viable for
  text-only, does NOT cover Qwen3-VL joint space); Candle/Burn (re-implement
  Qwen3-VL modeling — months, divergence risk on every upstream modeling
  change); TEI `cpu-1.10.1` (ADOPTED for text: p50 21–25 ms singles ≈8×,
  batch32 ≈4×, conc2 ≈15×, cosine 1.0 / max diff 1.5e-7, 269 MiB RSS —
  `.opencode/memory.md:5705`; TEI serves the same bge-small snapshot via
  `EMBD_TEI_URL`/`EMBD_TEXT_BACKEND`, `ENVIRONMENT_CONFIGURATION.md:150`);
  pure-Rust (no weight runtime — rejected outright).
- **Interface to Rust:** `POST /v1/embeddings {model, input, kind}`
  (`services/embeddings/client.py:122`), `POST /v1/embed-image`
  (`:133-143`), `/v1/models` + status/admin surface; auth Bearer
  `INTERNAL_EMBED_TOKEN` (`:37`, env-only, never a user session); wire-shape
  guard (`:40 _check_wire_shape` → 503, never 500); batch cap
  `services/embeddings/errors.py:22 MAX_BATCH=128`; ST runtime
  `trust_remote_code=False`, Qwen adapter keeps `True` (memory notes).
- **Data ownership:** weights live in `/models` volume (downloaded at first
  run, never baked); DB owns the *registry/catalog* (`deployment_ref`
  canonicalizer, one-weights = one-key = one-collection); vectors live in
  qdrant per-model collections; embd is stateless (callers cache).
- **Security boundary:** internal-only (no host port, net `ml`); server-side
  token; raw deployment ids sanitized to valid registry/Qdrant keys;
  `trust_remote_code` scoped to the Qwen adapter only.
- **Perf/deploy trade-offs:** TEI text path (fast, 940 MB image, 0.75 s
  startup) vs ST+Qwen path (slower, CPU-bound semaphore
  `runtime.py:32-45`, larger RSS); Qwen 2B cache layout reused as-is when
  switching back; `memory_warning` + 5 GB free floor on download/switch.
- **Replacement conditions:** (a) upstream ships a Rust-usable Qwen3-VL
  embedding runtime (TEI/Candle with modeling parity + joint-space cosine
  1.0 on the eval set); (b) product drops the joint text+image space
  (text-only → TEI fully, exception closes); (c) measured quality delta of
  any port exceeds the eval threshold. Until then: keep.

### 5.2 ocr — local OCR (KEEP)

- **Component / location:** `ocr/` — `src/ocr/engine/{adapters,service,defaults,types}.py`,
  `src/ocr/api/{app,router,service,schemas}.py`; image `ocr/Dockerfile`;
  deploy `compose` (`ocr-model-cache` vol, 2g/2cpu, internal-only `:8003`,
  net `ml`).
- **Required libs + versions (pinned):** `ocr/requirements.txt:7`
  `paddleocr==3.7.0`, `:8` `paddlepaddle==3.3.1`, `:9` `paddlex==3.7.2`;
  system `ocr/Dockerfile:12-14` `libgomp1 libgl1 libglib2.0-0` (Paddle CPU +
  OpenCV); default `OCR_ADAPTER_KIND=local`, `OCR_MODEL=pp-ocrv5-mobile`
  (22 MB, ~5–7 s/page, CER 0.0 — memory notes).
- **Why Rust unsuitable:** PP-OCRv5 detection+recognition kernels ship only
  in PaddlePaddle (`PaddleOCRExtractor` lazy singleton under lock,
  `engine/adapters.py`; `OCR_MODEL_CACHE`-bridged to `PADDLE_PDX_CACHE_HOME`);
  PaddleOCR 3.x HPI still needs Paddle (research lane, memory notes). No
  Rust crate executes these weights.
- **Alternatives evaluated:** RapidOCR (carries the same PP-OCRv5 weights —
  measured 2.6–10× slower, worse fidelity, more memory:
  NO_MEANINGFUL_IMPROVEMENT, memory notes); Paddle tuning instead of
  replacement (ADOPTED: `OCR_CPU_THREADS=2` → 37–49% lower p50, identical
  CER/WER; `enable_mkldnn=false` default — oneDNN lacks PP-OCRv5 kernels,
  fail-closed); server det+rec (166 MB, ~35 s/page, same CER — rejected);
  VLM OCR (no VLM access on this RAM budget — rejected); pure-Rust OCR
  (no engine — rejected).
- **Interface to Rust:** `POST /ocr` batch (`service.py:31-38`
  `MAX_PAGES=50`, `MAX_BATCH=10`, per-item partial failure, idempotent on
  `(idempotency_key, content_hash)` with bounded LRU + 24 h TTL);
  native-text routing (`route_input`, `MIN_NATIVE_CHARS=200`,
  `MIN_ALPHA_RATIO=0.30`, mirrored by value in
  `backend/src/tollms/services/ocr/routing.py`, pinned by
  `test_sufficiency_parity.py` IF-04); auth Bearer `INTERNAL_OCR_TOKEN`
  (`services/ocr/client.py:45`); `GET /health`, `GET /ready` (503 until
  `OCR_CAPABILITY_CONFIRMED=true`; ships `false` in `.env.example` —
  dependents degrade gracefully, job→failed, never gate on it —
  `01 §3.1` row 12).
- **Data ownership:** models in `/models` cache volume (first-run download);
  PG owns job rows; extracted text/chunks owned by KB pipeline; ocr holds no
  durable state (idempotency LRU is process-local).
- **Security boundary:** internal-only (no host port); 10 MiB / 6000 px /
  png-jpeg-webp-bmp-tiff allowlist validated BEFORE any model load
  (hermetic failures never touch models); only real `rec_scores`/pixel
  bboxes reported (normalized 0–1, else omitted); upstream bodies never reach
  callers (generic code, detail in server logs).
- **Perf/deploy trade-offs:** ~6–11 s/page, RSS ~630 MB (`01 §3.1` row 12);
  warmup extraction at boot proves capability before `/ready`; CPU threads=2
  is the measured optimum on this box.
- **Replacement conditions:** (a) a Rust-callable OCR engine reaches CER/WER
  parity on the PP-OCRv5 eval set at ≤ current latency/RSS; (b) Paddle ships
  a supported Rust binding for the v5 kernels; (c) product drops local OCR
  (vendor API path). Until then: keep.

### 5.3 laya — guardrail evaluator (KEEP)

- **Component / location:** `laya/` — `app.py`, `config.py`, `questions.py`,
  `engine.py`, `mapping.py`; image `laya/Dockerfile`; deploy `compose`
  (`laya_model_cache` vol, 4g/2cpu, `:8001` loopback host port debug
  affordance, net `ml`).
- **Required libs + versions (pinned):** `laya/requirements.txt:5`
  `laya==0.4.22`, `:6` `torch>=2.4` (CPU index first —
  `laya/Dockerfile:11`), `:7` `transformers>=4.48.0`, `:8+
  safetensors/huggingface_hub/numpy`; checkpoint `LAYA_MODEL`
  (`typed-decisions` default; `english`/`multilingual` aliases),
  ~0.8–1.7 GB in `HF_HUB_CACHE` (`laya/README.md:25-28`).
- **Why Rust unsuitable:** the checkpoint IS the content judge
  (`engine.py:1-5` "The Laya checkpoint is the sole content judge… No
  content classification" in Python; `README.md:3-7` "no regex, keyword-list,
  or heuristic classifier"). The `laya` package (router + typed decisions
  `noul`/`choice`/`score`) + torch + transformers modeling has no Rust
  equivalent; re-implementing the router in Candle/Burn forks the safety
  model itself.
- **Alternatives evaluated:** regex/keyword/heuristic classifier (rejected —
  the service's entire premise is model-driven judgment); Candle/Burn port of
  the router (rejected — safety-model fork, every upstream checkpoint change
  re-diverges); ONNX export of the router (no supported export path for the
  `laya` router modeling — spike-only if upstream ships one); CPU-thread
  tuning instead (ADOPTED: `LAYA_THREADS=min(4,ncpu)`, 4 beat 16 on test
  hardware; `LAYA_MAX_CONCURRENT=4` semaphore; thresholds sweep-tuned
  `LAYA_MATCH_THRESHOLD=0.4`, `LAYA_BLOCK_THRESHOLD=0.7`,
  `LAYA_ACTION_BLOCK_MIN_CONF=0.5` — `README.md:32-42`).
- **Interface to Rust:** `POST /evaluate {text, categories[]}` →
  `{verdict, confidence, matched_categories, reason, latency_ms,
  model_version}` (`README.md:13-19`); `413` over `LAYA_MAX_TEXT_CHARS`
  (64k; backend `MAX_TEXT_CHARS` mirrors at `guardrails/laya.py:17`);
  `503` when not ready or inference fails — failures NEVER become `allow`
  (`engine.py:24-26 InferenceError`, `README.md:16-17`; backend
  `failure_action` decides — failover matrix
  `backend/tests/s1_verify_sidecars/test_failover_matrix.py:3-17,222-340`);
  `GET /health` (backend caches 30 s) + `GET /ready` (true only after load +
  warmup inference); backend client `POST {LAYA_URL}/evaluate` over httpx
  async, semaphore 20, 30 s health TTL (`guardrails/laya.py:1,12-15,67,87`);
  `LAYA_TIMEOUT_MS` default 5000 must cover P95 (`README.md:44-45`).
- **Data ownership:** checkpoint bytes in `/app/.cache` volume; Python
  validates input, invokes, normalizes probabilities; verdicts owned by the
  platform guardrail-decision log (backend), never by laya.
- **Security boundary:** loopback/internal (`LAYA_URL`, `LAYA_TIMEOUT_MS`);
  no env_file by design (image defaults); oversize → 413 before inference;
  unknown/invalid-structure categories reported unevaluated, never matched;
  upstream accuracy caveat documented (`README.md:53-57` held-out ~0.76,
  moderation weaker — benchmark own policies; `review→warn` path exists).
- **Perf/deploy trade-offs:** checkpoint load takes minutes (120 s start
  period); CPU inference needs `LAYA_TIMEOUT_MS` headroom; 4 GB/2 CPU
  reservation is load-bearing, not slack.
- **Replacement conditions:** (a) upstream ships a supported Rust/ONNX
  inference path for the typed-decision router at parity on `eval/` +
  `EVAL_REPORT.md`; (b) product replaces model judgment with a different
  evaluator (new register row, no inheritance); (c) vendor API replaces
  self-hosted judgment (then laya becomes a thin client row). Until then:
  keep.

## 6. Counts + validation

- **Gateway runtime rows:** 21 (12 `RUST_DIRECT` incl. 8 marked done:
  public exec, translators, limits, costing, breaker, idempotency,
  cache-subset, SSE — 8 done; key-context split done as
  `EXTERNAL+RUST_DIRECT`; 3 `RUST_PREFERRED`: base, OpenAI, Bedrock;
  2 `PYTHON_EXCEPTION`: in-app chat XL, generation XL; 1 `EXTERNAL_RUNTIME`:
  credentials broker M; 1 `INVESTIGATE`: Vertex M; runtime wiring
  `RUST_PREFERRED-L`).
- **Platform/workspace rows:** 24 (1 `RUST_DIRECT`: health S; 23
  `RUST_PREFERRED`: S×7, M×13, L×3).
- **Worker rows:** 10 (8 `PORTABLE` incl. 1 strong-fit relay + 1 trivial
  promptlog + 1 trivially-portable client pair counted once;
  1 `PORTABLE-WITH-REWORK`: generation; 1 split `PORTABLE` + pipeline
  exception: KB claim-loop).
- **Sidecar exceptions:** 3 (embd scoped, ocr, laya) — each with pinned
  libs + engine `file:line` + alternatives + HTTP contract + replacement
  conditions above. No other Python service claims an exception.
- **Post-R-1 note (2026-12-14):** counts unchanged — the monolith was never a
  port candidate in this register, and no exception row was added or removed.
  Paths for the adapter rows were updated to `services/adapters/` after the
  consolidation; verdicts and line numbers re-confirmed on 2026-12-14.

**Validation performed (read-only + target-only fence):**

1. Pinned stacks read: `embd/requirements.txt:1-10`,
   `ocr/requirements.txt:1-9`, `laya/requirements.txt:1-10`,
   `backend/pyproject.toml:13-37`, `embd/ocr/laya/backend/rust`
   Dockerfiles (torch CPU-index lines, `libgomp1/libgl1` OCR line).
2. Engine code confirmed: `embd/.../runtime.py:29-60` (ST + torch import),
   `ocr/.../service.py:1-38` (caps + TTL-LRU), `laya/engine.py:1-80`
   (sole-judge + device fallback + `ModelEngine`), `laya/README.md`
   (contracts + thresholds + accuracy caveat), `guardrails/laya.py:1-67`
   (evaluate POST), `embeddings/client.py:37,122` + `ocr/client.py:45`
   (tokens + routes).
3. Gateway/Rust parity confirmed: `services/adapters/factory.py:64`,
   `services/adapters/*.py` class lines (§2 rows), `auth.py:1-56` +
   `key_policy.py:15,96` + Rust
   `request_context.rs:1-30`, Rust `translate/costing/limits/sse/breaker/
   idempotency` + 8 test files, `generation/__init__.py:184`,
   `outbox/relay.py:1-50`, `kb/ingestion.py:465-504`,
   `model_repository/scheduler.py:6-98`, `crypto.py:1` + `config.py:432`.
4. `python3 -c` fence sanity + `git diff --check` on
   `docs/architecture/03_PYTHON_EXCEPTION_REGISTER.md` only (no staging,
   no commits, no sibling edits).
5. **2026-12-14 truth pass:** adapter paths/line numbers re-checked at
   `services/adapters/` (factory:64, base:41/51/64/81/181, openai:225/306/411/
   558/580/659/680/705, anthropic:77, gemini:160/264, bedrock:67/205,
   caching:38); `git ls-tree` confirms no `tollms/main.py`; worker lifespan
   refs re-pointed to `platform_app/main.py` / `gateway_app/main.py`.

## 7. Escalation / open spikes

- **Vertex auth parity (INVESTIGATE-M):** needs a time-boxed spike against
  live GCP (`google-auth` ADC/refresh/region endpoints in Rust) before any
  verdict. Owner of the spike: backend agent (Python reference) + rust agent
  (spike branch); register row updates only on measured evidence.
- **No other INVESTIGATE rows.** Everything else in §§2–5 is decided.
