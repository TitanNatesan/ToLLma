# Phase 2 Report — Gateway Intelligence & Reliability: COMPLETE

Date: 2026-11-09. Branch `org`. All 5 requirements implemented, reviewed, fixed, tested.

## Requirements

| ID | Result | Evidence |
|---|---|---|
| 2.1 Intelligent routing | COMPLETE | `services/routing/selector.py` (allow-list→capability→strategy→override, override outside allow-list rejected); per-key config `PATCH/GET /api/v1/keys/{id}/routing`; wired into public `_prepare` + internal `run_chat`/`_setup_generation` via `maybe_audit_route` |
| 2.2 Routing audit | COMPLETE | `routing_decisions` append-only (UQ request_id); decision read `GET .../routing/decisions`; IntegrityError→409; P3 follow-up: scope UQ to (api_key_id, request_id) |
| 2.3 Provider reliability | COMPLETE | `services/reliability/` (breaker + half-open, provider timeouts, bounded retries safe-errors-only, never post-first-byte); streams + media wired (H1/H2 fixed); `GET /api/v1/providers/{id}/reliability` |
| 2.4 Idempotency | COMPLETE | `Idempotency-Key` on POST /v1/* + internal gateway (fingerprint-bound, per-key namespaced, 422 mismatch, 409 in-flight); overlong keys 422 (M1); media >256KB skips store (M4) |
| 2.5 Budget pools + holds | COMPLETE | `budget_pools`/`budget_events`/`budget_holds`; spend = in-window ledger actuals + OPEN holds only (H3 fixed, no double-count); `reconcile_expired` scheduled 5m; extends existing gate (order preserved) |

## Review → fix cycle

Reviewer H1 (streams bypass breaker), H2 (media provider_key None), H3 (window unenforced + settled double-count), H4 (client_key no fingerprint, user-keyed) + M1–M5 + L1–L3 all fixed and verified (261+163 sweep green).

## Known pre-existing failure

`test_laya_health_proxy_and_evaluate` laya version pin — fails on pristine HEAD, unrelated.

## Migration

`routing_rel13_key_routing_budgets.py` (head): `key_routing_configs`, `routing_decisions`, `budget_pools`, `budget_events`, `budget_holds`. Single head chain verified; `alembic check` clean; OpenAPI 251 paths, zero dups.
