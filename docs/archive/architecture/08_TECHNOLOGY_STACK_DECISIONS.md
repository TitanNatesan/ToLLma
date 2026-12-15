# 08 — Technology Stack Decisions (ADRs)

Stage B §7. One library per purpose. Each ADR records status, context,
decision, alternatives considered, and consequences.

Baseline verified 2026-12-13 against the tree before writing:

- `rust/gateway/Cargo.toml`: axum `=0.8.9`, tokio `=1.54.1` (full),
  reqwest `=0.12.28` (`json`, `stream`, `rustls-tls`, no default features),
  serde `=1.0.229` + serde_json `=1.0.157`, redis `=0.27.6` (`tokio-comp`),
  jsonwebtoken `=9.3.1`, tower `=0.5.3`, tracing `=0.1.44` +
  tracing-subscriber (json). No `sqlx`, no async PG driver in Rust.
- `backend/pyproject.toml`: fastapi `>=0.115`, uvicorn, sqlalchemy `>=2.0`,
  alembic `>=1.13`, pydantic `>=2.0` + pydantic-settings, psycopg[binary],
  cryptography `>=42`, pyjwt `>=2.8`, argon2-cffi, httpx `>=0.27`,
  apscheduler `>=3.10`, redis `>=5.0`, boto3 `>=1.34`, google-auth `>=2.0`,
  python-multipart, email-validator. No `qdrant-client` (REST over httpx by
  design, `services/kb/qdrant_store.py:8`), no asyncpg (sync engine +
  `asyncio.to_thread`, `db/session.py:31-40`).
- `docker-compose.yml`: postgres `17`, valkey `8`, qdrant `v1.12.4`,
  TEI `cpu-1.10.1`; OTEL anchor `x-observability: otel-off` present but
  unreferenced (OFF by default, no collector).
- Tree facts: `StreamFormatter` in `rust/gateway/src/sse.rs:460`;
  `WireError` in `rust/gateway/src/error.rs:178`; breaker port in
  `rust/gateway/src/breaker.rs:1`; pooled per-loop httpx client in
  `services/clients/transport.py:11-61` (but several call sites still
  construct `httpx.AsyncClient` per call, e.g. guardrails/ocr paths);
  single shared sync `QueuePool` engine in `db/session.py:20-27`;
  Fernet KEK broker in `core/crypto.py`; adapters
  `services/adapters/` (openai, anthropic, gemini+vertex, bedrock; one shared
  package imported by runtime + fallback edge);
  `ProviderType.CUSTOM`; APScheduler in
  `services/model_repository/scheduler.py` + `services/jobs/scheduler.py`.

Conventions used below: **Keep** = already in tree, retained as-is.
**Keep-equivalent** = retained; when Rust re-implements an owned domain it
uses the named single equivalent, never a second competing library.

---

## ADR-01 — Edge HTTP framework: Axum (keep)

- **Status:** Accepted (keep).
- **Context:** The Rust gateway (`compose` service `gateway`, renamed from the
  retired `gateway-rs` shadow name) serves HTTP on Axum 0.8.9 with tower
  middleware; it is the live local edge on loopback-only `:8101` (no compose
  profile flag), with gateway-python-legacy as the `:8103` fallback. No
  production traffic exists (no prod environment), so the prod cutover gate is
  still open. Python deployables serve on FastAPI/uvicorn.
- **Decision:** Keep Axum `0.8.9` as the single Rust HTTP framework for the
  gateway. No second framework (warp, actix-web, poem) in `rust/**`.
- **Alternatives considered:** actix-web (actor model, larger API surface,
  weaker tower interop — rejected); warp (filter composition less familiar
  to the team, smaller ecosystem — rejected); rewriting the gateway in
  FastAPI (loses the memory/latency motive for the Rust edge — rejected).
- **Consequences:** Tower middleware stack stays shared; routing/middleware
  changes land in one framework only.

## ADR-02 — Async runtime: Tokio (keep)

- **Status:** Accepted (keep).
- **Context:** `tokio = "=1.54.1", features = ["full"]` drives axum,
  reqwest/stream, and `redis` async (`tokio-comp`) in the gateway.
- **Decision:** Keep Tokio as the single async runtime for all Rust code.
  No async-std / smol interop.
