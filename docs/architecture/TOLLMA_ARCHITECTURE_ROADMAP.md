# ToLLma Architecture Roadmap (BUILD-B)

- Status: **PLAN ONLY — no code changes now.** Each phase is a work order for a
  future BUILD, gated on its exit criteria. Consistent with
  `docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (current) and
  `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md` (target). No edits to either
  from here.
- Conventions: `deps` = must be done first · `effort` = S (<1d) / M (1–3d) / L (>3d) ·
  `arch-change` = whether the phase changes architecture (most do NOT — they cut
  over, gate, or document).
- Rule carried over: no new service without a demonstrated gap. No phase below
  introduces one.

```mermaid
flowchart TB
    P0["P0 contract freeze [S]<br/>24 schemas + fixtures green"]
    P1["P1 pooling + SSE/headers hygiene [S]<br/>pooled client, 50s SLO, caps"]
    P2["P2 credential broker redeem path [M]<br/>mint/redeem/resolve live, zero-engine ready"]
    P3["P3 ledger-append cutover [M]<br/>S1 writes via API only"]
    P4["P4 outbox consumer contract [S]<br/>dedupe key published, no broker"]
    P5["P5 Rust parity gates [L]<br/>x-api-key, /v1/me+models, stream surface, media, video path"]
    P6["P6 edge cutover + rollback rehearsal [M]<br/>gateway-rs prod, gateway-py standby"]
    P7["P7 gateway-mount removal + schema-per-service prep [L]<br/>additive only, no destructive DDL"]
    P0 --> P1 --> P2 --> P3 --> P4 --> P5 --> P6 --> P7
    P6 -.->|"fail → rollback to gateway-py<br/>drain ≤60s TTL"| GPY["gateway-py standby"]
