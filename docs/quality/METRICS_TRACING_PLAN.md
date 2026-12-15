# Metrics & Tracing Export Plan (IN-09)

> **Status: PLAN + fail-open wiring only. No collector, no new external
> services, nothing enabled.** The only telemetry sink today is per-service
> JSON logs (`json-file`, `max-size: 10m`, `max-file: 3`,
> `docker-compose.yml` logging blocks). This plan adds export without changing
> any runtime behavior until an operator explicitly opts in.

## 1. Current state (verified 2026-12-11)

| Signal | State | Evidence |
|---|---|---|
| App logs | stdout/stderr → `json-file` driver, capped 10m x3 per service | `docker-compose.yml` logging blocks |
| Rust gateway tracing | `tracing` + `tracing-subscriber` (`env-filter`, `json`), level from `LOG_LEVEL` | `rust/gateway/Cargo.toml:21-22`, `rust/gateway/src/config.rs:298-299`, `src/main.rs:24` |
| Python metrics endpoint | **none** (`/metrics`, prometheus, OTEL: zero hits in `backend/src`) | grep 2026-12-11 |
| OTEL exporter (Rust) | **none** (no opentelemetry crates in `Cargo.toml`/`Cargo.lock`) | grep 2026-12-11 |
| Collector / backend | **none** (no agent, gateway, Prometheus, Jaeger/Tempo in repo or compose) | `docker-compose.yml`; current operator guide [`../operations/observability.md`](../operations/observability.md), [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md) |
| Log aggregation / alerting | **none** (UNKNOWN / REQUIRED-FOR-PROD) | [`../operations/observability.md`](../operations/observability.md), [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md) |

## 2. Non-goals (explicit)

- No new external services in compose (no collector sidecar until a prod
  target exists; production cutover is NOT AUTHORIZED).
- No secret values in dashboards, docs, or env examples (names only).
- No behavior change until rebuild/recreate: everything below is inert.

## 3. Fail-open design (already wired)

- `docker-compose.yml: x-observability / otel-off` anchor defines the
  opt-in shape: `OTEL_SDK_DISABLED=true`, empty
  `OTEL_EXPORTER_OTLP_ENDPOINT`, empty `OTEL_SERVICE_NAME`. Nothing
  references it, so effective behavior is **log-only = today's behavior**.
- Backend health/readiness semantics are unchanged and stay the gating
  signal (`/health/ready` 503 contract, `PRODUCTION_DEPLOYMENT.md` §6).
- Any future exporter MUST fail open: unreachable endpoint ⇒ drop spans /
  log a warn, never refuse requests or block boot (same polarity as the
  existing Valkey fail-open paths).

## 4. Rollout (in order; each step independently shippable)

1. **Log-based metrics (no code):** document the JSON log fields each
   service already emits; add runbook `jq` recipes (error-rate, p50/p95
   from uvicorn access logs, queue depth via `XLEN tollma:events`).
2. **Optional OTLP endpoint (config only):** add commented
   `OTEL_EXPORTER_OTLP_ENDPOINT` / `OTEL_SERVICE_NAME` lines to the four
   Python deployables + `gateway-rs`, all unset by default; merge the
   `otel-off` anchor per service when enabling.
3. **Exporter libraries (code, later lane):** Python `opentelemetry-sdk`
   with OTLP-HTTP exporter guarded by "endpoint set" (unset ⇒ no-op);
   Rust `opentelemetry-otlp` behind the same guard. Both lanes must prove
   fail-open (collector-down test) before merge.
4. **Collector + dashboards (prod-gated):** only alongside a real prod
   target (TLS, secret store, off-host backups); out of scope here.

## 5. Per-service minimal env allowlist (IN-08 follow-up reference)

When the broad shared `env_file` is split, each service needs at most:

- `postgres`: `POSTGRES_DB/USER/PASSWORD` (**done**: env_file removed).
- `frontend`: `BACKEND_URL`, `NEXT_PUBLIC_API_URL/APP_NAME/APP_DESCRIPTION`
  (**done**: scoped `environment:`, no env_file).
- `migrate`: DB address/creds + `SECRET_KEY` (Settings load) + alembic path.
- `backend` / `gateway-python-legacy` / `provider-runtime` /
  `platform-workspace`: full Settings surface (~40 vars) + service URLs +
  `INTERNAL_SERVICE_TOKEN` (splitting needs a boot-matrix proof first).
- `gateway-rs`: `SERVICE_JWT_SECRET`, `BIND_ADDR`, upstream URLs,
  `VALKEY_*`, `LOG_LEVEL`, `ENVIRONMENT`.
- `embd`: `EMBD_*`, `HF_TOKEN`, `INTERNAL_EMBED_TOKEN`.
- `ocr`: `OCR_*`, `INTERNAL_OCR_TOKEN`, `OCR_API_KEY`.
- `laya`: `LAYA_*` only (**done**: already has no env_file).

## 6. Acceptance

- [ ] `docker compose config --quiet` exits 0 (no new interpolation).
- [ ] No service gains a hard dependency on an export endpoint.
- [ ] Collector-down ⇒ warn + continue (proven by test, step 3+).
- [ ] No secret material in any new config, doc, or dashboard.