- **Alternatives considered:** async-std (incompatible executor with axum/
  reqwest — rejected); smol (niche, weaker ecosystem — rejected).
- **Consequences:** All Rust async code is `#[tokio::…]`; background work
  uses tokio tasks (see ADR-10), never a second executor.

## ADR-03 — Rust HTTP client: reqwest (keep)

- **Status:** Accepted (keep).
- **Context:** reqwest `0.12.28` with `json + stream + rustls-tls`, default
  features off; used for upstream proxying and SSE streaming.
- **Decision:** Keep reqwest as the single Rust HTTP client. TLS via
  rustls only (no native-tls/openssl feature — keeps the image small and
  avoids system OpenSSL coupling).
- **Alternatives considered:** hyper directly (more control, far more
  hand-rolled code for TLS/pooling/streaming — rejected); ureq (blocking,
  wrong model for the gateway — rejected).
- **Consequences:** One connection-pool/timeout configuration point for all
  Rust egress; streaming stays on reqwest `bytes_stream`.

## ADR-04 — Python HTTP client: httpx + pooled-client fix (keep)

- **Status:** Accepted (keep, with fix).
- **Context:** httpx `>=0.27` is the single Python HTTP client. A pooled
  per-event-loop `AsyncClient` exists (`services/clients/transport.py`),
  but several call sites (guardrails, OCR, provider-runtime, media fetch)
  still construct `httpx.AsyncClient(...)` per call, defeating keep-alive
  and risking socket churn under load.
- **Decision:** Keep httpx as the single Python HTTP client AND route every
  call site through the pooled client (`transport.py` or the adapter
  `BaseProviderAdapter._client`); per-call `AsyncClient(...)` construction
  is a defect to be removed, not a pattern. `requests`/`urllib3`/`aiohttp`
  stay out of the dependency set.
- **Alternatives considered:** aiohttp (second client idiom, session
  lifecycle pitfalls — rejected); requests in async paths (blocks the loop
  — rejected, sync use only where already isolated).
- **Consequences:** Connection reuse everywhere; per-request timeouts stay
  explicit at the call site (50 s unary SLO), pooling stays centralized.

## ADR-05 — DB access: SQLAlchemy stays owner; SQLx only if Rust owns writes (decide with reason; no dual-writer)

- **Status:** Accepted.
- **Context:** All writes go through the Python SQLAlchemy 2.0 sync stack
  (Alembic migrations, `SessionLocal`). The Rust gateway holds NO database
  connection today (no `sqlx`, no async driver) and must not gain one
  silently: two writers against the same tables without a single migration
  owner = schema drift and split-brain writes.
- **Decision:** SQLAlchemy remains the single ORM/migration owner for every
  domain Python owns today. Rust gets `sqlx` **only** at the point a domain
  is explicitly transferred to Rust ownership (CUTOVER-style), and then:
  migrations for that domain move with it (Alembic hands off, single head
  preserved), and Python stops writing those tables. Until that transfer,
  Rust reads/writes PG only via the Python deployables (HTTP), never direct.
- **Alternatives considered:** immediate dual-write (rejected — no
  dual-writer invariant; conflict resolution and migration ownership
  unsolved); Diesel/SeaORM instead of sqlx (moot until transfer; sqlx wins
  then on async-first + compile-checked queries — deferred, not decided).
- **Consequences:** One writer per table, always. Alembic keeps the single
  migration head (`alembic check` green stays green).

## ADR-06 — PG pooling: shared sync QueuePool, env-sized (keep)

- **Status:** Accepted (keep).
- **Context:** Single `create_engine` in `db/session.py` with
  `pool_pre_ping=True`, `pool_size / max_overflow / pool_timeout /
  pool_recycle` env-driven (BE-13); shared by every DB-touching deployable;
  async handlers offload via `asyncio.to_thread` (no asyncpg).
- **Decision:** Keep exactly one engine/pool per process with env-driven
  sizing. No per-router engines, no second pool implementation. If async
  throughput ever forces an async driver, it replaces this engine in one
  ADR-sized change — it never runs alongside it.
- **Alternatives considered:** asyncpg + async engine (a new dependency for
  unmeasured gain — rejected until p95 evidence demands it); PgBouncer
  sidecar (operational cost without a pooling problem — rejected);
  NullPool (loses pooling entirely — rejected).
