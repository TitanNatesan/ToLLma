# Rust cutover — gateway service identity (ENV-02)

## SERVICE_JWT_SECRET

Rust-gateway-only, cutover-only. Distinct trust domain from Python
`JWT_SECRET` (user sessions, `.env.example:116`); never reuse one for the other.

- Fail-closed boot: `rust/gateway/src/main.rs:25-30` reads `SERVICE_JWT_SECRET`
  and bails before binding when empty/missing. No default, no fallback.
- Mint: `rust/gateway/src/service_auth.rs:14` mints HS256, 60s TTL
  (`service_auth.rs:19`); peers verify with the same secret and reject
  unknown/expired callers.
- Example placeholder only (never a real secret): `SERVICE_JWT_SECRET=` with
  generate hint lives in `.env.example` (commented until cutover).

## Compose wiring — DEFERRED to cutover authorization

No Rust gateway service exists in `docker-compose.yml` today (shadow binary
only, not composed) and no traffic switch has occurred. Compose wiring is
explicitly deferred until cutover authorization. Future mapping when
authorized: `SERVICE_JWT_SECRET` goes only to the Rust gateway service
(single env entry, `.env` -> Rust gateway service); Python services never
receive it.
