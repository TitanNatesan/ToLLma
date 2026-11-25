# ADR-09 — Provider Runtime stays Python until measured bottleneck

Status: CONFIRMED (2026-11-25).

- Evidence: adapters are thin SSE translators over `httpx` with `BaseProviderAdapter.chat` collect semantics (`base.py:212-245`); reliability (breaker/retry/timeout) wraps at `dispatch.call_endpoint` (`dispatch.py:52-54`), not inside adapters; Bedrock/Vertex auth is boto3/google-auth helpers.
- Decision: move S2 verbatim; Rust port only on (a) p99 attribution proving adapter overhead or (b) sustained feature-parity tax.
