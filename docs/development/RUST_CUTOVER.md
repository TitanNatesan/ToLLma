# Rust cutover — gateway service identity (ENV-02)

## SERVICE_JWT_SECRET

Rust-gateway-only, cutover-only. Distinct trust domain from Python
`JWT_SECRET` (user sessions, `.env.example:116`); never reuse one for the other.

- Fail-closed boot: `rust/gateway/src/main.rs:155-158` reads `SERVICE_JWT_SECRET`
  and bails before binding when empty/missing. No default, no fallback.
- Mint: `rust/gateway/src/service_auth.rs:14` mints HS256, 60s TTL
  (`service_auth.rs:19`); peers verify with the same secret and reject
  unknown/expired callers.
- Example placeholder only (never a real secret): `SERVICE_JWT_SECRET=` with
  generate hint lives in `.env.example` (commented until cutover).

## Compose wiring — Rust edge live, Python fallback (shadow retired)

`gateway` (Rust) is the live edge on `:8101` and `gateway-python-legacy`
is the fallback on `:8103`. Both start on a bare `up -d` (no profiles);
the historical `rust-gateway` profile-gated shadow no longer exists:

```
docker compose up -d gateway gateway-python-legacy
```

- Host port: loopback only, `127.0.0.1:${GATEWAY_PORT:-8101}:8000`
  (`GATEWAY_PORT=8101` documented in `.env.example`). It does not collide
  with the `gateway-python-legacy` fallback
  (`127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}:8000`),
  `provider-runtime` (8102) or `platform-workspace` (8000).
- Boot requirements: `SERVICE_JWT_SECRET` (fail-closed, above) plus
  `INTERNAL_SERVICE_TOKEN`, `PLATFORM_BASE_URL`, `WORKSPACE_BASE_URL`,
  `PROVIDER_RUNTIME_BASE_URL`, `VALKEY_URL` (or `VALKEY_HOST`/`VALKEY_PORT`)
  and optional `SPEND_SNAPSHOT_URL`. Without `SERVICE_JWT_SECRET` the
  container exits 1 with the fail-closed message and restarts.
- Rust is the live edge; `gateway-python-legacy` remains as the fallback
  for burn-in/rollback.
- When authorized, `SERVICE_JWT_SECRET` should be scoped to the Rust gateway
  service only; Python services never need it. Today the shared
  `env_file: .env` model delivers it broadly to every compose service, like
  all other vars (per-service scoping deferred, ENV-08).

