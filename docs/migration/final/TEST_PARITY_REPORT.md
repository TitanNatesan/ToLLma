# Test Parity Report — FINAL-02

## Inventory counts

| Side | Command | Result |
|---|---|---|
| org | `git ls-tree -r org --name-only backend/tests \| grep test_ \| wc -l` | **181** modules (164 top-level + 17 in `admin/`, `keys/`, `analytics_api/`, `public_gateway/`) |
| rust-dev existing | same tree on rust-dev | **181 − 0 removed** (one modified, see below) |
| rust-dev added | new dirs | **+11 modules / +59 tests**: `s2_contract/` (conftest + 4 files: 13+16+3+7 = 39 tests), `s1_boundary/` (2 files: 8+3 = 11 tests), `s1_outbox/` (1 file: 8 tests), `s2_contract/__init__` + `conftest` harness |
| Rust | `rust/s1-gateway/tests/` | **85 tests** (`api.rs` 18 integration + `costing_oracle.rs` + `differential.rs` + `sse_bytes.rs` + `sse_formats.rs` + 6 fixture vectors), `cargo clippy` + `fmt` clean, `Cargo.lock` pinned |

Top-level `backend/tests/*.py` count reads 166 vs 164 only because two previously subdir-only names now also exist at top level — no file was deleted (`git diff --name-status org rust-dev -- backend/tests/`: 11× `A`, 1× `M`, 0× `D`).

## Baseline vs final results

| Run | Collected | Passed | Failed | Skipped | Errors |
|---|---|---|---|---|---|
| Baseline (`04d1cfd`, 707s, PG+Valkey live) | 2144 | **2074** | 2 (env-gated: laya `:8001` down; bare `python` absent on PATH) | 68 (pre-existing markers) | 0 |
| Final Stage-1 gate (settled tree, 2202 collected) | 2202 | **2129** | 5 (all explained) | 68 | 0 |
| Delta | +58 | +58 new tests, all passing | +3 explained | 0 | 0 |

The 5 final failures: the same 2 env reds (same cause) + 1 stale head-pin (fixed by the update below, now passing) + 2 midnight-boundary flakes in `test_org_member_analytics` (00:00–02:00 UTC only, order-independent, service+test untouched by migration). Zero logic regressions. Security suites 183/183; inter-service HTTP, fixtures 10/10, failure injection all green (completion report).

## Weakened / removed / added tests

- **Removed: none.** Zero deletions in `backend/tests/`.
- **Weakened: none.** Full-text assertion comparison via `git diff org rust-dev -- backend/tests/` shows exactly one modified test file:
  - `backend/tests/test_guardrails_engines.py:202`: `["325e07fea96b"]` → `["1cc5e1d21232"]` — the alembic-head pin. **Migration-intended**: the head legitimately advanced by the additive outbox revision (parent `325e07fea96b`, single head preserved). Test-only change; asserts *more* (new head), not less.
- **Added (Python, +59):** `test_credential_broker.py` (13: mint/redeem-once/double-redeem-404/TTL/unreachable-fail-closed), `test_invoke_contract.py` (16), `test_no_tables.py` (3: S2 opens no tables), `test_probe_contract.py` (7), `test_s3_internal.py` (8), `test_s3_ownership.py` (3), `test_outbox.py` (8: append/relay/settle-refund once-semantics).
- **Added (Rust, 85):** oracle, differential (Python-vs-Rust vectors), SSE-bytes, SSE-formats — including byte-identity proofs with recorded known gaps (non-ASCII SSE bytes, regex look-around rewrite).

## Proof commands (all re-run for this report)

- `git diff --name-status org rust-dev -- backend/tests/` → 11 `A`, 1 `M`, 0 `D`.
- `git diff org rust-dev -- backend/tests/test_guardrails_engines.py` → single-line head-pin change (above).
- `git diff org rust-dev -- backend/pyproject.toml backend/uv.lock` → empty (no test-dep changes).
- `grep -c "def test" backend/tests/s1_outbox/test_outbox.py backend/tests/boundary/*.py backend/tests/runtime_contract/test_*.py` → 8/8/3/13/16/3/7.
- OpenAPI parity: monolith `main.py` vs `apps/*` — `include_router` count unchanged on monolith (45/45); gateway_app 19 paths, platform_app 347 paths incl. 11 internal (completion report, independently verified at S1-07).
