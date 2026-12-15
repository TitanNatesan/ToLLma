# ADR-04 — Ledger via append API + outbox (S1 never touches S3/S4 tables)

Status: CONFIRMED, strengthened (2026-11-25).

- Evidence: `log_request` is savepoint-isolated and never raises (`api_logs.py:249-264`); public/internal/message triplets written by three separate engines (`api_logs.py:261`, `request_logs.py:76`, `generation.py:513-571`); `last_used_at` stamped success-only in the same savepoint (`api_logs.py:296-313`); exactly-once already proven by idempotency losers-never-reserve (`idempotency.py:11-17`) + `client_key` adoption (`api/gateway/service.py:1719-1725`).
- Decision: synchronous `ledger-append` (transactional in owner) on the hot path; outbox→Streams for derived views. S1 never opens PG to owner tables.
- Adjustment vs audit: `messages` triplet leg added explicitly (audit named two ledgers; code shows three writers).
