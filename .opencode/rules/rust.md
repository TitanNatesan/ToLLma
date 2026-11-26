# Rust Gateway Rules (`rust/s1-gateway`)

Ports, not clients: the Rust gateway re-implements infrastructure behavior
(ingress, rate limiting, costing, deterministic guardrails, streaming,
idempotency) against versioned contracts. It never re-implements provider
adapters, AI evaluators, or workspace logic.

---

## Ownership

- `rust/**` is owned by the `rust` agent. `backend/**` and `frontend/**`
  are read-only references (Python is the behavior oracle).
- Never edit Python, migrations, or compose files to make Rust pass —
  file a REQUEST with file:line instead.

## Invariants (CI-verifiable)

- `cargo test --locked --offline` passes (currently 85 tests; do not gate
  on exact count — gate on zero failures).
- `cargo clippy --all-targets` reports zero warnings.
- `cargo fmt --check` is clean.
- `Cargo.lock` is committed; dependencies stay pinned (`=`).
- No `unsafe` blocks on request paths.
- No `unwrap`/`expect` on request paths.
- `rust_decimal` (never `f64`) for money math.
- Python behavioral parity is proven by differential vectors in
  `rust/s1-gateway/tests/vectors/`, not by assertion.

## Contracts

- Wire shapes come from `docs/migration/contracts/*.schema.json`.
  If Rust and Python disagree, Python is the oracle unless an approved
  ADR records the delta.
