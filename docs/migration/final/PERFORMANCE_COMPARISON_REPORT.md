# Performance Comparison Report — FINAL-02

Scope: measured numbers only. **No load/throughput benchmarking was run** (no live providers, no staging traffic); the Rust perf claim is marked **UNPROVEN** below. Do not cite this report for throughput, latency, or capacity claims.

## Measured numbers (from repo evidence, not re-run here)

| Metric | org (baseline) | rust-dev (final) | Source |
|---|---|---|---|
| Backend suite | 2074 passed / 2 env-failed / 68 skipped, **707s** wall | 2129 passed / 5 explained-failed / 68 skipped | `baseline/BASELINE_REPORT.md`; `stage-1/PYTHON_MICROSERVICE_COMPLETION_REPORT.md` |
| Suite delta | — | +58 tests (all new, all passing), +55 net passes; per-test time effectively flat | 2202 vs 2144 collected |
| Security suites | included in baseline | **183/183** | completion report |
| Contract/boundary/outbox | n/a (new) | **59/59** + fixtures 10/10 + failure injection green | completion report |
| Rust unit/integration | n/a (new) | **85/85** green, `cargo clippy` + `cargo fmt --check` clean, `Cargo.lock` pinned | commits `477cef6`, `0305187` |
| Public path counts | monolith 45 routers | monolith 45 (unchanged) + gateway_app 19 + platform_app 347 (incl. 11 internal), OpenAPI parity verified | S1-07 verification |
| Migration heads | `325e07fea96b`, `alembic check` green | `1cc5e1d21232`, `alembic check` green | baseline + completion reports |
| Binary boot | n/a | Rust binary refuses to start without `SERVICE_JWT_SECRET` (fail-closed, verified in review) | `main.rs` |

## Added-runtime-cost inventory (bounded, not benchmarked)

- Same-process seam calls: one extra function indirection per gateway request (client → fallback). No added I/O on the hot path (same DB session, same Valkey).
- Outbox: one extra indexed INSERT per ledger-append/hold-transition inside the existing transaction + partial-unique index maintenance. Relay is undeployed → zero relay cost today; unpublished rows accumulate (bounded by traffic; cutover item).
- Credential broker: one Valkey SET+GET per S2 invoke (60s TTL, single-use DELETE). Same-Valkey, no new connection pool.
- New indexes: 3 on `outbox_events` (partial-unique, unpublished scan, aggregate). No new indexes on existing tables.
- Compose additions are unstarted services → zero current cost.

## Explicitly NOT measured (UNPROVEN)

- Rust-vs-Python latency/throughput for the S1 edge (no live providers, no load harness, traffic cutover not executed).
- Valkey/DB saturation under the extra outbox/broker writes.
- SSE streaming throughput or memory profile of the Rust binary under sustained load.
- Any claim of the form "Rust is N× faster" — **UNPROVEN by design at this stage**; required before cutover (FINAL-01 load runs).

## Verdict

Correctness and suite-scale parity are measured and green; per-test cost is flat; added runtime writes are bounded single-row/Valkey ops. All performance *improvement* claims remain UNPROVEN — load benchmarking against live providers is a FINAL-01 prerequisite, not a FINAL-02 finding.
