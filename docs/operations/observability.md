# Observability (Operator Guide)

ToLLma exposes application logs, health endpoints, ledger/prompt-log/trace tables, Valkey counters, and the admin health stream. There is **no OTLP collector, metrics scrape endpoint, log aggregation stack, dashboard, or paging** in the repository; only per-service JSON logs (`json-file` driver 10m × 3) and the database/Valkey signals below are available. The compose `x-observability` anchor was removed.

## Health and readiness

| Service | Liveness | Readiness / detail |
|---|---|---|
| `platform-workspace` | `GET /health` always 200; `GET /health/live` alias | `GET /health/ready` 200 only if Postgres reachable and live alembic head matches expected heads (`p4a_async_runtime`); 503 otherwise (503 body includes database/migration info). `GET /health/cache` always 200 with healthy/degraded, hit rate, keys, server info |
| `gateway` (Rust) | `GET /health`, `/health/live` always 200 | `GET /health/ready` 503 unless Valkey (when cache enabled) + invoke (provider-runtime)/broker/catalog (platform) probes reachable; `GET /health/cache` reports Valkey status (200) |
| `provider-runtime` | `GET /health/live` | `GET /health/ready` 200 with Valkey `reachable|bypass` (never 503 on Valkey) |
| `embd` | `GET /health` | `GET /ready` 503 until model loaded/validated |
| `ocr` | `GET /health` | `GET /ready` 503 until warmup + `OCR_CAPABILITY_CONFIRMED=true` |
| `laya` | `GET /health` (503 when unloaded) | `GET /ready` 200 loaded+warmed / 503 unloaded or failed (real readiness) |
| `postgres`/`valkey` | compose probes `pg_isready`/ping | — |
| `qdrant` | compose probe `/readyz` | no host port; check from app network |

Admin UI `/admin` + `GET /api/admin/health` and SSE `/api/admin/health/stream` show live platform health aggregates for platform admins.

## Logs

- Python services log to stdout (`LOG_LEVEL`); structured events from `services/observability/events.py` appear as JSON lines on logger `tollms.events` (event name + ids/codes/reasons; secret/PII fields scrubbed; failures degrade to warning).
- Rust gateway uses `tracing` JSON logs (`LOG_LEVEL`); secrets/URL userinfo scrubbed in Debug.
- Access logs include request id, method/path/status/duration; admin reads emit `admin.read` events; email logs mask addresses.
- View with `docker compose logs --since 15m <service>`; use `jq` on JSON lines where applicable. Do not log or share `.env`, credentials, tokens, or prompt content.

## Prompt logs, scores, traces, request ledgers

- **Prompt logging** is opt-in (default disabled; input/output capture defaults off). Configure in Settings → Logging for personal or org workspace (global vs keys mode, per-key overrides, retention days, effective summary). Capture precedence: workspace setting from key row → zero-retention veto (fail-closed suppress, `promptlog.zero_check_failed` counter) → global/keys match. Bodies encrypted at rest; metadata fields include trace/session/status/level/cost/token/finish/model params; exports metadata-only CSV/JSONL; content views audited.
- **Scores**: `/api/v1/scores` CRUD with same-day rewrite semantics; quality judgments attach to trace/prompt_log subjects.
- **Traces/spans**: `/api/v1/traces` and `/traces` inspector; span recorder accepts reference fields only and rejects forbidden content keys; 13 span kinds; traces correlate with prompt logs by trace id.
- **Request logs / accounting**: canonical PostgreSQL `usage_ledger` + durable `budget_holds` are the usage/cost authority; `/api/v1/request-logs` list/summary and admin/user analytics/org rollups/daily aggregates derive from `usage_ledger` (legacy `request_logs`/`api_request_logs` projections remain compatibility reads; public-gateway analytics source set is exactly `("public", "public_media", "public_chat")`). `outbox_events` is a durable same-transaction audit/idempotency table only (no consumer; daily 180-day retention hard-purge; no Valkey stream relay/`tollma:events`).
- **Valkey counters**: `tollma:metrics:<name>[:labels]` with 90d TTL (e.g. prompt-log dropped/zero-check counters, security/rate metrics). Inspect via `valkey-cli` from container: `docker compose exec valkey valkey-cli --scan --pattern 'tollma:metrics:*'`. Valkey is operational only (no money authority; no outbox stream).

## Admin and audit views

- Platform admin `/admin` sections (aggregate only): Overview/Usage/Costs/Tokens/Providers/Models/Users/Media/Cache/Errors/Health with range picker and live health SSE. Admin endpoints never expose conversation content/prompts/attachments/credentials; privacy boundary tested statically + runtime markers.
- Security audit: `GET /api/v1/security/audit` (platform admin; filters/cursor) reads `security_audit`; org audit logs read via `/api/v1/orgs/{id}/audit` with permission; `GET /api/v1/security/kek/status` reports KEK state; `POST /api/v1/security/sessions/revoke-all`.
- Observability configuration reference: prompt-log settings/retention precedence and permissions are implemented in `api/prompt_logging/` and `services/prompt_logging/resolution.py`; per-workspace privacy retention views live under `/api/v1/privacy`.

## Missing / plan-only observability

- No OTLP exporter/collector, Prometheus endpoint, Grafana dashboards, or alerting rules (see archived `docs/quality/METRICS_TRACING_PLAN.md` plan); `x-observability` anchor removed; fail-open telemetry design requirement applies if added later.
- No centralized log aggregation/rotation beyond Docker's `json-file` 10m × 3.
- No automated backups/restore drills or alert thresholds wired; single durable worker/scheduler state viewed via logs/DB (no worker metrics endpoint).
- Admin read audit is event log only (no dedicated table); span hierarchy for tool calls may be partial; cross-plane trace stitching absent (public request ids vs internal conversation trace convention).
- Live health SSE requires browser/HTTP client support and admin rights; not a replacement for external uptime monitoring.
