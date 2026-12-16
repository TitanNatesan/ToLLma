# Service Elimination Report — ToLLma Consolidation

Date: 2026-12-16
Evidence: `docker-compose.yml`, `backend/apps/*`, `.env.example`, `scripts/*`, frontend source/tests, `docs/quality/final-consolidation/*`.

## 1. Original service inventory (pre-mission)

13 Compose service definitions: `postgres`, `migrate`, `gateway-python-legacy`, `gateway`, `provider-runtime`, `platform-workspace`, `qdrant`, `embd`, `tei`, `ocr`, `laya`, `valkey`, `frontend`.
Non-Compose: `landing/` static export.
In-process workers: 2 APScheduler instances (9 ops jobs + 1 repo sync), 3 platform threads (outbox relay, KB ingest, prompt-log queue) + legacy gateway prompt-log thread, in-process generation tasks; no dedicated worker containers.

## 2. Final retained topology

12 Compose service definitions = **11 long-running services + one-shot `migrate`**:
`postgres`, `valkey`, `qdrant`, `embd`, `tei`, `ocr`, `laya`, `gateway` (Rust), `platform-workspace`, `provider-runtime`, `frontend`, `migrate`.

Verified final stack: all 11 long-running containers healthy; `migrate` exited 0 at head `p4a_async_runtime`; legacy container absent; host port 8103 closed.

## 3. Decisions per component

