# Wave 0 Contract-Freeze Audit (2026-12-12)

Scope: requirements W0-01..W0-07. Docs + contract-harness only.
No Rust, no `backend/src`, no `frontend`, no migrations, no compose, no
behavior change. This file is additive; the existing tracker
(`RUST_GATEWAY_MIGRATION_COMPLETION_TRACKER.md` et al.) is untouched.

## Counts reconciled

- Schemas: 18 -> 24. New (6): `model_entry_post`, `probe`,
  `spend_snapshot`, `credential_mint`, `credential_redeem`,
  `credential_resolve` (all `docs/migration/contracts/*.schema.json`,
  draft 2020-12, `$schema` + `title` asserted by the harness test).
- Fixtures: 13 -> 20. New (7): `probe.valid/edge`,
  `spend_snapshot.valid/edge`, `credential_mint.valid`,
  `credential_redeem.valid`, `credential_resolve.valid`.
- FIXMAP (contract-harness `test_contract_schemas.py`): 11 -> 13 by adding
  the two 2026-12-08 fixtures that were never mapped:
  `prompt_log_append.valid.json`, `model_list.valid.json`. New Wave 0
  fixtures are intentionally NOT in FIXMAP (the freeze pins FIXMAP at 13);
  they were verified by hand instead (ref pattern, oneOf carriers,
  micros/USD math - see Verification below).
- Rust vectors: 6/6 present (`rust/gateway/tests/vectors/`: costing,
  fingerprint, guardrails, micros, sse_formats, sse_frames).
- Contract-harness (`test_contract_schemas.py`): EXPECTED_SCHEMAS 18 -> 24,
  `len(FIXMAP) == 13`, test names updated (`test_all_schemas...`,
  `test_all_fixtures...`), docstring 24, live-model map extended with 6
  authoritative entries (`SpendSnapshotOut`, `ProbeRequest`,
  `CredentialMintOut`, `CredentialRedeemOut`, `CredentialResolveOut`,
  `ModelEntryResponse` fields + POST-only extras). No live-model logic
  touched; extending the map strengthens the required-coverage check.

## Coverage gaps (recorded, not fixed here)

1. `probe` + `spend_snapshot` have zero `differential.rs` coverage; the
   differential header still reads "10 contract fixtures"
   (`rust/gateway/tests/differential.rs:1`) - stale, NOT edited here
   (`rust/**` is outside this lane; tester owns that file).
2. `pool_check`, `prompt_log_append`, `model_list` likewise have zero
   differential coverage (Rust vectors cover costing/guardrails/SSE only).
3. `generation_lifecycle` stays proposal-only (§18/ADR-12, no required
   envelope); the harness keeps its explicit exemption.
4. `provider-entry` and `summarize` remain the only internal seams without
   a schema (`API_CONTRACTS.md` §5.6 updated to 24 + this list).
5. Stale refs NOT edited (outside owned paths, recorded for the owning
   lane): `INTER_SERVICE_CONTRACTS.md` §9 (model-entry GET-only wording),
   `services/clients/workspace.py:24` docstring, `rust/.../providers.rs:9`
   header. The schema-side pins (`model_entry*.schema.json`,
   `API_CONTRACTS.md` §2) now name POST canonical + GET deprecated alias.

## W0-02 polarity table (per-path; evidence-pinned)

| Path | Polarity | Evidence |
|---|---|---|
| Chat gate pool check (`check_pools_for_request` -> `check_pools`) | OPEN (breach=false on unreadable position) | `pools.py:221-236`, `PoolCheckOut` docstring `budgets/internal.py:79-92` |
| Valkey live gate (`limits.check_request`/`record_usage`) | OPEN (allowed + warning on outage) | `test_failover_polarity.py:235-256` |
| Prompt-log capture | OPEN (enqueue drops-and-counts; `stored=false` 200) | `queue.py:277-290`, `request_logs/internal.py:411-415` |
| PG spend snapshot (public-plane `postgres_spend`/`postgres_deny`) | CLOSED (raise/deny, never 0-allow) | `test_failover_polarity.py:63-84` |
| Billing ledger on success | CLOSED (503 DATABASE_ERROR + 0/0 refund + idem-fail) | `test_failover_polarity.py:89-158` |
| New session-billed paths (`check_pools_closed`) | CLOSED (503 on lookup failure) | `pools.py:177-218`, `agent_runs/service.py:207` |
| Internal spend-snapshot seam read | OPEN 200-zeros (polarity lives in the caller) | `pools.py:286-303`, `budgets/internal.py:122-136` |