- **Consequences:** Pool tuning is config, not code; provider-runtime opens no
  engine at all — its credential access is HTTP-only (`db/session.py:7`;
  `apps/runtime_app/credentials.py:4-12`), so it holds zero PG connections and
  this pool is not shared with it (`02` §4.4 R-2; `04` §6.2 C-03/C-04;
  `05` §5.1; `09` REQ-P0-01).

## ADR-07 — Valkey client: `redis` crate (Rust) + `redis` package (Python) (keep)

- **Status:** Accepted (keep).
- **Context:** Rust uses `redis =0.27.6` with `tokio-comp`; Python uses
  `redis >=5.0`. Valkey 8 speaks the RESP protocol, so the `redis` clients
  work unchanged against it (compose already runs Valkey, not Redis).
- **Decision:** Keep the `redis` client on both sides. No fred/valkey-proper
  second client, no raw RESP hand-rolls.
- **Alternatives considered:** fred (second idiom, migration churn for zero
  protocol gain — rejected); raw TCP RESP (reinvents pooling/pipelining —
  rejected).
- **Consequences:** Cache, idempotency keys, locks, and rate-limit counters
  share one client idiom per language; server stays Valkey 8.

## ADR-08 — Serialization/validation: serde (+serde_json) / pydantic v2 (keep)

- **Status:** Accepted (keep).
- **Context:** Rust: serde derive + serde_json (`preserve_order`); Python:
  pydantic v2 + pydantic-settings. `rust_decimal` for exact money math.
- **Decision:** serde is the single Rust serialization framework;
  pydantic v2 is the single Python validation framework. No
  `validator`-crate / marshmallow / attrs second systems.
- **Alternatives considered:** manual `FromStr`/hand validation (loses
  derive-checked schemas — rejected); prost/JSON-schema-only (wrong shape
  for this API surface — rejected).
- **Consequences:** Wire shapes derive from one schema source per language;
  `WireError` (ADR-15) stays the normalized failure for schema violations.

## ADR-09 — Auth/crypto: jsonwebtoken (Rust) + PyJWT/argon2/Fernet-KEK broker (keep-equivalent)

- **Status:** Accepted (keep-equivalent).
- **Context:** Rust verifies service JWTs with pinned `jsonwebtoken`
  (HS256, `service_auth.rs`); Python issues/verifies with PyJWT,
  hashes passwords with argon2-cffi (`core/passwords.py`), and seals
  provider credentials/secrets under versioned Fernet KEKs
  (`core/crypto.py`, `credentials_kek_id` / `kek_id` columns, re-encrypt
  on read).
- **Decision:** Keep this exact split. The KEK broker (Fernet, kid-tagged,
  single active + previous-key decrypt path) is the single credential-seal
  design on both sides — when Rust seals credentials it ports the broker,
  it does not invent a second envelope. HS256 stays the service-JWT
  algorithm; no algorithm agility without an ADR.
- **Alternatives considered:** Passport-style session store (stateless JWT
  already works service-to-service — rejected); age/XChaCha envelope
  (migration cost, no Rpoblem with Fernet — rejected); OAuth2 login flows
  for service auth (wrong trust boundary — rejected).
- **Consequences:** One token algorithm, one KEK discipline, one password
  hasher; rotation is a broker operation, not per-callsite code.

## ADR-10 — Background jobs: tokio tasks + Valkey locks in Rust; APScheduler in Python (no Kafka/NATS)

- **Status:** Accepted.
- **Context:** Python runs periodic work in-process (APScheduler:
  model-catalog sync, job scheduler sweeps). Rust has only tokio tasks +
  Valkey primitives available; there is no broker in compose and no
  at-least-once cross-process workload that needs one.
- **Decision:** Background work stays in-process: tokio tasks with Valkey
  `SET NX` leadership/lease keys in Rust; APScheduler in Python. Do NOT
  introduce Kafka, NATS, RabbitMQ, or any durable queue — rejected with
  reason: no cross-service durable-job requirement exists; a broker adds an
  operator-owned stateful service, schema/versioning burden, and failure
  modes for workloads that are periodic sweeps and retries, all of which a
  lock + idempotency key already covers.
- **Alternatives considered:** Kafka (durable log, needs ZooKeeper/KRaft
  ops + consumer-group management for sweep workloads — rejected); NATS
  JetStream (lighter but still a new stateful service with no consumer —
  rejected); Celery/arq (second Python job framework beside APScheduler —
  rejected).
