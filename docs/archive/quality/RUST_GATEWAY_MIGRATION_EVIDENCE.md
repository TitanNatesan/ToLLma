# Rust Gateway Migration Evidence (W4-01/W4-02) — LOCAL-ONLY, READ-ONLY DIFFERENTIAL

Transcribed 2026-12-13 from tester session `ses_d946bf972ffeFZXfDmZFwCSrwM`.
Provenance + PASS-line caveat landed in-tree to clear re-review CHANGES-REQUIRED.
No cutover has happened; Python edge (`gateway-python-legacy`, `:8101`) serves
all traffic; Rust edge (`gateway-rs`, `:8103`) is a profile-gated shadow.

## 1. Provenance (verified)

- Rust image: `5ca698de9a5c`, created 2026-12-13 00:15:07 +0530
  (2026-12-12T18:45:11Z).
- Rust container started 2026-12-12T18:45:57Z.
- `service_identity`: `gateway/0.1.0` from `GET :8103/health/live` → 200.
- Code cites (verified): `rust/gateway/src/routes.rs:166-170`
  (`/health/live` handler); `docker-compose.yml:153-161` (`gateway-rs`
  profile-gated shadow service block).
- Rebuild was a separate orchestrated step — not performed by the tester.

## 2. Per-endpoint differential (read-only GETs, loopback-only)

Request ID: N/A (health probes carry no request ID). Fixtures: N/A
(live local-stack probes, not fixture vectors; offline fixture parity lives
in `rust/gateway/tests/differential.rs` + `docs/migration/contracts/`).

| Endpoint | Python result | Rust result | Normalized comparison | Classification | Verdict | Evidence |
|---|---|---|---|---|---|---|
| `GET /health` | 200 `{"status":"ok",…}` | 200 `{"status":"ok",…}` | codes 200/200 PASS; status words ok/ok PASS | Shape delta INFO by design (key sets differ, §3 of harness) | PASS | `diff_edges.sh` exit 0; curl exits 0 |
| `GET /health/ready` | 200 `{"status":"ok","database":"reachable","migration":{"expected":["db12_index_debt_close"],"live":["db12_index_debt_close"]},"catalog_seeded":true}` | 200 `{"status":"ok","service":"gateway/0.1.0","valkey":{"status":"reachable"},"invoke":{"status":"reachable","detail":"404"},"broker":{"status":"reachable","detail":"404"},"catalog":{"status":"reachable","detail":"404"}}` | codes 200/200 PASS; status words ok/ok PASS; py-only keys `catalog_seeded,database,migration` / rs-only keys `broker,catalog,invoke,service,valkey` → INFO | EXPECTED shape-INFO by design; authorities differ (see §3 caveat) | PASS | `diff_edges.sh` exit 0; curl exits 0 |
| `GET /health/cache` | 200 `status: healthy` (rich metrics) | 200 `status: healthy` (reachable/degraded only) | codes 200/200 PASS; status words healthy/healthy PASS; py-only keys `hit_rate,keys,metrics,server` / rs-only keys `valkey` → INFO | EXPECTED shape-INFO by design | PASS | `diff_edges.sh` exit 0; curl exits 0 |

`detail:"404"` on Rust downstream entries = downstream roots expose no `/`
route; reachability-only signal — expected, not a failure.

## 3. REQUIRED caveat (read before quoting any PASS line)

The verdict above compares HTTP codes + status-word vocabulary ONLY — it does
NOT establish semantic readiness equivalence between the two edges.
Authorities differ: Python gates on Postgres reachability + alembic-head match
(incl 503-on-mismatch); Rust gates on Valkey (when enabled) + downstream
reachability where reachable counts any-Ok response including 404
(per `routes.rs:206-214`). The joint readiness gate is OPEN
(`CUTOVER_CHECKLIST.md:22-30`). Cutover is NOT AUTHORIZED on this evidence
alone.

## 4. Mutation statement

No state-mutating writes were performed: read-only GETs + `docker inspect` /
`docker images` + the read-only harness only. No POST/PUT/DELETE, no traffic
switch, no service start/stop by the tester (rebuild was a separate
orchestrated step).

## 5. Non-canary scope

No traffic shifting, no load/latency run, no failure-injection, no timing
measurement, no money-path (redeem/payout) exercise. CUTOVER gates 1–6
unchanged by this evidence; this file closes only the repeatable read-only
diff provenance + caveat.

## 6. Exact commands + exits + key outputs (9 commands, transcribed)

1. `docker ps` — exit 0 — `gateway-python-legacy` (`:8101`) and `gateway-rs`
   (`:8103`) both up.
2. `docker inspect gateway-rs` — exit 0 — image `5ca698de9a5c`; started
   `2026-12-12T18:45:57Z`.
3. `docker images` — exit 0 — image `5ca698de9a5c` created
   `2026-12-13 00:15:07 +0530` (`2026-12-12T18:45:11Z`).
4. `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8101/health` —
   exit 0 — `200`.
5. `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8103/health` —
   exit 0 — `200`.
6. `curl -s http://127.0.0.1:8101/health/ready` — exit 0 —
   `{"status":"ok","database":"reachable","migration":{"expected":["db12_index_debt_close"],"live":["db12_index_debt_close"]},"catalog_seeded":true}`.
7. `curl -s http://127.0.0.1:8103/health/ready` — exit 0 —
   `{"status":"ok","service":"gateway/0.1.0","valkey":{"status":"reachable"},"invoke":{"status":"reachable","detail":"404"},"broker":{"status":"reachable","detail":"404"},"catalog":{"status":"reachable","detail":"404"}}`
   (plus `GET :8103/health/live` → 200 `service_identity gateway/0.1.0`).
8. `./scripts/differential/diff_edges.sh [--py http://127.0.0.1:8101 --rs http://127.0.0.1:8103]` —
   exit 0 — `SUMMARY: 3/3 endpoints PASS
   (py=http://127.0.0.1:8101 rs=http://127.0.0.1:8103)` with per-endpoint
   `codes PASS / status PASS / verdict PASS` and shape INFO lines as in §2.
9. `git status --porcelain -- docs/quality scripts/` (+ compose path) —
   exit 0 — tree state recorded at run time; restore point is git
   (`git checkout -- docker-compose.yml`).