| Component | Decision | Justification / evidence |
|---|---|---|
| `gateway-python-legacy` | **REMOVE** | No service depended on it; browser only used it through `NEXT_PUBLIC_GATEWAY_URL` default `:8103` for four calls (attachments/content/chat keys/models), all migrated to platform `apiBase()` `:8000` where the same routers were already mounted. Stale-generation sweep moved to platform-workspace (the process serving frontend streaming). `backend/apps/gateway_app/` deleted; compose block/port/alias removed; tests updated. |
| `gateway` (Rust) | **KEEP** | Authoritative public LLM chat ingress (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/api/v1/gateway/chat`), API-key auth/limits/idempotency/guardrails/streaming/accounting orchestration. Stateless edge; no DB dependency; deps reduced to `valkey`, `platform-workspace`, `provider-runtime` healthy. |
| `platform-workspace` | **KEEP + CONSOLIDATE** | Single platform/application API owner; absorbed legacy sweep and sole owner of public media edge, in-app session streaming/attachments/pickers (existing routers now permanent platform ownership), all internal seams, durable worker passes, schedulers, KB/agents/evals/memory/guardrails. |
| `provider-runtime` | **KEEP** | Canonical upstream provider execution boundary for all 10 endpoints + probe, startup startup_ready dependency of Rust gateway; no DB/qdrant/embd/ocr/laya deps or `ml` network after cleanup; Valkey-only lifespan. |
| `postgres` | **KEEP** | System of record (100+ tables incl canonical `usage_ledger`, `budget_holds`, outbox, mappings). |
| `valkey` | **KEEP** | Operational shared state (sessions, rate windows, idempotency, credential refs, cache/tombstones, locks, derived caches); no money authority. |
| `qdrant` | **KEEP** | Dedicated vector store for KB/memory collections; no gRPC/embedded alternative in repo. |
| `embd` | **KEEP** | Model lifecycle/catalog/download/admin, ST text runtime, multimodal runtime, TEI routing, prefixes/normalization; heavy torch model boundary. |
| `tei` | **KEEP (CONDITIONAL role)** | Distinct optimized inference server for the pinned BERT-compatible snapshot shared read-only from `embd_model_cache`; consumed by `embd` (`auto` routes compatible text models to TEI with ST fallback). Not a duplicate of embd orchestration; retains operational boundary. |
| `ocr` | **KEEP** | PaddleOCR PP-OCRv5 sidecar with independent Paddle/model resources and operator capability gate; used by KB ingest/evals. |
| `laya` | **KEEP** | Independent guardrail model server; `/ready` fixed to 503 when unloaded so Compose healthcheck is truthful; optional guardrail evaluator. |
| `frontend` | **KEEP** | Next.js UI; compose dev service now healthchecked via `127.0.0.1` (IPv4) and healthy; browser uses only platform `:8000`. |
| `migrate` | **KEEP (one-shot)** | Correct schema-first bootstrap; stays one-shot, not a worker. |
| `landing/` | **KEEP outside Compose** | Static GitHub Pages export, no backend/API calls; not a deployable service. |
| In-process workers | **CONSOLIDATE** | Single platform durable worker thread (`services/jobs/worker.py`) owns agent-runs, eval-runs, kb-ingest, kb-embedding-migrations, memory-embeddings passes; APScheduler per-job lock maintenance jobs; prompt-log queue and outbox relay removed. No new broker/worker service added. |
| `x-observability` Compose anchor | **REMOVE** | Inert, referenced by no service. |
| Network aliases `gateway-py`, `runtime-py`, `platform-py` | **REMOVE** | No code/env/script consumer; stale docs updated. |
| Unused volumes/mounts | **PRESERVE DATA; CLEAN CONFIG** | 8 named volumes retained; no data deleted. `./docs:/docs:ro` retained on migrate/platform because container test contract reads `/docs/migration/contracts`; documented. |
| `gateway-python-legacy` host env/port (`GATEWAY_FALLBACK_PORT=8103`, `NEXT_PUBLIC_GATEWAY_URL`) | **REMOVE** | No remaining production consumer; `.env.example`, compose, frontend Dockerfile/README, scripts, docs updated; active `.env` untouched (local key retained harmlessly). |
| `SPEND_SNAPSHOT_URL` legacy setting | **KEEP AS LEGACY CONFIG** | Rust config accepts/validates for backward compatibility; canonical `/internal/v1/accounting/snapshot` is authoritative; documented. |
| Public media routes on platform (`api/public_gateway`) | **KEEP (justified split)** | Rust returns 422 for media; product capability requires `/v1/images/*`, `/v1/videos/generations`. Platform-workspace is the authoritative media edge sharing provider-runtime execution and canonical accounting; dual-edge policy-drift risk documented as limitation. |

## 4. Dependencies, env, and dead configuration removed

- Compose: removed legacy service/port/alias/comments; removed `x-observability`; removed unused aliases; provider-runtime dropped `postgres`, `migrate`, `qdrant`, `embd`, `ocr` `depends_on` and `ml` network (now only `valkey` healthy); gateway dropped direct `postgres`/`migrate` deps (now `valkey` + `platform-workspace` + `provider-runtime`); platform pins `PROVIDER_RUNTIME_BASE_URL` and explicitly blanks `PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL`/`PLATFORM_WORKSPACE_BASE_URL` to prevent env_file self-HTTP deadlock; platform adds provider-runtime dependency and laya ordering-only; frontend healthcheck `127.0.0.1`.
- Settings/env: removed blanket internal-auth env widening (`INTERNAL_ALLOWED_SERVICES`/`PROVIDER_RUNTIME_ALLOWED_IDENTITIES` ignored); removed `GATEWAY_FALLBACK_PORT`, `NEXT_PUBLIC_GATEWAY_URL` from `.env.example`; added explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED` default false gate; validated `embedding_provider`/`ocr_provider` internal-only; added `TRUSTED_PROXIES` explicit proxy semantics in Rust docs/config.
- Code/config removed: `backend/apps/gateway_app/`, `api/providers/internal.py` (provider-entry route), deleted routes GET `/internal/v1/key-context`, GET `/internal/v1/model-entry`, GET `/internal/v1/pricing-snapshot`, POST `/internal/v1/summarize`, unused `platform.authenticate_key` HTTP branch; removed dead `api/public_gateway` chat schemas/helpers, gateway-only middleware constants, prompt-log queue module, outbox relay stream module, `messages` ledger target, `eval-worker` scheduler job, legacy money authority helpers in Rust/Python limits, fake `NO_EXECUTOR` default, `DEFAULT_TOOL_CALL=None` production gap.
- Scripts retargeted: `scripts/bench/bench_edges.sh` and `scripts/differential/diff_edges.sh` use platform `:8000` instead of removed legacy `:8103`.
- No service was removed solely to reduce count; no capability was dropped (media/attachments/pickers/streaming migrated; tests/live validation confirm).

## 5. Evidence of no remaining consumers for removals

- Repo-wide grep for `gateway-python-legacy`, `gateway_app`, `:8103`, `gateway-py`, `NEXT_PUBLIC_GATEWAY_URL`, `provider-entry`, `pricing-snapshot`, `summarize`, `tollma:events`, `services.outbox.relay`, `services.prompt_logging.queue` after changes: remaining occurrences are compatibility docs/historical notes or test-pinned contract READMEs; production code paths absent (tests assert absence/404/405/422).
- Stack verification: only `tollms-gateway` container; host `8103` connection refused; all retained services healthy; migrations applied; all health/readiness endpoints verified; in-container dependency connectivity verified.
- Test evidence: backend full suite 3047 passed/150 skipped/0 failed; Rust 284 passed; frontend 747 vitest passed; Playwright E2E full run results (see FINAL_VALIDATION_REPORT).
