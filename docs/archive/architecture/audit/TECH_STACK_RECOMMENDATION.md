# Technology Stack Recommendation

> Per-service stack for Proposal B (Hybrid). Each entry: selection, responsibility, alternatives, trade-offs, maturity.
> Official references: docs.rs / github.com links included where load-bearing.

## S1 — Gateway (Rust)

| Choice | Responsibility | Why | Alternatives / trade-off |
|---|---|---|---|
| **Tokio** (tokio.rs) | Async runtime | De-facto standard; `select!` gives structured cancel/deadline propagation the SSE lifecycle needs | `async-std` — smaller ecosystem, rejected |
| **Axum** (`github.com/tokio-rs/axum`) | HTTP + SSE + routing | Tower-native (timeouts, concurrency limits, tracing as middleware); extractor model maps to current `Depends` gates | `actix-web` — mature but actor model fits less; `poem` — thinner ecosystem |
| **Tower** (`timeout`, `concurrency-limit`, `governor` or custom Valkey gate) | Timeouts, rate limits, bulkheads | Direct encoding of today's per-family `provider_timeout` (120–300s) and Valkey reservation gates | Hand-rolled — rejected (re-implements tower) |
| **`reqwest`** (+ `eventsource`/`bytes`) | S2 streaming calls, sidecar probes | Connection pooling + streaming bodies; matches current `httpx` usage shape | `hyper` directly — more control, more code; unjustified |
| **`sqlx`** (postgres, compile-checked queries) | Ledger-append *client* calls are HTTP; `sqlx` only if S1 ever needs direct reads (default: none) | Type-checked SQL for the spend-fallback path if it stays in S1 | `tokio-postgres` — lower level; `diesel` — sync-first |
| **`redis`** (`github.com/redis-rs/redis-rs`, async) | Reservations, idempotency, context cache | Same Valkey protocol today's `redis.asyncio` speaks | `fred` — fine alternative, smaller community |
| **`rust_decimal`** | Per-1M money math | Matches current `Decimal` semantics; deterministic rounding | `f64` — rejected (money) |
| **`jsonwebtoken` + `cookie`** | JWT/session validation at edge | Ports current `decode_token` + httpOnly-cookie logic | Session store stays Valkey (shared) |
| Contract codegen | `prost` (if gRPC chosen) else `serde`+`utoipa` for REST/JSON | `serde` is mandatory in both; `prost` only if ADR-05 picks gRPC for S1→S3/S4 | `rkyv` — rejected (stability) |

Maturity: all choices are >5-year, 10k+-star projects with corporate backing (Tokio/Axum under tokio-rs). Operational note: Rust services get the same `/health/ready` functional probe pattern (DB+Valkey reachable) the compose file already mandates.

## S2 — Provider Runtime (Python, current code moved)

| Choice | Responsibility | Why |
|---|---|---|
| **FastAPI + `uvicorn`** | Internal `/invoke` (streaming) + `/probe` | Current adapters are ASGI-shaped already; move, don't rewrite |
| **`httpx`** | All non-AWS/non-Vertex HTTP | Already the transport; keep pooling/timeout config |
| **`boto3`** | Bedrock SigV4 + Converse | Only sane SigV4 path; `asyncio.to_thread` pattern already proven |
| **`google-auth`** | Vertex service-account tokens | Same; keep `asyncio.to_thread` |
| **Pydantic v2** | `UnifiedProviderRequest` / `StreamChunk` wire models | Codegen target for the Rust side (`serde` mirror) |

No new dependencies. The one structural addition is FastAPI streaming responses for S1→S2 chunk relay (already done for browsers; reuse).

## S3 / S4 — Platform + Workspace (Python, current code moved)

Unchanged stack: **FastAPI, SQLAlchemy 2.x, Alembic, Pydantic v2, `redis.asyncio`, APScheduler, `httpx`** (+ domain libs: `argon2-cffi`, `pyjwt`, `cryptography`/Fernet, `pypdf`/`pypdfium2`/`pillow`, `python-multipart`, `fpdf2`/`openpyxl`). No justification exists to swap any of these: the 683-test suite pins their behavior, and none is a bottleneck.

Event/outbox relay: **in-DB outbox + lightweight relay worker** (Python, `asyncio`, same image initially). Broker: **Valkey Streams** (`XADD`/`XREADGROUP`) — already deployed, zero new infrastructure; graduate to **NATS JetStream** (`nats.rs` Rust client / `nats-py`) only when persistence/replay requirements exceed Streams (ADR-07).

## Cross-cutting

| Choice | Responsibility | Why |
|---|---|---|
| **OpenTelemetry** (`opentelemetry-python`, `tracing`+`opentelemetry` Rust) + existing `traces/spans` tables | Trace propagation (`X-Request-ID` → spans) | Headers first, SDKs second; preserves the current trace data model |
| **Pydantic↔serde contract repo** (JSON Schema generated from Pydantic, consumed by `schemars`→`typify` or `prost` from `.proto`) | S1↔S2/S3/S4 wire safety | Single source of truth; CI cross-language contract tests (port `test_translation`, `test_sdk_compat`, `test_embd_contract_drift` patterns) |
| **Compose (dev + prod-small)** | Orchestration | No Kubernetes until measured need (team size, multi-region, or autoscaling evidence); Compose already encodes healthchecks, caps, and loopback bindings |
| **CI gates per service** | `cargo test` + `pytest` + contract tests + `alembic check` per schema | Extends today's green-`check` invariant to each schema owner |

## What was considered and rejected

- **Rust for adapters now** (Proposal A): rejected on port-cost vs tested-behavior (Document 3 §2); kept as a sequenced option.
- **NATS/Kafka from day one**: rejected — no second consumer exists for any event; Valkey Streams suffices; revisit via ADR-07.
- **Kubernetes immediately**: rejected — single-team, single-region, local-first open-source story; Compose + per-service scaling covers it.
- **`pgvector` replacing Qdrant**: rejected — V2 hard constraint (Qdrant, never pgvector) plus existing `qdrant_store` investment.
- **gRPC everywhere**: deferred to ADR-05 — REST+JSON first for S1→S3/S4 (team fluency, Pydantic-shaped contracts); gRPC only where codegen strictness proves necessary.
- **New auth/ORM/email libraries**: rejected — `argon2`, `PyJWT`, SQLAlchemy, `smtplib` paths are correct and tested.