Skew recorded, behavior unchanged: unary client SLO is 50s
(`services/clients/transport.py:38` `_INTERNAL_TIMEOUT_S = 50.0`) while the
wire docs quote a 50ms S1->S3/S4 reads/appends SLO (`API_CONTRACTS.md` §4).
The `pool_check` description now points here; no timeout changed.

## W0-06 decisions

- 404-vs-410: the platform emits 404 today (redeem miss, resolve
  unknown/deleted provider); 410 GONE is reserved for a future
  expired-vs-unknown distinction. Pinned in both descriptions; do not emit
  410 now.
- `expires_at`: pinned REQUIRED date-time string on the mint response.
  Python requires datetime (`CredentialMintOut.expires_at`); the Rust
  `Option<String>` shape is a recorded W1/W2 follow-up (filed here, NOT
  fixed here - `rust/**` untouched).
- Naming: three files (`credential_mint/redeem/resolve.schema.json`),
  one domain per file, matching the existing one-domain-per-file
  convention; response-shaped tops (like `key_context`) so the
  ref-pattern/`expires_at`/enum/material pins are test-enforced, with the
  request shapes (`request_id`/`purpose` minLength 1) documented in each
  description.
- Inline-credentials probe bodies stay the admin-only exception
  (`probe.schema.json` description); the broker path is the only
  non-admin carrier.

## W0-01 / W0-03 / W0-04 / W0-05 notes

- W0-01: `model_entry.schema.json` got a description-only edit (GET shape
  byte-identical); POST lives in `model_entry_post.schema.json`. The
  scoped-404 vs unscoped-422 distinction is an HTTP-status distinction, so
  no fixture covers it (documented in the POST description instead).
  Live traffic is POST-only; the GET is a deprecated alias.
- W0-03: gateway verb `enqueue_*` (best-effort) vs owner verb
  `*append` (durable adopt); wire path stays
  POST `/internal/v1/prompt-log-append`; prompt_logs are NOT a
  ledger-append target. Fixture unchanged.
- W0-04: `probe.schema.json` pins exactly-one-carrier, the
  `s1-|gateway` identity prefix, `ProbeResponse` shape, the
  200/502/422/401/403 status map, cache key
  `tollma:s2:probe:<32hex>` + VALIDATION TTL, and the
  liveness-vs-readiness firewall. `probe.valid.json` = inline-carrier,
  `probe.edge.json` = ref-carrier.
- W0-05: `SpendSnapshotOut` pinned (`scope_type` enum user/org/key/agent;
  string-only `spent_usd` verbatim `str(Decimal(micros)/1e6)`; ceil-micros
  input). Valid-fixture order: [normal, settled-excluded variant, empty,
  boundary=1 micro]. Edge vectors carry `expected_status` annotations
  (422 unknown scope, 200-zeros timeout fail-open, 422 malformed scope_id).

## Verification (this lane)

- `python3 -m json.tool` on all 9 touched/new schemas + 7 new fixtures:
  ALL_JSON_OK.
- Contract-harness bodies (run with the repo venv python, conftest DB
  fixture bypassed - see Limitation): 24 schemas / FIXMAP 13, all 9 test
  bodies PASS (present-and-parse, required-keys, unified/stream/key/
  pricing/ledger/response live parses, required-covered-by-live).
- Hand verification of new contracts: probe oneOf exactly-one-branch on
  both fixtures; spend micros sums + USD strings (`6000->0.006`,
  `4500->0.0045`, `0->0`, `1->0.000001`); mint ref
  `^vault:s3-cred:[0-9a-f]{32}$`; redeem/resolve `provider_type` enum.
- `git status --short` / `git diff --stat` used for the change review
  (below). Nothing staged, nothing committed.

## Limitation / stage-safety

- `pytest backend/tests/s1_verify_contracts/test_contract_schemas.py -q`
  does NOT go green in this sandbox for ANY test (all 9 ERROR at setup):
  the cell conftest spins a Postgres-backed app (`postgres:5432`,
  unresolvable here; docker/network are out of bounds for this lane).
  Pre-existing environmental failure, unrelated to this change; the 9
  bodies were executed directly and all PASS. The owning tester lane
  re-runs the file where Postgres is reachable.
- Test-file edits were limited to FIXMAP + EXPECTED/count + live-map
  entries + names/docstring (the coordinated contract-harness exception);
  no live-model or parsing logic touched. No file outside
  `docs/migration/contracts/**`, `docs/architecture/API_CONTRACTS.md`,
  the harness test, and this audit note was modified.
- Escalations: none (no conflicts; no test weakened - 6 live-map entries
  added, 2 FIXMAP entries added, zero removed).
