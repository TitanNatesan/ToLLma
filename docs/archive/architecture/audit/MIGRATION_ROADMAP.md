# Migration Roadmap

> Proposal B execution order. Each phase is independently shippable and reversible.
> "Preserve" means move verbatim (history kept via `git mv`, OpenAPI diff clean — the repo's established move discipline).

## Phase 0 — Contracts + seams (2–3 weeks, no behavior change)

1. Freeze canonical contracts: `UnifiedProviderRequest`, `StreamChunk` events, `KeyContext`, `ModelEntry`, `LedgerAppend`, `GuardrailVerdict` (JSON Schema from current Pydantic models + Rust `serde` mirrors + cross-language contract tests in CI).
2. Stand up `docs/architecture/audit/` decisions (this set) as ADRs; resolve ADR-01…ADR-08 (Document 8) — nothing downstream starts with open contracts.
3. Add per-request `X-Request-ID` / `X-Deadline-Ms` propagation (headers today, OTel SDKs later).
4. Dual-ledger test harness: extend `test_streaming_usage` exactly-once tests to cover the future ledger-append seam.
5. Completion: contract CI green; OpenAPI diff clean; `alembic check` green.

## Phase 1 — Extract Provider Runtime S2 (Python service, low risk)

Move `services/gateway/adapters/*`, `factory.py`, `dispatch.py`, `translators.py`, `caching.py`, `provider_health.py` probes behind internal `POST /internal/v1/invoke` + `/probe` in a new `runtime/` deployable (same image recipe, new compose service). Gateway calls it over localhost HTTP with the S2 contract.

- Preserve: every adapter, translator, and contract test verbatim (`test_openai_*`, `test_anthropic_*`, `test_bedrock*`, `test_caching*`, `test_translation`, `test_endpoints`).
- Risk: serialization of `StreamChunk` across one extra hop (measure p50/p99 delta; budget ≤2ms).
- Rollback: env flag routes `build_adapter` back to in-process.
- Completion: all provider + streaming + caching tests green against the service; live smoke on all 5 families.

## Phase 2 — Rust Gateway S1 (the main build)

Implement S1 per the stack (Document 6): ingress, auth/key gates, resolution-cache reads, reservation protocol, costing math, deterministic guardrails in-process, SSE framing, idempotency, breaker. S2/S3/S4 are HTTP backends.

- Preserve: wire behavior byte-for-byte (replay `test_sdk_compat` + e2e `live-*` suites through S1).
- Migrate: `key_policy.py` ordering, `limits.py` buckets, `costing.py` math (property-test Rust vs Python on recorded fixtures), `deterministic.py` + `resolution.py`.
- Risk: money-path divergence (mitigated by fixture replay + dual-run shadow traffic), SSE backpressure semantics.
- Rollback: Compose flag sends traffic to the monolith edge (keep monolith routers until Phase 2 exit).
- Completion: public + internal planes green through S1; breaker/idempotency/budget failure-injection tests green; p99 ≤ monolith.

## Phase 3 — Ledger + outbox (accounting safety)

Move `ApiRequestLog`/`RequestLog` appends behind `POST /internal/v1/ledger-append` (S3/S4 owned); add per-schema outbox tables + relay to Valkey Streams; analytics/rollup consume the stream.

- Preserve: dual ledgers, `usage_estimated` semantics, daily aggregates.
- Risk: double-append during cutover (dual-write flag + `request_id` dedupe, one release only).
- Rollback: flag reverts to direct SQL; outbox rows drain naturally.
- Completion: `test_streaming_usage` + `test_analytics_consistency` green across the seam; zero unreconciled reservations in soak.

## Phase 4 — Split control plane S3 and workspace S4 (physical only when needed)

Start as one Python deployable (monolith minus hot path); split into S3/S4 images when deploy cadence or team size demands. Move jobs to owners (budget-holds→S3, repo sync→S4, health→S2/S1, rollups→S4, cleanups→S3). Agent runs get a durable queue + lease + worker (in S4, Python) before any scale claim.

- Preserve: 404-oracle guards, audit writers, RBAC.
- Risk: distributed authz reads (membership API SLO ≤50ms, cached).
- Rollback: single-image deploy (routers recombine; schemas stay separate).
- Completion: per-service `/health/ready`, per-schema `alembic check`, independent deploys demonstrated.

## Phase 5 — Harden + optionally deepen

OTel SDKs, NATS evaluation (ADR-07), Rust adapter ports only on measured evidence (per-family benchmarks + missing-feature pressure), K8s evaluation (only on autoscaling/multi-region evidence).

## Order summary

Contracts → S2 extraction → S1 build → ledger/outbox → S3/S4 physical split → hardening.
Never first: Rust adapters, K8s, NATS, database-per-service, splitting the workspace seam by language.

## What is NOT migrated

Adapters/translators (stay Python indefinitely until evidence), embd/ocr/laya (unchanged), control-plane CRUD (stay Python), deterministic-guardrail *semantics* (ported, not redesigned), frontend (no changes beyond base URLs).

## What remains unchanged throughout

Public `/v1` + internal `/api/v1` wire contracts, 404-oracle semantics, fail-closed budgets, fail-open rate limits, Fernet/SHA-256 credential handling, single-head-per-schema migrations, Qdrant-never-pgvector, agents-never-bypass-gateway.

## Testing gates (every phase)

Unit + boundary (`test_services_boundary` extended to service seams) + provider contract + cross-language contract + streaming/cancel/reattach + failure injection (S2/S3/PG/Valkey down per Document 4 §5) + load (p50/p99/TTFT vs baseline) + full e2e. No phase exits with red gates.

## Rollback strategy

Every phase ships a flag or a coexisting path (in-process adapters, monolith edge, direct-SQL ledger, single image). Rollback is a Compose/env change, never a data migration (schemas move additively; no destructive DDL in any phase).