- **Consequences:** Job ownership is per-deployable and visible in code;
  revisit only with a written durable-queue requirement + owner.

## ADR-11 — Distributed locking: Valkey SET NX + lease (keep)

- **Status:** Accepted (keep).
- **Context:** Single-process breakers are advisory; cross-process mutual
  exclusion (idempotency claims, sweep leadership, single-flight refresh)
  needs a distributed primitive. Valkey is already the shared data-plane
  service on `app-data`.
- **Decision:** Valkey `SET key value NX PX <lease>` (+ single-owner release
  via Lua check-and-del) is the single distributed-lock primitive. Locks
  always carry a lease (no infinite holds), fencing via idempotency-record
  state where ordering matters.
- **Alternatives considered:** PG advisory locks (ties locks to DB
  connections, fails across deployables without PG sessions — rejected);
  Redlock multi-instance (one Valkey instance exists; quorum theatre —
  rejected); file/etcd/consul locks (new services — rejected).
- **Consequences:** Every critical section names its key, lease, and owner;
  lock loss = lease expiry = safe retry, never silent double-execution.

## ADR-12 — Breaker / rate-limit: existing ports (keep)

- **Status:** Accepted (keep).
- **Context:** Python `services/reliability/breaker.py` (per-provider
  budgets, `guarded_call` in dispatch) is ported to `rust/gateway/src/
  breaker.rs` (single-process breaker map, serial-behavior parity);
  auth rate-limit keys live in `services/cache/keys.py`.
- **Decision:** Keep the ported breaker semantics as the single
  breaker/rate-limit design. No new framework (resilience4j-style,
  envoy-sidecar, gateway-plugin) — the port IS the implementation.
- **Alternatives considered:** sidecar/Envoy rate limiting (new hop, new
  config language — rejected); tower `RateLimit`/`Throttle` layers as the
  primary limiter (per-process only, no shared budget — acceptable as a
  local guard, rejected as the design).
- **Consequences:** Breaker behavior stays serial-compatible across the
  Python→Rust cutover; budgets stay per-provider with shared Valkey state
  where cross-process counting is required.

## ADR-13 — Metrics/tracing: OTEL behind the existing anchor; no new collector (keep)

- **Status:** Accepted.
- **Context:** Compose ships `x-observability: otel-off` (all OTEL vars
  empty/disabled, no collector service). JSON logs (json-file, 10m×3) are
  the only sink today; `tracing` + `tracing-subscriber(json)` in Rust,
  stdlib logging in Python. Domain `traces`/`spans` tables are product
  data, not infra telemetry.
- **Decision:** Instrument behind the existing anchor only: code may read
  the `OTEL_*` env names already defined there, but NOTHING ships or
  requires a collector, agent, or vendor SDK. Behavior with the anchor off
  = today's log-only behavior, tested as such. No Prometheus server, no
  Jaeger/Tempo, no vendor agent in compose.
- **Alternatives considered:** Prometheus + Grafana now (dashboards with no
  SLOs to plot — rejected until Stage-8 profiling defines them); vendor
  APM SDK (data egress + lock-in — rejected); structured-log-only forever
  (keeps the door shut; the anchor preserves optionality — rejected as
  permanent, accepted as today).
- **Consequences:** Zero new infrastructure; enabling telemetry later is a
  compose + env change, not a code change.

## ADR-14 — Config: per-deployable env via pydantic-settings / env (keep)

- **Status:** Accepted (keep).
- **Context:** Python `core/config.py` (`get_settings`, ~40 vars);
  compose currently shares one broad `env_file` (IN-08 documents the
  intended per-service split pending a boot-matrix proof); Rust reads
  `SERVICE_JWT_SECRET` etc. from env, fail-closed at boot.
- **Decision:** Keep per-deployable env config. No centralized config
  service, no shared config crate with cross-deployable defaults. The
  IN-08 env split proceeds as documented; secrets stay in env, never in
  the image or repo.
- **Alternatives considered:** Consul/etcd config (new service for static
  values — rejected); shared YAML config file (drift between file and env
  across deployables — rejected); figment/config-crate unification
  (fine inside Rust later, not a cross-stack decision — deferred).
- **Consequences:** Adding a setting = one field + one env var + docs;
  fail-closed on missing secrets stays mandatory.

