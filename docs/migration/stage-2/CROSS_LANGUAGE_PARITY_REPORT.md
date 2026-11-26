# Cross-Language Parity Report — Python vs Rust S1

## Method
Shared fixtures (`docs/migration/contracts/fixtures/*.json`, 10/10 validate vs schemas + live Pydantic models) executed against both implementations; Python oracle vectors generated live (`rust/s1-gateway/tests/vectors/*.json`).

## Results
- Costing: 24-vector oracle, Decimal equality + wire-string equality (`py_money_str` port) — 144/144 strings identical.
- Rate math: 10-vector `_to_micros` edge grid identical; key layout `tollma:{section}:{id}` byte-identical; TTLs/reservation/overbudget parity.
- Guardrails: 10/10 category match Python-live vs vectors; rule order, worst-verdict, failure_action parity (review-assessed, regex look-around rewrite proven detection-equivalent for boolean verdicts).
- Fingerprint: Rust digest == live-Python `idempotency.fingerprint` on unicode/astral/None/bool/float vectors (B4 fix).
- SSE: 5 Python-recorded frames byte-identical; per-format (chat/responses/messages) frames byte-compared.
- Idempotency: shape-exact, mismatch→422, in-progress→409, replay-zero-touch (unit + live pre-success mechanics).
- Status codes: edge mappings byte-identical post-B2 (verbatim 401/403 messages); internal codes proxied.
- Differential suite: 8 tests green, run in CI-shape (`cargo test`).

## Accepted deltas (recorded, non-blocking)
Non-ASCII SSE escape form (semantic-equal, byte-differ); zero-cost scale cosmetic (values equal; strings now matched); spend fallback over-estimates (safe direction); 50ms internal SLO vs cold-platform latency (warm-steady fine).
