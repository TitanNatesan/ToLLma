# Rust Test Report — S1 Gateway

`cargo test --locked --offline`: **85 passed / 0 failed** (46 lib + 4 bin + 21 api + 2 costing_oracle + 8 differential + 1 sse_bytes + 3 sse_formats), `cargo clippy --all-targets` 0 warnings, `cargo fmt --check` clean, `cargo audit` 1 allowed warning (chrono RUSTSEC-2026-0543, unmaintained, no fixed upgrade).

Coverage by area: config/ctx/error/breaker/idempotency/limits/costing/guardrails/providers/s2/service_auth/ip (lib); health/report-gate/chat pipeline/SSE shape/auth order/409+fingerprint/422 passthrough/guardrail-403/post-audit/broker/refund/formats (api); 24-vector costing + micros (oracle); fixtures + fingerprint + guardrail vectors (differential); Python-recorded SSE bytes + 3 formats (sse).

Live legs (S2-02 re-test): ReqwestS2 success-shape, header audit all-5-paths, ledger fail-closed, spend snapshot, kill-S2 502, dead-Valkey polarity, cancel single-finalize — all PASS; full success-stream and replay pending provider traffic (BUG-5 fixed, needs live upstream).

Python side: backend final sweep 2132 passed / 2 env reds / 68 skipped / 0 errors; contract/boundary/outbox suites 59/59; security 183/183.