## ADR-15 — Error handling: WireError + normalized provider errors (keep)

- **Status:** Accepted (keep).
- **Context:** Rust `error.rs` defines `AppError` → `WireError` wire shape
  with `ErrorCode`, retryability, provider attribution, and 429/rate-limit
  normalization; Python `core/exceptions.py` maps transport/timeout errors
  to `ProviderError` subclasses with log scrubbing.
- **Decision:** Keep `WireError` as the single gateway error contract and
  the single normalization table (provider HTTP/gRPC/SDK error → code +
  retryable + scrubbed message). Both stacks map into it; neither invents
  a parallel envelope.
- **Alternatives considered:** raw upstream passthrough (leaks provider
  internals + secrets to clients — rejected); gRPC-status-only model
  (HTTP/SSE surface needs its own shape — rejected).
- **Consequences:** Clients branch on `code`, not on provider strings;
  scrubbing (`_scrub_provider_text`) is load-bearing, not cosmetic.

## ADR-16 — API docs: FastAPI OpenAPI (Python) + route-level docs (Rust) (keep)

- **Status:** Accepted (keep).
- **Context:** FastAPI generates OpenAPI for every Python deployable
  automatically; the Rust gateway has no OpenAPI derive today.
- **Decision:** FastAPI's built-in OpenAPI stays the single API reference
  for Python surfaces. Rust gateway documents its routes in code + the
  architecture docs; adding `utoipa` (or equivalent) becomes required only
  when the Rust edge takes production traffic (cutover gate), not before.
- **Alternatives considered:** hand-written OpenAPI YAML now (drifts from
  code — rejected); `utoipa` immediately (ceremony on a local-only edge —
  deferred to cutover).
- **Consequences:** Docs never contradict the Python implementation; Rust
  route docs are informational until cutover makes them contractual.

## ADR-17 — Provider integrations (per provider)

Single design for all providers: one adapter per provider behind
`BaseProviderAdapter` (Python; ported 1:1 when Rust takes a provider),
with per-provider notes below. Every adapter MUST cover, at parity:
auth, serialization, streaming, tools, structured outputs, multimodal,
usage/token counting, error normalization (→ ADR-15), retry/timeout/
rate-limit (→ ADR-12), and the 50 s unary SLO. A provider that cannot meet
a capability fails closed on that capability (typed 400/501, never silent
downgrade). Custom provider rows MUST NOT weaken this bar (no `org` bug
copies — correct behavior, not copied bugs).

### ADR-17a — OpenAI (keep)

- **Status:** Accepted (keep).
- **Context:** `adapters/openai.py`: chat, Responses, embeddings, images,
  audio (transcription+speech), video adapters; SSE + Responses streaming;
  tool calling; structured outputs; usage accounting.
- **Decision:** Keep the OpenAI adapter family as the reference
  implementation other adapters are measured against.
- **Alternatives considered:** official `openai` SDK (httpx already covers
  the wire; SDK pins its own httpx version — rejected).
- **Consequences:** New provider capabilities land here first; parity
  checklists diff against this adapter.

### ADR-17b — Anthropic (keep)

- **Status:** Accepted (keep).
- **Context:** `adapters/anthropic.py`: Messages + SSE streaming, prompt
  caching integration (`caching.py` anthropic strategy), tool use,
  thinking/reasoning gating (`_shared.py` reasoning guards).
- **Decision:** Keep. Cache-point insertion stays in the adapter (not in
  callers); reasoning-gated models without `supports_reasoning` stay off.
- **Alternatives considered:** official `anthropic` SDK (same SDK-pinning
  argument as 17a — rejected).
- **Consequences:** Caching strategy `anthropic` remains adapter-owned.

### ADR-17c — Gemini API-key (keep)

- **Status:** Accepted (keep).
- **Context:** `adapters/gemini.py` `GeminiAdapter`: same wire shape as
  Vertex, API-key auth; tool-less + reasoning limits enforced at the
  shared layer (`_shared.py`, `public_gateway/_shared.py`).
- **Decision:** Keep key-auth Gemini separate from Vertex (different auth
  and quota model, shared serialization).
- **Alternatives considered:** merging key/Vertex into one class (auth
  branches would leak into every method — rejected); `google-generativeai`
  SDK (wire is stable REST over httpx — rejected).
