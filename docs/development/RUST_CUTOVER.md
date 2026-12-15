# Rust Gateway Identity and Cutover Notes

## Service identity secret

- `SERVICE_JWT_SECRET` is the Rust gateway's source for short-lived HS256 service-identity JWTs (`rust/gateway/src/service_auth.rs`; 60s TTL, cached ≤30s) and is distinct from Python user-session `JWT_SECRET`. Never reuse one for the other.
- The Rust gateway refuses to boot without `SERVICE_JWT_SECRET` (fail-closed; checked in `rust/gateway/src/main.rs`). In `ENVIRONMENT=prod*`, placeholder/blank `SERVICE_JWT_SECRET` and `INTERNAL_SERVICE_TOKEN` also refuse boot.
- Unknown `ENVIRONMENT` values refuse boot in every mode. Malformed `INTERNAL_SERVICE_TOKEN` (not 32-byte hex when set) refuses boot in every mode; blank off-prod is allowed but internal calls fail with per-request 503.
- Generate with `python3 -c "import secrets; print(secrets.token_hex(32))"`; keep in gitignored `.env` (never commit). Compose shares `.env` broadly pending per-service scoping; when productionizing, scope `SERVICE_JWT_SECRET` to the Rust gateway only.

## Compose wiring (current)

- `gateway` (Rust) is the live local edge on `127.0.0.1:${GATEWAY_PORT:-8101}`; `gateway-python-legacy` is the fallback on `127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}`. Both start on bare `docker compose up -d` (no profiles; historical `rust-gateway` profile/shadow retired). Host ports do not collide with `platform-workspace` (`:8000`), `provider-runtime` (`:8102`), `laya` (`:8001`), or data stores.
- Boot requirements: `SERVICE_JWT_SECRET`; `INTERNAL_SERVICE_TOKEN` (recommended/required when internal URLs configured); `PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` (`http://platform-workspace:8000`), `PROVIDER_RUNTIME_BASE_URL` (`http://provider-runtime:8000`), Valkey coordinates (`VALKEY_HOST`/`VALKEY_PORT` or `VALKEY_URL`), optional `SPEND_SNAPSHOT_URL` (compose pins `http://platform-workspace:8000/internal/v1/spend-snapshot`; unset activates Valkey fallback, malformed fails spend gate 503).
- Startup readiness gate probes required downstreams before binding; `/health/ready` exposes steady-state reachability. Graceful shutdown drains in-flight work ≤25s (compose stop grace 30s).
- Edge route ownership: Rust serves chat-first `/v1/*` (chat/responses/messages/models/me), health, non-stream `/api/v1/gateway/chat`; media routes return 422 by design; in-app streaming/cancel/reattach/attachments remain Python-only; `POST /v1/agents/{id}/invoke` is platform-origin only. See [`../architecture/06-ai-gateway-architecture.md`](../architecture/06-ai-gateway-architecture.md) and [`../design/api/public-api-contracts.md`](../design/api/public-api-contracts.md).

## Related

[`../architecture/06-ai-gateway-architecture.md`](../architecture/06-ai-gateway-architecture.md), [`../design/api/public-api-contracts.md`](../design/api/public-api-contracts.md), [`../operations/configuration.md`](../operations/configuration.md), [`../operations/docker-and-services.md`](../operations/docker-and-services.md).
