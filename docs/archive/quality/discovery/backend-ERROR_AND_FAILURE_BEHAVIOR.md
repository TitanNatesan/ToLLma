# BACKEND ERROR & FAILURE BEHAVIOR (code-evidenced)

## 1. CANONICAL TAXONOMY (`core/exceptions.py:22-246`)

`ErrorCode` (~20, `:22-62`) → `ApplicationException(status, code, message, details, to_payload:64-76)` →
subclasses: `NotFoundError 404:99`, `AuthenticationError 401:104`, `ForbiddenError 403:109` (+
`EmailVerificationRequired:114`, `AccountPendingDeletion:121`, `AgeConfirmationRequired:130`),
`ValidationError 422:138` (+`ModelNotCapable:199`, `FileNotSupported:203`, `InvalidConfiguration:194`),
`ConflictError 409:141`, `ProviderError 502:148` (+`InvalidCredentials:154`, `ModelNotFound:159`,
`ModelUnavailable:164`, `RateLimited:168`, `ProviderTimeout:186`, `StreamInterrupted:190`),
`TooManyRequests 429:172`, `ServiceUnavailable 503:179` (+CACHE_ERROR), `register_handlers:238`
(envelope `{code,message,details,request_id}`; ≥500 logged warning `:242-245`, <500 info).
S2 `provider_error_payload` (`wiring.py:145`) maps exc→(status, payload); never raw. Rust `AppError`
(`error.rs:62`) mirrors codes; `is_retryable_code:24` gates retry.

## 2. PER-MODULE ERROR BEHAVIOR

| Module | Raises / Returns | Mapping | Never-happens guarantee |
|---|---|---|---|
| public gateway pipeline | `_LimitsDenied`→`_denied_result:203`; ProviderError family | 401/402/404/409/422/429/502 | settle/ledger/promptlog failures never fail the request (best-effort + outbox) |
| generation driver | `_GenerationCancelled:899`; persist guards | FAILED + partial persist | `_finish_*` hooks (price/promptlog/guardrail/images) never break finish |
| guardrails | `enforcement._bridge_fail_closed:361` | block/deny on any evaluator outage | fail-CLOSED, never fail-open |
| idempotency | `conflict_in_progress:246` 409 | 409 + Retry-After 5 | fingerprint mismatch → new execution, never wrong replay |
| breaker | open → 503 fast-fail | 503 + `describe:247` | half-open single probe, never stampede |
| S2 invoke/probe | classified envelope; probe invalid → 502 JSON | 422/502 | raw tracebacks never cross SVC boundary |
| keys auth | None → 401 | tombstone beats cache | no key oracle (uniform 401) |
| budgets | deny tuples `(reason, retry_after)` | 402/429 | overspend impossible: reserve-then-settle, expired swept |
| KB ingest | 413/422/502 per stage | job FAILED + retry | RAG failure never blocks chat (empty context) |
| agents/tools | caps/cost/grant stops; 422 schema; 502 tool | parked/cancelled runs | approval-required tools never execute without decision |
| outbox/relay | `append_best_effort:75` swallows; poison parked | logged + alerted | relay never loses rows silently (outbox truth) |
| cache/rate-limit | tolerant (`default:274`); login lockout 423 | degrade, never 500 | gateway spend falls back to Postgres |
| admin/audit/emit | never raises | — | observability never breaks requests |
| Rust routes | `AppError` per handler; `interrupted_envelope:240` | same codes | post-bytes never retried; blocked-post never downgraded (`:598`) |

## 3. RETRY / TIMEOUT / CANCEL MATRIX

| Path | Retry | Timeout | Cancel |
|---|---|---|---|
| S2/provider pre-bytes | ×3 backoff 0.2→2.0s (`breaker.rs:16-18`; Py `run_with_retry:135`) | per-type (`provider_timeout`) | n/a |
| S2/provider post-bytes (stream) | NEVER (BUG-6 `routes.rs:1022`) | stream idle | client disconnect → unwrapped CancelledError, partial persists |
| Guardrail evaluators | none | 12s isolate (`:333`) | fail-closed |
| KB jobs / eval worker | bounded + idempotent store | `test_kb_timeouts.py` bounds | job cancel → terminal |
| Outbox relay | infinite backoff, poison-park | none | shutdown drain 10s |
| Schedulers | backoff, isolated | n/a | graceful shutdown |
| Login/OAuth | none (lockout counts) | OAuth state TTL | n/a |
| Idempotency wait | client poll 30s (`wait_for_result:189`) | 30s → proceed-or-409 | fail key → `fail:224` releases claimants |

## 4. RECOVERY PATHS

Boot sweep (`sweep_stale_running:1030` ×3 apps) RUNNING→FAILED with reason; `recover_run:848` reaps stuck
agent runs; `reconcile_expired:202` refunds stale holds; shutdown drains (`shutdown_tasks:442`, 10s) then
persists partial as FAILED; Valkey loss → Postgres/S4 snapshot (`SpendSource`); Qdrant loss → rebuild from
chunks; tombstones beat stale cache; KEK rotation via versioned secrets.

## 5. FAILURE-MODE TABLE (blast radius)

| Failure | Detected by | User impact | Data risk | Recovery |
|---|---|---|---|---|
| Provider 5xx/timeout | breaker (5 fails → open 30s) | 502/503, retryable | none (no charge: settle on actual) | half-open probe |
| Valkey down | ping/ready probes | slower, correct | none (Postgres truth) | restart, warm caches |
| Postgres down | ready 503 | 503 writes; some reads survive | none (no writes accepted) | failover, replay outbox |
| Qdrant down | fail-closed catch | ungrounded chat | none | restart, reindex jobs |
| embd/ocr/laya down | ready 503s | degraded (retry/skip) | none | restart; jobs resume |
| KEK wrong | decrypt fail → 502 | provider calls fail | none (ciphertext intact) | restore KEK, versions |
| Clock skew | window math | edge double-count | bounded by atomic INCR | NTP; TTLs self-heal |
| Port collision (backend+platform-py) | bind error | one won't start | none | orchestrator stops monolith first |

## 6. TEST-COVERED vs UNCOVERED FAILURE PATHS

Covered: gateway denies/429/409 replay (`test_gateway.py`, `test_idempotency_scoped_p1.py`),
breaker/reconcile (`test_reliability_p2b.py`, `test_live_sec_reliability_org.py`), guardrail fail-closed
(11 guardrail suites), compaction gaps (`test_compaction_gaps.py`), concurrent regen 409
(`test_concurrent_branch_regeneration.py`), KV timeouts (`test_kb_timeouts.py`), isolation
(`test_scope_isolation.py`, `test_audit_isolation.py`), Rust differential/SSE/oracle suites.
Uncovered (gaps → recommend): admin service failures, scheduler failure isolation, seam HTTP fallback
(`clients/s2|s3|s4` dormants paths, no test), `reconcile.py` direct unit, selector fallback, search
failure, scores dead-end, notifications, DSR cascade, platform-py/gateway-py boot, Rust
config/store/breaker/service_auth unit.