- **Consequences:** Serialization fixes apply once (shared helpers); auth
  fixes apply per class.

### ADR-17d — Vertex AI (INVESTIGATE)

- **Status:** Investigate (open).
- **Context:** `VertexAdapter` exists (service-account auth via
  `google-auth`, token fetch, streaming) but service-account provisioning,
  quota/project setup, and model-availability verification are NOT done in
  this environment; error paths (`vertex auth failed`, validation,
  discovery) are the least exercised in the tree.
- **Decision:** Vertex stays flagged INVESTIGATE: keep the adapter code,
  but gate production enablement on (1) a verified service-account auth
  round-trip, (2) a recorded model-discovery + chat/stream/tool minimum,
  (3) quota + region documentation. Until then Vertex rows are
  fail-closed (typed error, never silent fallback to Gemini-key).
- **Alternatives considered:** enabling Vertex on code-read confidence
  (rejected — auth/STS paths must be exercised); deleting the adapter
  (rejected — design is sound, evidence is missing).
- **Consequences:** An INVESTIGATE note, not a removal; enablement needs
  the three evidence items above, nothing more.

### ADR-17e — Bedrock converse-stream via boto3 (keep)

- **Status:** Accepted (keep).
- **Context:** `adapters/bedrock.py` uses boto3 (SigV4 handled by the SDK),
  converse-stream, lazy client construction, bedrock caching strategy.
- **Decision:** Keep boto3 as the single Bedrock integration (it IS the
  SigV4 implementation). No hand-rolled SigV4, no second AWS SDK.
- **Alternatives considered:** hand-signed HTTP via httpx + SigV4
  (re-implements credential-chain + signing — rejected); `aioboto3`
  (second async idiom for one client — rejected; sync boto3 calls stay
  off the loop via the existing thread offload).
- **Consequences:** AWS credential chain (env/role) is the only auth
  path; region pinning stays explicit config.

### ADR-17f — CUSTOM OpenAI-compatible (keep)

- **Status:** Accepted (keep).
- **Context:** `ProviderType.CUSTOM`: OpenAI-compatible endpoints (self-host
  gateways, proxies); implicit-noop caching (`caching.py`); edit-capable
  set includes CUSTOM (`stream_service.py`).
- **Decision:** Keep CUSTOM as a first-class type routed through the
  OpenAI wire shape with per-row base-URL + key. CUSTOM rows get the same
  timeout/retry/breaker/error-normalization treatment — "compatible" never
  means "unvalidated."
- **Alternatives considered:** free-form per-row driver plugins (unbounded
  matrix — rejected); treating CUSTOM as second-class (loses the
  self-host story — rejected).
- **Consequences:** Compatibility bugs are fixed in the OpenAI wire path
  once, benefiting CUSTOM automatically.

## ADR-18 — Storage: PG + Valkey + Qdrant + local volumes (keep; S3-compatible evaluated)

- **Status:** Accepted (keep, with evaluation noted).
- **Context:** PG 17 (system of record), Valkey 8 (cache/locks/counters),
  Qdrant v1.12.4 (vectors, REST over httpx — no `qdrant-client`), local
  named volumes (model caches, postgres/valkey/qdrant data). `boto3`
  present for Bedrock, not yet for object storage.
- **Decision:** Keep this four-part topology. S3-compatible object storage
  is EVALUATION-ONLY: adoptable later for blobs/artifacts via the already-
  present boto3, against documented durability/versioning needs — not
  pre-provisioned, not in compose now.
- **Alternatives considered:** S3 now (no durability/versioning requirement
  written; adds bucket lifecycle + egress cost — deferred); MinIO sidecar
  now (same argument — deferred); PG large-object/blob columns (bloats
  the system of record — rejected).
- **Consequences:** Blobs stay local-volume + PG-pointer until the S3
  evaluation writes its requirement; vectors never move into PG.

## ADR-19 — Security items (§7.5) (keep-equivalent, each)

Each item below is keep-equivalent: retained as-is in Python; the Rust
port (where applicable) uses the named single equivalent.

- **S-01 Password hashing (argon2):** `argon2-cffi` (`core/passwords.py`).
  Keep. Rust equivalent when needed: `argon2` crate, same params. No
  bcrypt/scrypt second hasher. (Alternatives: bcrypt — weaker memory
  hardness, rejected.)
