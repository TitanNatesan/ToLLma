# Rust Migration Report — Stage 2 (S2-01..S2-03)

## Scope
Rust S1 gateway (`rust/s1-gateway`): Axum + Tokio + Tower + reqwest(rustls) + serde + rust_decimal + redis + jsonwebtoken + tracing. Pinned deps (`=`), `Cargo.lock` committed. Python S1 retained in-tree as rollback oracle.

## What was ported (behavior-parity, not redesign)
Ingress (public `/v1` + session gateway), auth/key gates, model-resolution cache reads, Valkey reservation protocol, costing math, deterministic guardrails (in-process lib), SSE framing, idempotency + breaker, S2 invocation client, ledger-append with fail-closed semantics, spend snapshot source.

## Review cycle
Independent review returned REJECT: 4 blockers (token-length cache confusion → sha256; 404-vs-403 key states → verbatim 403s; ledger 5xx-as-success → fail-closed 503; weak idempotency fingerprint → full-shape + CPython-byte-identical canonicalization), 5 majors (per-format SSE for chat/responses/messages, timeout classification, enforcement case/floor, tool_action corpus split, spend source wiring), 12 minors (reason order, keepttl, bool-as-number, reason truncation, OnceLock regexes, unwrap removal, staged-resolution note, ModelEntry note, estimate alignment, cargo audit, pricing-pin unify, cache bound). All fixed, re-verified.

## Live integration (S2-02)
ReqwestS2 proven live against real Python S2/S3/S4: token + credential_ref attach, X-Request-ID audit on all 5 internal paths, mint→redeem-once, snapshot spend, ledger fail-closed with platform down, kill-S2 → 502 with zero ledger writes. Found and fixed BUG-1..6 (auth/ref attach, headers, ledger proof, media_options dict, pre-bytes release, full model identifier).

## Test evidence
85/85 `cargo test --locked` (46 lib + 4 bin + 21 api + 2 oracle + 8 differential + 1 sse_bytes + 3 sse_formats), clippy 0 warnings, fmt clean, `cargo audit` 1 allowed (chrono unmaintained, no fix available).

## Known staged gaps (NOT cut over)
`policies()` empty (guardrail resolution unwired — edge allows), capability gates staged, images/video 422 in Rust (Python serves them), HTTP redeem route staged (same-process covers Stage 1), relay undeployed (rows stage, no loss), no traffic cutover executed (no live provider keys; Python S1 stays hot rollback).

## Cutover procedure (documented, not executed)
Shadow Rust beside Python → diff verdicts/costs/ledger/SSE → gate rollout by route (chat first) → wire spend path → keep Python hot ≥1 budget-reset cycle. Requires: S2/S3/S4 live, INTERNAL_SERVICE_TOKEN + SERVICE_JWT_SECRET, SPEND_SNAPSHOT_URL.