```

## Phases

### P0 — Contract freeze + harness (effort S · arch-change NO)

- Lock the 24 frozen schemas + fixtures; harness green (10/10 schema, live-model
  PASS per `API_CONTRACTS.md §2`). Record the two unschematized endpoints
  (`provider-entry`, `summarize`) as known gaps — schematize or explicitly waive.
  Covers the TARGET §5 money-as-string wire (`spent_usd` string-only; Valkey
  micro-USD integers; `null` = unknown, never zero).
- Deps: none. Exit: `git diff` on `docs/migration/contracts/` is intentionally
  empty; fixture count assertions pass.

### P1 — Transport hygiene: pooling + SSE/headers (effort S · arch-change NO)

- Single pooled `httpx.AsyncClient` per loop (50s unary SLO, keep-alive under
  uvicorn 5s); confirm `X-Request-ID` / `X-Deadline-Ms` / `X-Service-Name+Version`
  on every `/internal/v1/*` caller; confirm 256 KiB SSE frame cap + terminal-usage
  drain in both gateways.
- Deps: P0. Exit: no per-call client construction; header audit green.

### P2 — Credential broker redeem path (effort M · arch-change YES — wiring only)

- `credential-mint` (gateway-only N-01) → `redeem`/`resolve` (runtime-only N-01)
  live; 60s single-use `credential_ref`; provider-runtime same-process borrow
  deleted at the end of this phase → **zero-engine** verified (no DB connections
  from runtime). `LocalCredentialProvider` becomes test seam only.
  Owns review DATA-02 (effort M, aligned: broker redeem + N-01 gates +
  zero-engine verification span 1–3d).
- Deps: P0–P1. Exit: runtime opens no PG connection under cutover env;
  unauthorized-caller (N-01) tests green.

### P3 — Ledger-append cutover (effort M · arch-change YES — ownership)

- Every S1 write (`api_request_logs`, `request_logs`+`messages`, prompt-log
  enqueue) moves behind `ledger-append` / `prompt-log-append`; owner-XOR holds
  (S3 owns `api_request_logs`, S4 owns `request_logs`+`messages`); `request_id`
  dedupe on double-append.
- Deps: P2. Exit: S1 opens no PG to owner tables under cutover env; ledger
  totals reconcile before/after.

### P4 — Outbox consumer contract, no broker (effort S · arch-change NO)

- Publish the at-least-once contract: `outbox_events → XADD tollma:events
  (MAXLEN ~100k)`; consumers dedupe on `(request_id, event_id)`. Add the first
  real consumer ONLY here if one is demonstrated; otherwise record "no second
  consumer — no broker" and close the phase.
- Deps: P3. Exit: contract doc + (consumer or explicit no-broker decision).

### P5 — Rust parity gates (effort L · arch-change NO — parity, not new surface)

1. `x-api-key` acceptance; 2. `GET /v1/me`, `GET /v1/models`; 3. in-app stream
   surface (`POST stream`, `GET stream/{id}` reattach, cancel, status, by-client,
   pickers, attachments); 4. media bytes (base64 payloads) or explicit wont-fix;
   5. canonical video path (`/v1/videos` vs `/v1/videos/generations` — ADR picks
   one); 6. in-app chat body parity (UUID `provider_id`/`model_id`, not
   `model`/`message` strings); 7. guardrail local resolution (`policies()`
   non-empty) or documented remote-only; 8. org cap + owner-scope parity (incl. TARGET §5 conversation org-scope 422/404 caller rule);
   9. claim-before-reserve ordering; 10. priced (non-zero cache) costing parity.
- Deps: P2–P4 (seams must be live to test against). Exit: parity matrix all-green
  or waived by ADR; six cutover gates addressed (failure-injection at cutover
  topology, rollback rehearsal, readiness-gate definition, checklist execution,
  load/latency harness, relay/redeem/Rust packaging).

### P6 — Edge cutover + rollback rehearsal (effort M · arch-change YES — traffic)

- Flip prod traffic to gateway-rs (readiness gate: platform + provider healthy;
  25s drain under 30s grace); gateway-py stays hot as the instant rollback
  (unset base URLs, Valkey refs drain ≤60s TTL). mTLS + `X-Service-Version`
  enforcement land here. KEK rotation runbook lands here (no prod rotation
  without owner authorization).
- Deps: P5 (all gates green). Exit: traffic serves from Rust; rollback rehearsed
  and timed; monolith profile untouched (rollback-of-rollback).

### P7 — Gateway-mount removal + schema-per-service prep (effort L · arch-change YES)

- Remove gateway-OWNED mounts from `platform-workspace` (post-cutover only);
  additive schema setup (`gateway`/`platform`/`workspace` schemas, per-service
  Alembic envs, no data moves); dual-write → backfill/validate → cut reads →
  cut writes → drop-after-window. No destructive DDL in this phase.
- Deps: P6 stable. Exit: platform boots without gateway mounts; additive schemas
  exist; single Alembic head still green; S3/S4 physical split explicitly NOT
  taken (no trigger demonstrated).

## Deferred findings (recorded, no phase, no code change)

Owns the review register items with no P-phase: they stay documented, not
scheduled, until their trigger is demonstrated.

- **REL-01 breaker distribution (review register) — deferred.** Single-process
  advisory state rebuilds from traffic (`breaker.py:3-6`,
  `rust/gateway/src/breaker.rs:115-137`); Valkey-backing only on demonstrated
  multi-replica need. Until then single-replica is the documented limit.
- **OBS-01 metrics/OTEL (review register) — deferred.** Planned `/metrics` +
  OTEL exporter behind the existing anchor (`docker-compose.yml` `otel-off`,
  `METRICS_TRACING_PLAN.md:15-16`); logs + Valkey counters suffice dev-grade.
- **COMM-01 opt-in retry (review register) — deferred.** Tensions the documented
  no-retry transport design (`transport.py:15-17`); bounded retry already lives
  one layer up (`breaker.py:137-152` `run_with_retry`, never after streaming
  starts). Revisit only on measured transient-5xx pain on unary idempotent
  routes.

## Explicit non-goals (recorded, not deferred silently)

- No K8s / mesh / NATS / Kafka / Triton / pgvector — each needs an
  evidence-backed gap; none exists.
- No S3/S4 physical split — trigger (deploy cadence / team size) not met.
- No RLS — app-level enforcement stays.
- No prod topology claims and no compose edits in this roadmap.
