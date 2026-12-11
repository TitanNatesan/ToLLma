# Service Ownership & Responsibility Matrix

Status: production-readiness inventory (branch `rust-dev`, 2026-12-08).
Method: direct code reads, no graph index (stale). Every claim carries
`file:line`. Where sources disagree, code wins and the conflict is noted here.
Classifications use the mission's eight: true duplication / compat adapter /
temporary migration / rollback-only / shared library / separate legitimate
workload / unused / unknown.

## 1. Service topology (current)

Target architecture is four logical services: S1 gateway, S2 provider-runtime,
S3 platform, S4 workspace (`docs/migration/architecture/ADR/ADR-01.md:5`,
`ADR-02.md:5`, `ADR-09.md:5`, `ADR-14.md:9-18`).

| Logical service | Deployable(s) in `docker-compose.yml` | Language | Evidence |
|---|---|---|---|
| S1 gateway (target) | `gateway` (Rust, not in compose yet) | Rust | `ADR-01.md:5`; `rust/gateway/src/routes.rs:1545-1554` |
| S1 gateway-python-legacy | `gateway-python-legacy` | Python | `docker-compose.yml:80`; `backend/apps/gateway_app/main.py:1-18` |
| S2 provider-runtime | `provider-runtime` | Python | `docker-compose.yml:114`; `ADR-09.md:5`; `backend/apps/runtime_app/main.py:1-9` |
| S3 platform + S4 workspace | `platform-workspace` (one image, logical split) | Python | `docker-compose.yml:147`; `ADR-02.md:5`; `backend/apps/platform_app/main.py:1-18` |
| Monolith (retire-don't-rename) | `backend` | Python | `docker-compose.yml:21-23`; `ADR-14.md:9-18` amendment; `backend/src/tollms/main.py:97` |
| Sidecars | `embd`, `ocr`, `laya` | Python | `docker-compose.yml:204,278,309`; `ADR-14.md:14-18` |
| Data/cache | `postgres`, `valkey`, `qdrant` | — | `docker-compose.yml:2,185,327` |

`ADR-02.md:5` keeps S3+S4 in one deployable "until deploy cadence or team size
forces the split"; `ADR-03.md:6` fixes one Postgres 17 with schemas
`gateway`/`platform`/`workspace` and per-service Alembic chains.

## 2. Responsibility matrix

Authoritative service = target owner per ADRs/contracts. "Legacy/duplicate"
lists what exists in code today.

| Capability | Authoritative service | Language | Legacy / duplicate implementation | Final action |
|---|---|---|---|---|
| Public gateway APIs | S1 gateway | Rust | `gateway-python-legacy`: `api/public_gateway/router.py:29,216-341`, `api/gateway/router.py:23,27,68-129`; Rust table `rust/gateway/src/routes.rs:1545-1554` | Strangler cutover; keep Python for routes Rust lacks until parity (see `API_CONTRACTS.md`) |
| Provider adapters / execution | S2 provider-runtime | Python (`ADR-09.md:5`) | In-process `services/gateway/adapters/base.py:212`, `services/gateway/dispatch.py:19`; Rust upstream `rust/gateway/src/upstream.rs:325` (ReqwestUpstream) | Move verbatim to S2 (`apps/runtime_app/routers/invoke.py:47`); Rust port only on measured bottleneck |
| Authn (sessions/users) | S3 platform | Python | `api/auth/service.py:339` (login), `core/dependencies.py:58,106` (`get_current_user`, `require_active_user`) | Stays S3; token/session store shared via Valkey/PG |
| Authz / tenant scoping | S3 platform | Python | `services/orgs/membership.py:39,44` (`require_org_member`, `require_org_perm`); `services/orgs/guards.py` via re-export shim `api/orgs/common/guards.py:1-6` | Stays S3; callers in S4 use the same membership service |
| API-key auth | S3 platform (canonical `services/api_keys/keys.py:375`) | Python at edge | Two dependency wrappers: `services/gateway/auth.py:53-78` vs `api/public_gateway/service.py:161-186`; Rust edge `rust/gateway/src/routes.rs:699-707` | Delete one wrapper; Rust edge validates via key-context seam (`INTER_SERVICE_CONTRACTS.md:85-98`) |
| Rate limiting | S1 gateway | Rust | Python `services/gateway/limits.py:869` (`check_request`), `:920` (`record_usage`); Rust `rust/gateway/src/limits.rs:317` (`evaluate`), `:451` (`is_overbudget`) | Rust authoritative at edge; Python keeps generation-path accounting until S1 cutover |
| Cost calculation | Shared pure logic: S1 Rust + S4 Python | Rust & Python | `services/gateway/costing.py:84` (`calculate`); `rust/gateway/src/costing.rs:51` (`calculate`) | Keep both (different runtimes); cross-language parity is UNKNOWN (each side has its own unit tests in `rust/gateway/src/costing.rs` and `backend/tests`) |
| Usage / ledger accounting | S3 owns `api_request_logs`; S4 owns `request_logs` + `messages` | Python | Writers: `services/gateway/api_logs.py:261`, `services/request_logs.py:76`, `services/generation/finalize.py:262`; Rust ledger sink `rust/gateway/src/providers.rs:266` (`LedgerSink`) | Route both gateways through `POST /internal/v1/ledger-append` (`api/request_logs/internal.py:361`); never merge ledgers (`docs/quality/architecture/LEDGER_OWNERSHIP.md:3`) |
| Prompt logging | S4 workspace | Python | `services/prompt_logging/capture.py:181-182`, `queue.py:231`; both gateways enqueue via `services/clients/workspace.py:176` | Keep single writer queue; no `ledger-append` target yet (`LEDGER_OWNERSHIP.md:23`) |
| Guardrail policy resolution / evaluation | S4 workspace (policies, remote evaluators); deterministic scan compiled into S1 | Python + Rust | `services/guardrails/resolution.py:85`, `evaluation.py:254,277`, `enforcement.py:41,333`; Rust `rust/gateway/src/guardrails.rs:412` (`evaluate_deterministic`) | Per `ADR-08.md:5`: deterministic in S1, Laya/LLM/moderation/JEV behind S4 eval API; never bypass on outage |
| Model catalog / routing | S3 platform (providers/models); S4 workspace (`model_repository`, per `ADR-03.md:5`); routing selector shared | Python | `services/model_repository/sync.py:244`; `services/routing/selector.py:82`; callers `api/keys/routing.py:137`, `api/gateway/_shared.py:974`; Rust model entry `rust/gateway/src/providers.rs:227` (`ModelCatalog`) | Keep registry split per `REGISTRY_OWNERSHIP.md:10-17`; routing selector stays a shared pure library |
| Embeddings | S4 workspace API + `embd` sidecar | Python | `services/embeddings/client.py:58` (`EmbdClient`); `api/embedding_service/router.py:22`; `api/embedding_models/router.py:22` | Sidecar owns vector compute; workspace owns catalog/mappings |
| OCR | `ocr` sidecar | Python | Backend client `services/ocr/client.py:35`; backend routing copy `services/ocr/routing.py:44`; engine `ocr/src/ocr/engine/service.py:60` | Sidecar authoritative; backend keeps only the thin client + mirrored routing |
| KB ingestion / retrieval | S4 workspace | Python | `api/kb/router.py:31`, `services/kb/ingestion.py:215`, `services/kb/retrieval.py:90`; Qdrant transport `services/kb/qdrant_store.py:79` | Stays S4; vectors in Qdrant, mappings in PG (`REGISTRY_OWNERSHIP.md:17`) |
| Background jobs | platform-workspace deployable (S3/S4 co-hosted) | Python | `services/jobs/scheduler.py:29`; started in `api/lifespan.py:57`; gateway only sweeps generations (`apps/gateway_app/main.py:57,66-75`) | Single scheduler owner; gateway must not sweep (`apps/platform_app/main.py:103-105`) |
| Outbox | Per-writer schema; relay in platform-workspace | Python | `services/outbox/append.py:24`; relay `services/outbox/relay.py:46,90` | PG outbox → Valkey Streams (`ADR-07.md:6`); NATS only on second consumer |
| Email / notifications | Shared library + owning domain | Python | Email `services/email/service.py:133`; notifications written by `services/guardrails/notify.py:125,213` and `services/orgs/audit.py:22`; API `api/notifications/service.py:21` | Email stays a library; notification rows stay with the emitting domain, read API in workspace |

## 3. Duplicate register

### D-01 API-key auth dependency (two implementations)
- Classification: **true duplication**.
- Evidence: `services/gateway/auth.py:53-78` vs `api/public_gateway/service.py:161-186` (same checks in the same order: parse, authenticate, owner state, pending deletion, enabled, expiry, IP rules).
- Owner: S3 platform owns `KeyContext` (`services/api_keys/keys.py:375`); S1 edge owns enforcement.
- Purpose of the compatibility layer: none documented; both are live imports.
- Removal condition: public-gateway routers import `services.gateway.auth.api_key_required`.
- Deprecation deadline: UNKNOWN (no date in code or ADRs).
- Tests: UNKNOWN (no test targets the duplicate pair; the public-gateway suite lives under `backend/tests/public_gateway/`).

### D-02 Per-key analytics (three implementations)
- Classification: **true duplication** (one dead).
- Evidence: `services/gateway/api_logs.py:374` `key_analytics` (imported only by tests: `tests/test_analytics_consistency.py:211`, `tests/public_gateway/test_api_logs.py:21`); `api/keys/analytics.py:242` `get_analytics` (live via `api/keys/router.py:167`); `services/analytics/aggregations.py:403` `totals` (live via `api/analytics_api/service.py:165`).
- Both live engines merge the gateway and chat ledgers independently (`api/keys/analytics.py:275-277`, `services/analytics/aggregations.py:403-433`).
- Removal condition: migrate `api_logs.key_analytics` tests, delete it; then converge key-scoped totals on one engine.
- Deprecation deadline: UNKNOWN.
- Tests: `tests/test_analytics_consistency.py`, `tests/public_gateway/test_api_logs.py`, `tests/keys/test_key_usage_stamps.py:445`.

### D-03 Internal service auth (two stubs)
- Classification: **true duplication** (by value).
- Evidence: `api/internal_auth.py:28-37` vs `apps/runtime_app/auth.py:27-36` (same `INTERNAL_SERVICE_TOKEN` check, constant-time compare, 503 when unset).
- Owner: each deployable imports its own copy; no shared package.
- Removal condition: one shared `internal_auth` module used by both apps.
- Deprecation deadline: UNKNOWN.
- Tests: UNKNOWN (no test targets the two stubs as a pair).

### D-04 Monolith vs platform app factory
- Classification: **temporary migration** (strangler).
- Evidence: `tollms/main.py:97` `create_app`; `apps/platform_app/main.py:121` `create_app` ("Moved verbatim from `tollms.main`", `:7-9`); `apps/gateway_app/main.py:91`; `apps/runtime_app/main.py:49`.
- Removal condition: monolith retirement in Wave 5, which "rides the traffic cutover, never solo" (`ADR-14.md:31`).
- Deprecation deadline: tied to cutover, no date.
- Tests: UNKNOWN (no test targets the factory duplication).

### D-05 Public-gateway leave-behind delegates
- Classification: **compat adapter**.
- Evidence: `api/public_gateway/service.py:128-293` contains 17 "Leave-behind delegate" wrappers importing from `api/public_gateway/_shared.py` (e.g. `:222-228` `execute_unified`, `:198-216` `_log_request`). `_shared.py:1-8` documents the split.
- Purpose: keep the historical `public_gateway.service` import surface for routers and tests after the implementation moved to `_shared.py`.
- Owner: S1 gateway team.
- Removal condition: routers/tests import `_shared` directly.
- Deprecation deadline: UNKNOWN.
- Tests: UNKNOWN (the `backend/tests/public_gateway/` suite covers the surface, not the wrappers specifically).

### D-06 KB rag / eval engines (test-only in production)
- Classification: **unused** (production), kept as test support.
- Evidence: `services/kb/rag.py`, `services/kb/eval.py`; production retrieval uses `services/kb/retrieval.py:90`. Imports only in tests: `tests/test_kb_p4_services.py:17-20`, `tests/test_p25_full_security.py:194,307`, `tests/test_implemented_unverified_pin.py:324`, `tests/test_live_sec_reliability_org.py:220`.
- Removal condition: delete with their tests, or promote if a production caller appears.
- Deprecation deadline: UNKNOWN.

### D-07 Eval embedding / OCR engines (test-only in production)
- Classification: **unused** (production).
- Evidence: `services/evals/embedding_eval.py`, `services/evals/ocr_eval.py`; imports only in `tests/test_evals_p6.py:20-22` and `tests/test_implemented_unverified_pin.py:322,528,586`; `services/evals/fixtures.py:4` references `ocr_eval.readiness`.
- Removal condition: same as D-06.

### D-08 Qdrant delete/drop paths
- Classification: **shared library** with one **true duplication** inside it.
- Evidence: transport `services/kb/qdrant_store.py:219` (`HttpQdrantStore.delete_points`), fake `:313`; purge HTTP path `api/kb/purge.py:126` (`drop_collection`) and its point deleter (`_real_qdrant_purger`, `api/kb/purge.py:150`); adapter `api/kb/documents.py:257` (`_PurgeSeamStore.delete_points`); collection drop is reached from `api/kb/migrations.py:209`. Test helper `tests/test_live_qdrant_verify.py:101`.
- Duplication: `purge.py` re-implements HTTP point delete instead of calling `qdrant_store`.
- Removal condition: route purge through `QdrantStore`; keep the test fake.
- Deprecation deadline: UNKNOWN.

### D-09 OCR text-sufficiency / routing rule
- Classification: **true duplication** (by value, intentional mirror).
- Evidence: backend copy `services/ocr/routing.py:1-47` (`route_input` at `:44`, thresholds `:17-18`); OCR service `ocr/src/ocr/engine/service.py:36-62` (`route_input` at `:60`).
- Documented purpose: backend needs only the gate; divergence fails safe ("never silent loss", `routing.py:5-7`).
- Owner: OCR service is the source of truth; backend copy is the mirror.
- Removal condition: shared package or an OCR routing endpoint.
- Deprecation deadline: UNKNOWN.
- Tests: `ocr/tests/test_engine.py:67`.

### D-10 Rust gateway vs Python gateway routes
- Classification: **temporary migration**.
- Evidence: `rust/gateway/src/routes.rs:1545-1554` implements 4 functional API routes plus 2 health routes; Python implements 8 public + 6 in-app routes (`api/public_gateway/router.py:216-341`, `api/gateway/router.py:68-129`).
- Removal condition: route parity; then retire `gateway-python-legacy`.

### D-11 Service-identity prefix acceptance
- Classification: **compat adapter**.
- Evidence: `apps/runtime_app/auth.py:19-20,39-43` accepts legacy `s1-` and renamed `gateway` identities; comment says "legacy-for-one-release".
- Purpose: tolerate both caller identities during the gateway rename.
- Owner: the gateway rename wave (`ADR-14.md:9-18`).
- Removal condition: drop `s1-` after the rename cutover.
- Deprecation deadline: "one release" (no date).
- Tests: UNKNOWN (no test names the legacy prefix).

### D-12 API-layer re-export shims
- Classification: **compat adapter**.
- Evidence: `api/orgs/common/guards.py:1-6`, `api/orgs/common/membership.py:1-5`, `api/orgs/common/audit.py:1-5` ("Thin re-export shim (transition compat)"), `api/kb/service.py:1-8` (delegates to `kbs/documents/jobs/migrations/retrieval_probe/ingest_worker`), and `core/deps.py:1-6` (re-exports `get_db`).
- Purpose: keep legacy import paths working while the implementation moved to `services/`.
- Owner: the canonical service modules (`services/orgs/*`, `api/kb/*`).
- Removal condition: importers move to the canonical modules.
- Deprecation deadline: UNKNOWN.
- Tests: UNKNOWN (importers exercise the shims; no dedicated test).

## 4. Classification summary

| Classification | Register entries |
|---|---|
| true duplication | D-01, D-02, D-03, D-08 (inner), D-09 |
| compat adapter | D-05, D-11, D-12 |
| temporary migration | D-04, D-10 |
| rollback-only | none evidenced |
| shared library | D-08 (outer) |
| separate legitimate workload | cost calculation (matrix), sidecars |
| unused | D-06, D-07 |
| unknown | none; deadlines are UNKNOWN where noted |

## 5. UNKNOWNs

- Deprecation deadlines for D-01…D-12: no dates exist in code or ADRs.
- Whether `gateway-python-legacy` retires before or after the monolith: `ADR-14.md:31` Wave 5 ties the monolith to traffic cutover; the gateway leg has no wave assignment.
- Ownership of `embedding_models` partition (platform registry semantics per `REGISTRY_OWNERSHIP.md:16` vs workspace mount per `apps/platform_app/main.py:39-40`): both are evidenced; the split is not resolved in the ADRs.
