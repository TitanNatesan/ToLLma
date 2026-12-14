# Shadow Test Isolation (N-05)

Proven posture only. Source: `backend/tests/test_shadow_isolation.py` docstring + tests; `backend/tests/conftest.py:12-13,26-53`.

## 1. Postgres: per-suite DB

- Suite DB name from `TOLLMS_TEST_DB` (default `tollms_test`) — `conftest.py:26-29`.
- Session fixture (`conftest.py:41-53`) `DROP DATABASE IF EXISTS <name> WITH (FORCE)` + `CREATE DATABASE <name>` once per session, then `Base.metadata.create_all`.
- Per-test `db` fixture truncates every table between tests (`conftest.py:56-67`).

## 2. Valkey: forced non-zero DB, prefixed keys, suite-DB-only flush

- `conftest.py:12-13` forces `VALKEY_DB=15` when env is `0`, before any tollms import.
- Every gateway key is `tollma:<section>:<identifier>` (`services/cache/keys.py:9`, pinned by sampling in `test_valkey_gateway_keys_namespaced_and_test_key_absent_on_dev`).
- Autouse flush `cache_invalidate_sync("tollma:*")` is SCAN+DEL scoped to the suite's own DB (`services/cache/manager.py:242-257`); it cannot delete live dev state on another DB.

## 3. Residual sharing (honestly stated)

- Same PG server: test DBs and the dev database (`tollms` = POSTGRES_DB) live on the SAME `postgres:17` server/cluster — logical separation by database name only, no per-test DBs (test docstring lines 19-24).
- One shared Valkey instance: dev/live traffic uses DB 0 (`VALKEY_DB=0` in `.env`); the suite uses DB 15 (test docstring lines 25-30).
- Shadow gateway `:8103` (`gateway-rs`, profile `rust-gateway`) shares the DEV pg database AND dev Valkey DB 0 with live dev traffic (same `.env`, no per-service DB override; loopback-only port, never served traffic) — test docstring lines 31-34.

## 4. Operational rule (test-only identities)

Pinned by `test_shadow_isolation.py:44-48`:

- Test-only identities: `tollms_test_*` databases, non-zero `VALKEY_DB`.
- `uuid`-distinctive `tollma:` keys with short TTLs.
- Delete ONLY own keys (never SCAN+DEL/FLUSH outside the suite DB).
- Touch dev state read-only (`SELECT`/`EXISTS`) or not at all — the tests probe dev PG/Valkey with read-only checks only (`test_pg_test_db_isolated_from_other_test_db_and_dev` dev probe; `test_valkey_gateway_keys_namespaced_and_test_key_absent_on_dev` dev `EXISTS` probe).
- Parallel runs MUST export a private `TOLLMS_TEST_DB` + private `VALKEY_DB`.

## 5. What is NOT isolated (and why acceptable)

- Shared PG server process and shared Valkey instance (logical separation only: database name / DB index, not a process/instance boundary) — test docstring lines 39-41.
- Shared dev database (`tollms`) and dev Valkey DB 0, including live dev keys and shadow keys — test docstring lines 42-43.
- Default DB-15 sharing across non-overridden parallel runs: one DB per suite run unless `TOLLMS_TEST_DB` is overridden; `uuid` markers + serial runs (or private-DB discipline) keep this acceptable — the isolation tests use `uuid`-distinctive markers and mandate serial execution (`docker compose exec -T -e TOLLMS_TEST_DB=tollms_test_n05 … pytest tests/test_shadow_isolation.py -q`).

## 6. Proving tests

File: `backend/tests/test_shadow_isolation.py` (run isolated + serial, see its docstring command).

1. `test_pg_test_db_isolated_from_other_test_db_and_dev`
2. `test_valkey_suite_db_is_never_dev_db`
3. `test_valkey_gateway_keys_namespaced_and_test_key_absent_on_dev`
4. `test_idempotency_claims_isolated_across_test_dbs`
