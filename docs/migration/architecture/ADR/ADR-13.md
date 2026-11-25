# ADR-13 — Cache freshness / failure behavior

Status: NEW, code-backed (2026-11-25).

- Evidence: Valkey-down polarity is deliberate and split — rate windows + unreadable spend counters fail OPEN (`limits.py:39-46,220-243,329-357`); budgets hard while readable (atomic reserve-and-verify, self-rollback, `limits.py:338-357`); post-call overbudget trips a Valkey-only flag to next UTC daily reset (`limits.py:36-37,515-526`); tombstones fail-closed-safe because PG stays authoritative (`keys.py:189-207`); idempotency and guardrail bridges fail open except blocking pre policies (`idempotency.py:139-148`, `enforcement.py:361-412`); session hardening fails closed 503 (F-36).
- Decision: preserve this exact polarity across the split. S1 caches: KeyContext 30s, model-entry 24h + pricing-pin invalidation, spend never cached. Stale-cache bounds: key revocation ≤30s (+tombstone cover), pricing ≤24h (pin marks history), spend = live read only.
