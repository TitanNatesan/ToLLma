# ADR-01 — Adopt Proposal B (Hybrid polyglot)

Status: CONFIRMED (Stage 0 code evidence, 2026-11-25). Supersedes audit PROPOSED.

- Context: 5 tested adapter families + translators stay the velocity-critical surface.
- Evidence: adapters `services/gateway/adapters/*` with per-family tests (F-07: 3 openai + 2 anthropic + 2 bedrock + 5 caching + cross-reasoning suites); edge metering (`limits.py`, `key_policy.py:219`) is dependency-free pure logic portable to Rust; provider timeout table (`breaker.py:101-109`) already isolates family behavior.
- Decision: B — Rust S1 edge, Python S2/S3/S4, sidecars unchanged.
- Adjustment vs audit: none. Reconfirm rejection of A (adapter port = largest cost, least gain) and C (edge fan-out unsolved).