- **S-02 JWT issue/verify (PyJWT / jsonwebtoken, HS256):** Keep both
  pinned as-is (ADR-09). No additional JOSE library. (Alternatives:
  `python-jose` — unmaintained lineage, rejected.)
- **S-03 Credential sealing (Fernet KEK broker, kid-tagged):** Keep
  (`core/crypto.py`, re-encrypt-on-read). Rust equivalent: `fernet` crate
  with the same kid discipline. No second envelope. (Alternatives:
  age/XChaCha — rejected per ADR-09.)
- **S-04 Upload parsing (python-multipart):** Keep via FastAPI/Starlette
  upload handling; size caps + type checks stay at the route layer. No
  second multipart parser. (Alternatives: hand-rolled parsing — rejected.)
- **S-05 Email validation (email-validator):** Keep for account flows.
  No regex hand-rolls. (Alternatives: regex-only — deliverability checks
  lost, rejected.)
- **S-06 Service-to-service auth (bearer INTERNAL_SERVICE_TOKEN +
  service JWT, fail-closed):** Keep; Rust enforces the same checks at its
  edge (`service_auth.rs`, `main.rs` boot requirement). No mTLS mesh now.
  (Alternatives: mTLS/SPIFFE — operational cost without a spoofing
  requirement, deferred.)
- **S-07 Transport TLS (rustls in Rust; uvicorn TLS termination in
  Python deploys):** Keep rustls-only in Rust (no native-tls). Internal
  compose traffic stays on isolated networks (`edge`/`app-data`/`ml`,
  IN-08) with loopback-bound host ports. (Alternatives: system OpenSSL —
  rejected per ADR-03.)
- **S-08 Secrets handling (env-only, no repo/image secrets; scoped
  frontend env):** Keep; frontend receives only `BACKEND_URL` +
  `NEXT_PUBLIC_*` (compose `frontend.environment`), never JWT/DB secrets.
  (Alternatives: committed `.env` / baked secrets — rejected.)
- **S-09 Log scrubbing (provider-text scrubbers in exception paths):**
  Keep as load-bearing (`_scrub_provider_text`, `_scrub_log`); every new
  error path scrubs before logging/returning. (Alternatives: raw upstream
  text — secret leak, rejected.)
- **S-10 Dependency/SBOM hygiene (pinned Rust `=` versions; Python
  lower-bounds + lockfile):** Keep pinning discipline; no unpinned
  additions. (Alternatives: floating ranges in Rust — irreproducible
  builds, rejected.)

---

## Decision log (one library per purpose)

| Purpose | Library | State |
|---|---|---|
| Edge HTTP framework (Rust) | axum 0.8.9 | keep |
| Async runtime (Rust) | tokio 1.54 | keep |
| HTTP client (Rust) | reqwest (rustls, no defaults) | keep |
| HTTP client (Python) | httpx (pooled) | keep + fix |
| ORM / migrations | SQLAlchemy 2.0 / Alembic | keep (owner) |
| PG driver | psycopg binary (sync) | keep |
| PG pooling | single QueuePool, env-sized | keep |
| Valkey client | redis crate / redis pkg | keep |
| Serialization | serde / pydantic v2 | keep |
| Service JWT (Rust) | jsonwebtoken HS256 | keep |
| JWT / passwords (Python) | PyJWT / argon2-cffi | keep |
| Credential sealing | Fernet KEK broker | keep |
| SSE/streaming | StreamFormatter | keep |
| Jobs (Python) | APScheduler | keep |
| Jobs (Rust) | tokio tasks + Valkey locks | keep |
| Dist. locking | Valkey SET NX + lease | keep |
| Breaker/rate-limit | ported breaker | keep |
| Telemetry | OTEL anchor (off), logs only | keep |
| Config | env per deployable | keep |
| Error contract | WireError | keep |
| API docs | FastAPI OpenAPI (+utoipa at cutover) | keep |
| OpenAI/Anthropic/Gemini | httpx adapters | keep |
| Vertex | adapter present | INVESTIGATE |
| Bedrock | boto3 | keep |
| CUSTOM | OpenAI-compatible | keep |
| Vector store | Qdrant REST (no client lib) | keep |
| Object storage | S3-compatible | evaluate only |
| Uploads/email | python-multipart/email-validator | keep |
