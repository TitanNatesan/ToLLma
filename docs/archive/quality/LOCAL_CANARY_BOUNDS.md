# Local Canary Simulation Bounds (W4-03)

Config/docs ONLY. No infra change, no traffic shifting. No production exists.

**Explicit statement: NO canary simulation has been performed. Nothing in this
file describes a run, a result, or a measured outcome. It bounds what a future
local-only mechanism could look like so nobody mistakes it for a production
canary.**

## 1. What a local canary mechanism COULD be (described, NOT implemented)

A local-only harness for exercising canary-shaped logic against loopback
services with zero production exposure:

- **Test identities + isolated data:** synthetic users/tenants (e.g.
  `canary-*` IDs) writing to a scratch schema or prefixed keys, never to real
  user rows. Cleanup scoped to those identities only.
- **Weighted local traffic splitter (future use, NOT built):** a loopback-only
  splitter (e.g. env-gated percentage or header-pinned `X-Canary: 1`) that
  routes a fraction of *synthetic local requests* between the current local
  entrypoint and a loopback comparison service for comparison (latency, error
  parity, response diff). It would live behind an explicit opt-in flag, default
  OFF, and would only ever address `127.0.0.1` ports.
- **What it would prove at most:** config-shape correctness of the splitter
  itself (weights sum to 1, pinning works, shadow errors don't leak to the
  caller). It proves nothing about production behavior.

No splitter, weight table, router rule, or header pin exists today. Adding one
is a future design decision, not an inference from this document.

## 2. Why this must NOT be mistaken for a production canary

- **No production target exists.** There is no prod traffic, no prod deploy,
  no prod DNS, no prod load balancer to shift weight on.
- **Loopback-only by construction.** All host ports are `127.0.0.1`-bound
  (compose IN-11 header); both gateway edges publish loopback-only
  (`127.0.0.1:${GATEWAY_PORT:-8101}` live, `127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}`
  fallback) and can never take public traffic.
- **No load profile.** Local synthetic requests carry no concurrency, latency,
  or failure distribution representative of real users. Any "pass rate" measured
  locally is a harness artifact, not a release signal.
- **No secrets rotation / no prod credentials.** Local `.env` holds dev-grade
  secrets (`local-dev-*`); a production canary would require owner-managed
  secrets, rotation, and audit — none of which exist here.
- **No rollback path to exercise.** With no prod release, there is nothing to
  roll back; a local "rollback" is `docker compose stop`, not a release
  operation.

Calling any local run a "canary" without these qualifiers is a category error.

## 3. Current routing facts (verified 2026-12-13 against `docker-compose.yml`, `.env.example`, `frontend/src/services/api.ts`)

- **Frontend wires to `:8000` for generation + `:8103` for stateless edge calls.** `frontend/src/services/api.ts` `apiBase()` defaults to `http://localhost:8000` (`NEXT_PUBLIC_API_URL` fallback); compose frontend pairs via `BACKEND_URL: http://backend:8000` (INF-02). Stateless-only gateway calls (attachments, key/model pickers) use `gatewayBase()` defaulting to `http://localhost:8103` (`NEXT_PUBLIC_GATEWAY_URL`, R-5 carve-out — generation streaming stays on `:8000`; see `api.ts:62-73`).
- **Compose edges (bare `up -d` starts both; no profiles):**
  - `gateway` (Rust) — LIVE edge on host `:8101` (`GATEWAY_PORT`, loopback-only `127.0.0.1:${GATEWAY_PORT:-8101}:8000`).
  - `gateway-python-legacy` — FALLBACK edge on host `:8103` (`GATEWAY_FALLBACK_PORT`, loopback-only `127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}:8000`).
  - The historical `gateway-rs` service name, Rust-prefixed port var, and `rust-gateway` profile no longer exist (retired with the shadow concept; see `docs/development/RUST_CUTOVER.md:16-24`, `.env.example:57-65`).
  - Day-to-day stack entrypoint is `platform-workspace` on host `:8000`; `provider-runtime` on `:8102`.
  - `backend` + compose `frontend`: `profiles: ["monolith"]` — day-to-day UI is host `next dev :3000`; bare `up -d` skips the monolith pair.
- **Port map (all loopback-bound):** `:3000` UI · `:8000` platform-workspace (double-claimed with monolith `backend` by design — stop one before starting the other) · `:8101` gateway (Rust live) · `:8102` provider-runtime · `:8103` gateway-python-legacy fallback · `:8001` laya · `:5432` postgres · `:6379` valkey.
  Internal-only: qdrant `:6333`, embd `:8002`, tei `:80`, ocr `:8003`.

## 4. Preconditions for any future REAL canary

None met. All required before the word "canary" may describe a release
operation:

1. **A production target** — deployed environment, prod traffic, and a traffic
   control point (LB / gateway weight) that local compose does not have.
2. **Owner authorization** — explicit production-cutover approval (compose
   header: "production cutover NOT AUTHORIZED").
3. **Gates 1–6 closed** — whatever release/quality gates own those numbers in
   this program must be green and evidenced; a canary never substitutes for
   them.
4. **Monitoring + rollback** — prod metrics, alerting, error-budget policy, and
   a tested automatic/manual rollback path with an owner on call.
5. **Secrets and data isolation** — prod secret management with rotation, and a
   canary cohort definition that cannot touch real user data.

Until then: local-only experiments stay loopback-only, profile-gated, synthetic
identities only — and are called *local shadow checks*, never canaries.
