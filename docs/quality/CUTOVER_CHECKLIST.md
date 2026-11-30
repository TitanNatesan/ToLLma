# Traffic Cutover Authorization Bundle (T-04) — PREPARED, NOT EXECUTED

Cutover is **not authorized**. This file records what exists and what must still be proven before anyone switches traffic to the Rust gateway.

## Parity evidence that exists today

| Area | Evidence | Verdict |
|---|---|---|
| Contract fixtures (10/10) | `docs/migration/contracts/fixtures/*.valid.json + *.edge.json` + 15 schemas | Green |
| Rust differential vectors | `rust/gateway/tests/differential.rs` (fixtures + guardrails + fingerprint + SSE), `costing_oracle.rs` (24 vectors), `vectors/{costing,micros,fingerprint,guardrails}.json` | Green (`cargo test` 93) |
| Rust SSE byte-identity | `sse_bytes.rs` + `sse_formats.rs` + `vectors/sse_{frames,formats}.json` | Green |
| Rust ingress/auth/policy/idem/SSE/guardrail/broker | `rust/gateway/tests/api.rs` | Green |
| Python billing parity | `backend/tests/test_pricing_parity.py` (single `finalize`, golden fixtures, identical-input-identical-output) | Green |
| Python fail-closed ledger | `backend/tests/test_failover_polarity.py` (6 injection scenarios) | Green |
| Python token heuristics | `backend/tests/test_estimate_tokens_vectors.py` (32 vectors, codepoint semantics documented) | Green |
| Python analytics byte-identity | `backend/tests/test_analytics_parity.py` (24 goldens, 4 families) | Green |
| Python↔Rust spend | VERIFIED equal via micros-ceiling + costing-oracle cross-check (`test_pricing_parity.py:62,73`) | Green |
| Internal contract routes | `backend/tests/s1_verify_contracts/` + `runtime_contract/` (invoke/probe/broker/redeem, spend/budget roundtrips) | Green |
| Sidecar failover | `backend/tests/s1_verify_sidecars/test_failover_matrix.py` + `test_bridge_polarity` | Green |
| Idempotency/outbox/ledger-once | `test_reliability_p2b.py`, `test_cross_reasoning_provider.py`, `test_outbox.py`, `test_audit_promptlog.py`, `test_streaming_usage.py` | Green |

## Gates still required before any cutover vote

1. **Failure-injection suite at cutover topology** — run the failover + reliability + idempotency suites against the Rust edge (not just Python), with provider fakes. Owner: tester. Evidence: exit codes + counts.
2. **Rollback verification + rehearsal** — rollback = revert `main.py:56` default to `LocalCredentialProvider`, unset base URLs, Valkey refs drain in ≤60s TTL. Must be rehearsed in an isolated env with timing evidence. Owner: general (compose) + backend. Status: procedure documented in `docs/development/CREDENTIAL_ROTATION.md` pattern; rehearsal NOT performed.
3. **Readiness gate definition + signed evidence** — no readiness gate exists (`grep readiness gate` → only tracker hits). Must define: probe set, pass thresholds, who signs. Owner: orchestrator + infra. Status: MISSING.
4. **Cutover checklist doc execution** — this file is the checklist; execution requires items 1–3 + 5 green + owner sign-off. Status: NOT EXECUTED.
5. **Load/latency harness** — no Rust-vs-Python load/latency comparison exists (`PERFORMANCE_COMPARISON_REPORT.md:28,31` requires it). Owner: tester + rust. Status: MISSING.
6. **Relay + HTTP redeem deployment** — relay undeployed (`SECURITY_COMPARISON_REPORT.md:28`); HTTP redeem staged same-process-only; Rust not containerized/deployed (`ORG_VS_RUST_DEV_COMPARISON.md:55-56`); images/video 422 + `policies()=vec![]` staged gaps. Owner: backend + general. Status: STAGED, not deployed.

## Explicit non-authorizations (unchanged)

- No production traffic switch. No Rust container deploy. No broker default flip (`LocalCredentialProvider` stays default). No prod KEK rotation. No live-provider traffic.

## Decision log

- DUP-02 fail-closed policy: owner-approved (fail-closed on snapshot/ledger outage). Rust already fail-closed; Python enforced to match. Evidence: `test_failover_polarity.py` 6/6.
- A-01 broker removal: deferred to cutover (proven in harness, 10/10; removal needs C-02 + cutover auth).
- DUP-01 monolith + A-02 mounts + A-06 gaps + INF-01 rollback: all gated on the same cutover authorization.
