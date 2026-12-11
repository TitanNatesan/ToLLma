# Differential / Rollback Harness (RW-17) — LOCAL-ONLY, READ-ONLY

No cutover has happened. The Python edge (`gateway-python-legacy`, `:8101`)
serves all traffic; the Rust edge (`gateway-rs`, `:8103`) is a profile-gated
shadow. Nothing here switches traffic, restarts services, or touches prod
(there is no prod env — EX-06). Failure-injection at cutover topology, rollback
rehearsal with timing, readiness-gate definition, and the load/latency harness
remain open per `CUTOVER_CHECKLIST.md` gates 1–6; this file closes only the
repeatable read-only diff + the documented rollback path.

## 1. Harness

Script: `scripts/differential/diff_edges.sh` (bash + curl + python3 stdlib,
no deps). GET only, loopback-only (refuses non-`127.*`/`localhost`/`::1`
hosts), 5 s timeout, no auth, never touches
chat/completions/invoke/probe/broker/redeem.

```
./scripts/differential/diff_edges.sh [--py URL] [--rs URL]
# exit 0 iff every endpoint PASSes
```

Probes (the only endpoints that exist unauthenticated on both edges):

| Endpoint | Python source | Rust source |
|---|---|---|
| `GET /health` | `backend/src/tollms/api/health/router.py:60-62` | `rust/gateway/src/routes.rs:174-176` |
| `GET /health/ready` | `api/health/router.py:65-110` (Postgres + migration gate) | `routes.rs:216-256` (Valkey + downstream reachability) |
| `GET /health/cache` | `api/health/router.py:113-138` (rich metrics) | `routes.rs:180-188` (reachable/degraded only) |

Verdict rule per endpoint: PASS iff HTTP codes match at 200/200 **and** the
top-level `status` words match. Key-set shape differences are reported as
INFO, never FAIL — the bodies differ by design (§3).

`GET /health/live` is intentionally NOT probed: it exists only on Rust
(`routes.rs:3352`); the Python gateway has no such route, so `:8101` answers
404. Known delta, recorded here instead of probed.

## 2. Live run evidence (2026-12-11, local stack)

```
endpoint       | py_code | rs_code | codes | py_status | rs_status | status | verdict
/health        | 200     | 200     | PASS  | ok        | ok        | PASS   | PASS
/health/ready  | 200     | 200     | PASS  | ok        | ok        | PASS   | PASS
  shape INFO: py-only keys: catalog_seeded,database,migration
              | rs-only keys: broker,catalog,invoke,service,valkey
/health/cache  | 200     | 200     | PASS  | healthy   | healthy   | PASS   | PASS
  shape INFO: py-only keys: hit_rate,keys,metrics,server | rs-only keys: valkey
SUMMARY: 3/3 endpoints PASS (py=http://127.0.0.1:8101 rs=http://127.0.0.1:8103)
EXIT:0
```

Raw bodies quoted at run time: `:8101/health/ready` =
`{"status":"ok","database":"reachable","migration":{"expected":["db12_index_debt_close"],"live":["db12_index_debt_close"]},"catalog_seeded":true}`;
`:8103/health/ready` =
`{"status":"ok","service":"gateway/0.1.0","valkey":{"status":"reachable"},"invoke":{"status":"reachable","detail":"404"},"broker":{"status":"reachable","detail":"404"},"catalog":{"status":"reachable","detail":"404"}}`
(`detail:"404"` = downstream roots have no `/` route; reachability only —
expected, not a failure).

## 3. Known-intentional deltas (not failures)

- `/health/ready` gates differ: Python gates on Postgres reachability +
  alembic-head match (`router.py:66-110`); Rust gates on Valkey (when enabled)
  + invoke/broker/catalog reachability (`routes.rs:231-249`). Same
  `ok`/`degraded` vocabulary, different authorities — by design until cutover
  defines a joint readiness gate (CUTOVER gate 3, MISSING).
- `/health/cache` richness differs: Python reports hit-rate/keys/server
  metrics; Rust reports reachable/unreachable only. Same `healthy`/`degraded`
  word. Extension, not divergence.
- Deeper parity (wire shapes, SSE bytes, costing, guardrails, fingerprint)
  is covered offline, not over HTTP: `rust/gateway/tests/differential.rs`
  (fixtures + guardrail/fingerprint vectors), `costing_oracle.rs`,
  `sse_bytes.rs`/`sse_formats.rs`, and
  `docs/migration/contracts/fixtures/*.valid.json + *.edge.json`.

## 4. Rollback procedure — keep-legacy-serving (no cutover to undo)

Premise: rollback rehearsal has NOT been performed (CUTOVER gate 2 open).
What follows is the documented path; the timed rehearsal stays
owner-scheduled. Every step keeps `gateway-python-legacy` serving.

1. **Confirm nothing moved.** `:8101` answers 200 on `/health/ready` with the
   Python body (§2); `RUST_CUTOVER.md:37-38` records no traffic switch.
   There is nothing to switch back.
2. **Stop the shadow.** `docker compose --profile rust-gateway stop gateway-rs`
   (or `rm`). A bare `docker compose up -d` never starts it — the service is
   profile-gated (`docker-compose.yml:134-136`).
3. **Full removal (if ordered).** Delete/neutralize the `gateway-rs` block
   (`docker-compose.yml:134-168`); restore point is git:
   `git checkout -- docker-compose.yml` (tree is uncommitted on `rust-dev`;
   verify with `git status --porcelain -- docs/quality scripts/` + compose
   path before touching anything).
4. **Config restore points (all currently at pre-cutover values — verify,
   do not change blindly).**
   - `SERVICE_JWT_SECRET`: cutover-only placeholder, unset in live `.env`
     (`RUST_CUTOVER.md:3-14`; Rust fail-closed boot `main.rs:25-30`).
     Restore = leave unset / remove if a trial set it.
   - `RUST_GATEWAY_PORT` (default 8103): inert with no `gateway-rs` service.
   - Runtime credential default stays `LocalCredentialProvider()`
     (`backend/apps/runtime_app/main.py:65`); no broker-default flip happened
     (EX-04 discovery: no local change correct).
   - `PROVIDER_RUNTIME_BASE_URL` / `PLATFORM_BASE_URL` / `WORKSPACE_BASE_URL`
     keep compose defaults (`docker-compose.yml:103-106,150-153`).
5. **Valkey single-use refs drain.** Credential refs are single-use with
   ≤60 s TTL (A-01 harness: mint→redeem→invoke, expiry enforced). After
   stopping the shadow, wait 60 s; no manual purge needed. Used refs are
   one-shot (`GETDEL` pop); batched reconciliation equals the per-key path
   (RW-13 evidence).
6. **Migrations.** Head `db12_index_debt_close` is additive with a verified
   downgrade round-trip; nothing in this rollback touches DDL.
7. **Re-verify.** Re-run this harness (only `:8101` reachable is fine —
   `:8103` connection-refused after removal is the expected post-state, not
   a harness failure; record it as such) plus `:8101/health/ready` 200.

Residual gaps (unchanged): rehearsal with timing evidence, readiness-gate
definition, failure-injection at cutover topology, load/latency harness —
CUTOVER gates 1, 2, 3, 5. Recommend RW-17 →
IMPLEMENTED_PENDING_QA on this evidence (orchestrator decision; rehearsal
still pending).
